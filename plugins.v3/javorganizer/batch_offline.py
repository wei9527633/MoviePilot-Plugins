"""Resumable, rate-limited 115 batch ed2k/magnet offline & auto-ingestion engine."""
from __future__ import annotations

import json
import os
import uuid
import re
import sys
import threading
import time
import urllib.parse
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import requests

try:
    from app.log import logger  # type: ignore
except Exception:  # pragma: no cover
    import logging

    logger = logging.getLogger("JavOrganizer")

from .cloud115 import is_junk_ad_file
from .parser import is_video_file, parse_file


def normalize_suffix_tag(suffix: str) -> str:
    """Normalize a user-supplied filename suffix tag such as 'ltx' or '-LTX-C' -> 'LTX' / 'LTX-C'."""
    s = re.sub(r'[\\/:*?"<>|\s]+', "-", str(suffix or "").strip())
    s = re.sub(r"-{2,}", "-", s).strip("-_")
    if not s:
        return ""
    return "-".join(tok.upper() for tok in s.split("-") if tok.strip("-_"))


def append_suffix_to_filename(filename: str, suffix: str) -> str:
    """Append missing suffix tokens before file extension without duplicating existing tags."""
    fn = str(filename or "").strip()
    tag = normalize_suffix_tag(suffix)
    if not fn or not tag:
        return fn
    dot = fn.rfind(".")
    if 0 < dot < len(fn) - 1 and (len(fn) - dot) <= 10:
        stem, ext = fn[:dot], fn[dot:]
    else:
        stem, ext = fn, ""
    to_add: List[str] = []
    for tok in tag.split("-"):
        tok = tok.strip()
        if not tok:
            continue
        if re.search(rf"(?:^|[-_.\s\[\(]){re.escape(tok)}(?:$|[-_.\s\]\)])", stem, re.I):
            continue
        if tok not in to_add:
            to_add.append(tok)
    if not to_add:
        return fn
    return f"{stem}-{'-'.join(to_add)}{ext}"


def rewrite_ed2k_url_with_suffix(url: str, suffix: str) -> str:
    """Rewrite the filename field of an ed2k link to include suffix (hash/size remain intact)."""
    raw = str(url or "").strip()
    tag = normalize_suffix_tag(suffix)
    if not raw or not tag or not raw.lower().startswith("ed2k://"):
        return raw
    parts = raw.split("|")
    if len(parts) < 6 or parts[1].lower() != "file":
        return raw
    orig_name = urllib.parse.unquote(parts[2])
    new_name = append_suffix_to_filename(orig_name, tag)
    if not new_name or new_name == orig_name:
        return raw
    parts[2] = urllib.parse.quote(new_name, safe=".-_()")
    return "|".join(parts)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

RISK_ERRCODES = {99, 911, 10009, 10010, 990001}
RISK_KEYWORDS = ("验证", "captcha", "频繁", "异常", "重新登录", "登录超时", "配额不足", "上限", "limit")

# Process-global runtime state so hot-reloads never spawn duplicate background workers
_BO_RT = getattr(sys, "_javorganizer_batch_offline_rt", None)
if not isinstance(_BO_RT, dict):
    _BO_RT = {
        "lock": threading.Lock(),
        "thread": None,
        "stop_event": None,
    }
    setattr(sys, "_javorganizer_batch_offline_rt", _BO_RT)


def _wait_stop(ev: threading.Event, sec: float) -> bool:
    return ev.wait(sec)


def _decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def extract_links_from_source(
    links_text: str = "",
    file_path: str = "",
    zip_password: str = "",
    ed2k_only: bool = True,
) -> List[str]:
    """Extract unique ed2k/magnet lines from pasted text and/or a local .txt/.zip file."""
    raw_lines: List[str] = []
    if links_text:
        raw_lines.extend(links_text.splitlines())

    fp_str = (file_path or "").strip()
    if fp_str:
        fp = Path(fp_str)
        if not fp.exists() or not fp.is_file():
            raise FileNotFoundError(f"找不到批量离线源文件: {fp_str}")
        if fp.suffix.lower() == ".zip":
            pwd_bytes = zip_password.encode("utf-8") if zip_password else None
            with zipfile.ZipFile(fp) as zf:
                txt_members = [
                    info for info in zf.infolist()
                    if not info.is_dir() and info.filename.lower().endswith((".txt", ".list", ".urls", ".csv"))
                ]
                if not txt_members:
                    txt_members = [info for info in zf.infolist() if not info.is_dir()]
                for info in txt_members:
                    raw_lines.extend(_decode_text_bytes(zf.read(info, pwd=pwd_bytes)).splitlines())
        else:
            raw_lines.extend(_decode_text_bytes(fp.read_bytes()).splitlines())

    seen: Set[str] = set()
    result: List[str] = []
    for line in raw_lines:
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith("ed2k://"):
            pass
        elif not ed2k_only and low.startswith("magnet:?"):
            pass
        else:
            continue
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def _parse_link_entry(url: str) -> Tuple[str, str, int, str]:
    """Return (scheme, filename_or_dn, size_bytes, raw_url)."""
    low = url.lower()
    if low.startswith("ed2k://"):
        parts = url.split("|")
        fname = urllib.parse.unquote(parts[2]) if len(parts) > 3 else ""
        try:
            size = int(parts[3]) if len(parts) > 3 else 0
        except Exception:
            size = 0
        return "ed2k", fname, size, url
    if low.startswith("magnet:?"):
        qs = urllib.parse.parse_qs(url[8:])
        dn = qs.get("dn", [""])[0]
        return "magnet", dn, 0, url
    return "other", "", 0, url


def build_deduped_queue(
    raw_links: List[str],
    owned_numbers: Optional[Set[str]] = None,
    dedup: bool = True,
) -> Dict[str, Any]:
    """Deduplicate links in-pack by JAV number and exclude already-owned numbers."""
    owned = {n.upper().strip() for n in (owned_numbers or set()) if n}
    by_num: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    items: List[Dict[str, Any]] = []
    skipped_unparsed = 0
    skipped_owned_nums: Set[str] = set()

    for url in raw_links:
        scheme, fname, size, raw = _parse_link_entry(url)
        probe_name = f"{fname}.mp4" if (scheme == "magnet" and fname and not is_video_file(fname)) else fname
        parsed = parse_file(probe_name) if probe_name else None
        if not parsed or not parsed.number:
            if dedup:
                skipped_unparsed += 1
                continue
            items.append({
                "number": "",
                "filename": fname,
                "size": size,
                "has_sub": False,
                "scheme": scheme,
                "url": raw,
            })
            continue

        num = parsed.number.upper()
        has_sub = bool(
            parsed.has_chinese_sub
            or re.search(r"(-C\b|-UC\b|_C\b|中字|中文|字幕)", fname or "", re.I)
        )
        entry = {
            "number": num,
            "filename": fname,
            "size": size,
            "has_sub": has_sub,
            "scheme": scheme,
            "url": raw,
        }
        if dedup:
            by_num[num].append(entry)
        else:
            if num in owned:
                skipped_owned_nums.add(num)
                continue
            items.append(entry)

    inpack_unique = len(by_num) if dedup else len(items)
    skipped_inpack = 0
    if dedup:
        total_parsed = sum(len(v) for v in by_num.values())
        skipped_inpack = max(0, total_parsed - inpack_unique)
        for num in sorted(by_num.keys()):
            if num in owned:
                skipped_owned_nums.add(num)
                continue
            best = max(
                by_num[num],
                key=lambda x: (
                    1 if x["scheme"] == "ed2k" else 0,
                    1 if (x["has_sub"] and x["size"] >= 1_500_000_000) else 0,
                    x["size"],
                ),
            )
            items.append(best)

    total_bytes = sum(int(x.get("size") or 0) for x in items)
    return {
        "raw_count": len(raw_links),
        "inpack_unique": inpack_unique,
        "skipped_inpack": skipped_inpack,
        "skipped_owned": len(skipped_owned_nums),
        "skipped_unparsed": skipped_unparsed,
        "total_bytes": total_bytes,
        "items": items,
    }


def _is_risk_or_auth_error(errcode: Any, msg: str) -> bool:
    try:
        if errcode is not None and int(errcode) in RISK_ERRCODES:
            return True
    except Exception:
        pass
    low = (msg or "").lower()
    return any(k in low for k in RISK_KEYWORDS)


class BatchOfflineManager:
    """Thread-managed, checkpointed 115 batch offline uploader with scan orchestration."""

    def __init__(
        self,
        data_dir: Path,
        get_config_fn: Callable[[], Dict[str, Any]],
        get_owned_numbers_fn: Callable[[], Set[str]],
        trigger_scan_fn: Callable[[], Any],
        notify_fn: Optional[Callable[[str, str], None]] = None,
        is_organizing_fn: Optional[Callable[[], bool]] = None,
    ):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path = self.data_dir / "batch_offline_queue.json"
        self.state_path = self.data_dir / "batch_offline_state.json"
        self.get_config_fn = get_config_fn
        self.get_owned_numbers_fn = get_owned_numbers_fn
        self.trigger_scan_fn = trigger_scan_fn
        self.notify_fn = notify_fn
        self.is_organizing_fn = is_organizing_fn

    def _load_queue(self) -> Dict[str, Any]:
        if self.queue_path.exists():
            try:
                with self.queue_path.open(encoding="utf-8") as stream:
                    q = json.load(stream)
                    # Older imports have no UUID. Bind the confirmation to this file generation.
                    stat = os.fstat(stream.fileno())
                    q.setdefault("queue_id", f"{stat.st_ino:x}-{stat.st_mtime_ns:x}")
                    return q
            except Exception:
                pass
        return {"items": [], "skipped_owned": 0, "total_bytes": 0}

    def _load_state(self, total_items: Optional[int] = None) -> Dict[str, Any]:
        st: Dict[str, Any] = {}
        if self.state_path.exists():
            try:
                st = json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                st = {}
        if total_items is None:
            total_items = len(self._load_queue().get("items") or [])
        st.setdefault("next_index", 0)
        st.setdefault("batches_done", 0)
        st.setdefault("submitted", 0)
        st.setdefault("already_in_115", 0)
        st.setdefault("failed_items", [])
        st.setdefault("status", "idle" if total_items == 0 else "ready")
        st.setdefault("paused_reason", "")
        st.setdefault("watch_items_now", 0)
        st.setdefault("batch_size", 85)
        st.setdefault("updated_at", "")
        st["total_items"] = total_items
        return st

    def _save_state(self, state: Dict[str, Any]) -> None:
        state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    @staticmethod
    def is_running() -> bool:
        t = _BO_RT.get("thread")
        return bool(t is not None and t.is_alive())

    def get_status(self) -> Dict[str, Any]:
        q = self._load_queue()
        items = q.get("items") or []
        total = len(items)
        st = self._load_state(total_items=total)
        bs = max(1, int(st.get("batch_size") or 85))
        total_batches = (total + bs - 1) // bs if total > 0 else 0
        running = self.is_running()
        status = st.get("status", "idle")
        if running:
            status = "running"
        elif status == "running":
            status = "paused"
        return {
            "status": status,
            "queue_id": q.get("queue_id", ""),
            "cancelling": bool(q.get("queue_id") and _BO_RT.get("cancelling") == q["queue_id"]),
            "running": running,
            "next_index": int(st.get("next_index") or 0),
            "total_items": total,
            "batches_done": int(st.get("batches_done") or 0),
            "total_batches": total_batches,
            "submitted": int(st.get("submitted") or 0),
            "already_in_115": int(st.get("already_in_115") or 0),
            "failed_count": len(st.get("failed_items") or []),
            "skipped_owned": int(q.get("skipped_owned") or 0),
            "total_gb": round(float(q.get("total_bytes") or 0) / (1024**3), 1),
            "watch_items_now": int(st.get("watch_items_now") or 0),
            "paused_reason": str(st.get("paused_reason") or ""),
            "updated_at": str(st.get("updated_at") or ""),
            "batch_size": bs,
        }

    def import_and_save_queue(
        self,
        links_text: str = "",
        file_path: str = "",
        zip_password: str = "",
        ed2k_only: bool = True,
        dedup: bool = True,
        keywords: str = "",
    ) -> Dict[str, Any]:
        raw_links = extract_links_from_source(
            links_text=links_text,
            file_path=file_path,
            zip_password=zip_password,
            ed2k_only=ed2k_only,
        )
        kw_list = [k.strip().lower() for k in re.split(r"[,，\n]+", str(keywords or "")) if k.strip()]
        if kw_list and raw_links:
            filtered_links: List[str] = []
            for u in raw_links:
                _, fname, _, _ = _parse_link_entry(u)
                hay = f"{u}\n{fname}".lower()
                if any(kw in hay for kw in kw_list):
                    filtered_links.append(u)
            raw_links = filtered_links
        if not raw_links:
            raise ValueError("未提取到满足条件的 ed2k / 磁力链接")
        owned = self.get_owned_numbers_fn() if dedup else set()
        queue = build_deduped_queue(raw_links, owned_numbers=owned, dedup=dedup)
        queue["queue_id"] = uuid.uuid4().hex

        total = len(queue["items"])
        state = {
            "total_items": total,
            "next_index": 0,
            "batches_done": 0,
            "submitted": 0,
            "already_in_115": 0,
            "failed_items": [],
            "status": "ready" if total > 0 else "completed",
            "paused_reason": "",
            "watch_items_now": 0,
            "batch_size": 85,
        }
        with _BO_RT["lock"]:
            if self.is_running() or _BO_RT.get("cancelling"):
                raise ValueError("请先等待当前离线任务停止")
            tmp_q = self.queue_path.with_suffix(".tmp")
            tmp_q.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
            tmp_q.replace(self.queue_path)
            self._save_state(state)
        logger.info(
            f"[JavOrganizer] 批量离线队列已导入: 原始={queue['raw_count']}, 包内去重后={queue['inpack_unique']}, "
            f"库内已有跳过={queue['skipped_owned']}, 净新增={total}"
        )
        return {
            "raw_count": queue["raw_count"],
            "inpack_unique": queue["inpack_unique"],
            "skipped_inpack": queue["skipped_inpack"],
            "skipped_owned": queue["skipped_owned"],
            "skipped_unparsed": queue["skipped_unparsed"],
            "net_new": total,
        }

    def start(
        self,
        batch_size: int = 85,
        cooldown: int = 60,
        notify: bool = True,
        wait_timeout: int = 3600,
        download_only: Optional[bool] = None,
        suffix: Optional[str] = None,
        clean_junk: Optional[bool] = None,
        quota_checkpoint: Optional[dict] = None,
    ) -> Dict[str, Any]:
        batch_size = max(1, min(100, int(batch_size or 85)))
        cooldown = max(10, int(cooldown or 60))
        wait_timeout = max(120, int(wait_timeout or 3600))

        with _BO_RT["lock"]:
            if _BO_RT.get("cancelling"):
                return {"success": False, "message": "正在取消离线任务"}
            if self.is_running():
                return {"success": True, "already_running": True, "status": self.get_status()}
            q = self._load_queue()
            items = q.get("items") or []
            if not items:
                return {"success": False, "message": "暂无待离线队列，请先粘贴链接或指定文件/压缩包路径"}
            st = self._load_state(total_items=len(items))
            if quota_checkpoint is not None and (st != quota_checkpoint or not self.get_config_fn().get("quota_resume")):
                return {"success": False, "message": "断点或自动续传设置已改变"}
            if int(st.get("next_index") or 0) >= len(items):
                st["status"] = "completed"
                self._save_state(st)
                return {"success": True, "message": "队列已全部提交完成", "status": self.get_status()}

            st["status"] = "running"
            st["paused_reason"] = ""
            st["batch_size"] = batch_size
            st["resume_options"] = dict(download_only=download_only, suffix=suffix, clean_junk=clean_junk,
                                        cooldown=cooldown, wait_timeout=wait_timeout, notify=notify)
            st.pop("quota_notified", None)
            self._save_state(st)

            stop_ev = threading.Event()
            _BO_RT["queue_id"] = q["queue_id"]
            _BO_RT["stop_event"] = stop_ev
            t = threading.Thread(
                target=self._worker_loop,
                args=(stop_ev, batch_size, cooldown, notify, wait_timeout, download_only, suffix, clean_junk),
                name="JavOrganizerBatchOffline",
                daemon=True,
            )
            _BO_RT["thread"] = t
            t.start()
            return {"success": True, "status": self.get_status()}

    def check_quota(self):
        """Only a genuine quota pause may resume. Never submit a probe download."""
        cfg = self.get_config_fn()
        st = self._load_state()
        if (self.is_running() or st["status"] != "paused" or not st["paused_reason"].startswith("115 离线配额不足")
                or not cfg.get("cloud115_cookie") or not (cfg.get("quota_alert") or cfg.get("quota_resume"))):
            return {"skipped": True}
        needed = min(st["batch_size"], st["total_items"] - st["next_index"])
        if needed <= 0:
            return {"skipped": True}
        try:
            response = requests.get("https://115.com/web/lixian/?ct=lixian&ac=get_quota_package_info",
                                    headers=self._headers(cfg["cloud115_cookie"]), timeout=15)
            data = response.json()
            if response.status_code != 200 or data.get("state") is False:
                return {"skipped": True}
            surplus = int(data["surplus"] if "surplus" in data else data["package"]["1"]["surplus"])
        except Exception:
            return {"skipped": True}
        if surplus < needed:
            return {"remaining": surplus, "ready": False}
        with _BO_RT["lock"]:
            if self.is_running() or self._load_state() != st:
                return {"skipped": True}
            notify = cfg.get("quota_alert") and not st.get("quota_notified")
            if notify:
                st["quota_notified"] = True
                self._save_state(st)
        if notify:
            self._emit_notify(True, "115 离线额度已恢复", f"剩余 {surplus}，下一批需要 {needed}。")
        if cfg.get("quota_resume"):
            return self.start(batch_size=st["batch_size"], quota_checkpoint=st, **st.get("resume_options", {}))
        return {"remaining": surplus, "ready": True}

    def cancel(self, queue_id: str) -> Dict[str, Any]:
        """Cancel only this import. Wait for the last writer before archiving the checkpoint."""
        with _BO_RT["lock"]:
            status = self.get_status()
            if not queue_id or queue_id != status["queue_id"] or not status["total_items"]:
                return {"success": False, "message": "队列已改变，请刷新后核对任务"}
            if _BO_RT.get("cancelling"):
                return {"success": True, "pending": True}
            if self.is_running():
                if _BO_RT.get("queue_id") != queue_id:
                    return {"success": False, "message": "运行中的队列已变化，请刷新后核对任务"}
                _BO_RT["stop_event"].set()
                _BO_RT["cancelling"] = queue_id
                threading.Thread(target=self._finish_cancel, args=(_BO_RT["thread"], queue_id),
                                 name="JavOrganizerCancelOffline", daemon=True).start()
                return {"success": True, "pending": True}
            return self._archive(queue_id)

    def _finish_cancel(self, worker, queue_id):
        worker.join()
        with _BO_RT["lock"]:
            try:
                result = self._archive(queue_id)
                if not result["success"]:
                    logger.warning("[JavOrganizer] " + result["message"])
            finally:
                _BO_RT.pop("cancelling", None)

    def _archive(self, queue_id):
        if self._load_queue().get("queue_id") != queue_id:
            return {"success": False, "message": "队列已变化，请刷新后确认"}
        folder = self.data_dir / "cancelled_offline" / uuid.uuid4().hex
        try:
            folder.mkdir(mode=0o700, parents=True)
            saved = folder / self.queue_path.name
            self.queue_path.rename(saved)
            try:
                if self.state_path.exists():
                    self.state_path.rename(folder / self.state_path.name)
            except OSError:
                saved.rename(self.queue_path)
                raise
        except OSError:
            return {"success": False, "message": "离线队列归档失败，请检查插件目录权限"}
        return {"success": True, "pending": False}

    def _pause_locked(self, reason, reload=False):
        if _BO_RT.get("cancelling"):
            return
        _BO_RT["pause_reload"] = bool(reload)
        _BO_RT["pause_reason"] = str(reason or "")
        if self.is_running():
            _BO_RT["stop_event"].set()
            _BO_RT["thread"].join(timeout=5)
            if self.is_running():
                return
        st = self._load_state()
        if st["status"] not in ("completed", "idle") and st["next_index"] < st["total_items"]:
            st["status"] = "paused_reload" if reload else "paused"
            st["paused_reason"] = reason
            self._save_state(st)

    def pause(self, reason: str = "用户手动暂停") -> Dict[str, Any]:
        with _BO_RT["lock"]:
            self._pause_locked(reason)
            return {"success": True, "status": self.get_status()}

    def pause_for_reload(self) -> None:
        with _BO_RT["lock"]:
            if self.is_running():
                self._pause_locked("", reload=True)

    def reset(self) -> Dict[str, Any]:
        with _BO_RT["lock"]:
            self._pause_locked("已重置清空队列")
            if self.is_running() or _BO_RT.get("cancelling"):
                return {"success": False, "message": "离线任务正在停止，请稍后重试"}
            for path in (self.queue_path, self.state_path):
                path.unlink(missing_ok=True)
            return {"success": True, "status": self.get_status()}

    def _emit_notify(self, notify: bool, title: str, text: str) -> None:
        if not notify or not self.notify_fn:
            return
        try:
            self.notify_fn(title, text)
        except Exception:
            pass

    @staticmethod
    def _headers(cookie_str: str) -> Dict[str, str]:
        return {"User-Agent": UA, "Cookie": cookie_str, "Referer": "https://115.com/"}

    @staticmethod
    def _parse_uid(cookie_str: str) -> str:
        m = re.search(r"(?:^|;\s*)UID=([^;\s]+)", cookie_str or "")
        if not m:
            raise RuntimeError("115 Cookie 缺少 UID 字段")
        return m.group(1).split("_", 1)[0]

    def _get_watch_cid(self, hdr: Dict[str, str], watch_dir: str) -> str:
        norm = "/" + str(watch_dir or "/云下载").strip().strip("/")
        if norm == "/":
            return "0"
        r = requests.get(
            f"https://webapi.115.com/files/getid?path={urllib.parse.quote(norm)}",
            headers=hdr,
            timeout=15,
        )
        if r.status_code in (403, 429):
            raise RuntimeError(f"115 返回 HTTP {r.status_code}")
        data = r.json()
        cid = str(data.get("id") or "")
        if cid and cid != "0":
            return cid

        # Auto-create missing 115 target folder segment-by-segment
        pid = "0"
        cur_path = ""
        for seg in norm.strip("/").split("/"):
            cur_path += "/" + seg
            rs = requests.get(
                f"https://webapi.115.com/files/getid?path={urllib.parse.quote(cur_path)}",
                headers=hdr,
                timeout=15,
            )
            if rs.status_code in (403, 429):
                raise RuntimeError(f"115 返回 HTTP {rs.status_code}")
            js = rs.json()
            sub_id = str(js.get("id") or "")
            if sub_id and sub_id != "0":
                pid = sub_id
                continue
            rm = requests.post(
                "https://webapi.115.com/files/add",
                data={"pid": pid, "cname": seg},
                headers=hdr,
                timeout=15,
            )
            if rm.status_code in (403, 429):
                raise RuntimeError(f"创建 115 目录失败 HTTP {rm.status_code}")
            jm = rm.json()
            if jm.get("state") and jm.get("cid"):
                pid = str(jm["cid"])
                continue
            rs2 = requests.get(
                f"https://webapi.115.com/files/getid?path={urllib.parse.quote(cur_path)}",
                headers=hdr,
                timeout=15,
            )
            js2 = rs2.json()
            sub_id2 = str(js2.get("id") or "")
            if not sub_id2 or sub_id2 == "0":
                ec = jm.get("errno") or jm.get("errNo") or js.get("errno")
                err = jm.get("error") or jm.get("error_msg") or json.dumps(jm, ensure_ascii=False)[:120]
                raise RuntimeError(f"创建或读取 115 目录失败 ({watch_dir}): err={ec} {err}")
            pid = sub_id2
        return pid

    def _post_submit_process_files(
        self,
        hdr: Dict[str, str],
        cid: str,
        batch_numbers: Set[str],
        suffix: str = "",
        clean_junk: bool = False,
    ) -> Tuple[int, int]:
        tag = normalize_suffix_tag(suffix)
        targets = {str(n).upper().strip() for n in (batch_numbers or set()) if n}
        if (not tag and not clean_junk) or not cid:
            return 0, 0
        try:
            r = requests.get(
                f"https://webapi.115.com/files?cid={cid}&limit=200&show_dir=1&o=user_ptime&asc=0",
                headers=hdr,
                timeout=20,
            )
            if r.status_code in (403, 429) or r.status_code != 200:
                return 0, 0
            j = r.json()
            if not j.get("state"):
                return 0, 0
        except Exception as e:
            logger.debug(f"[JavOrganizer] 批量离线后置扫描目录失败: {e}")
            return 0, 0

        entries = j.get("data") or []
        deletes_by_pid: Dict[str, List[str]] = defaultdict(list)
        junk_fids: Set[str] = set()
        renames: Dict[str, str] = {}

        def _collect_from_list(parent_cid: str, file_rows: List[Dict[str, Any]], parent_num: str = "") -> None:
            existing_names = {str(x.get("n") or "") for x in file_rows if isinstance(x, dict)}
            for x in file_rows:
                if not isinstance(x, dict):
                    continue
                fid = str(x.get("fid") or "").strip()
                fn = str(x.get("n") or "").strip()
                if not fid or not fn:
                    continue
                raw_sz = x.get("s")
                try:
                    sz = int(raw_sz) if raw_sz is not None else None
                except Exception:
                    sz = None
                if clean_junk and is_junk_ad_file(fn, size=sz):
                    junk_fids.add(fid)
                    deletes_by_pid[str(parent_cid)].append(fid)
                    continue
                if not tag or not targets or not is_video_file(fn):
                    continue
                p_fn = parse_file(fn)
                f_num = p_fn.number.upper() if (p_fn and p_fn.number) else parent_num
                if not f_num or f_num not in targets:
                    continue
                want = append_suffix_to_filename(fn, tag)
                if want and want != fn and want not in existing_names and want not in renames.values():
                    renames[fid] = want

        _collect_from_list(str(cid), entries)

        sub_scanned = 0
        for x in entries:
            if sub_scanned >= 20:
                break
            if not isinstance(x, dict):
                continue
            fid = str(x.get("fid") or "").strip()
            sub_cid = str(x.get("cid") or "").strip()
            dname = str(x.get("n") or "").strip()
            if fid or not sub_cid or sub_cid == str(cid):
                continue
            p_dir = parse_file(f"{dname}.mp4") if dname else None
            dir_num = p_dir.number.upper() if (p_dir and p_dir.number) else ""
            if dir_num and targets and dir_num not in targets:
                continue
            sub_scanned += 1
            try:
                sr = requests.get(
                    f"https://webapi.115.com/files?cid={sub_cid}&limit=100&show_dir=0",
                    headers=hdr,
                    timeout=15,
                )
                if sr.status_code == 200:
                    sj = sr.json()
                    if sj.get("state"):
                        _collect_from_list(sub_cid, sj.get("data") or [], parent_num=dir_num)
            except Exception:
                continue

        deleted_ok = 0
        for pid_k, fids in deletes_by_pid.items():
            for off in range(0, len(fids), 50):
                chunk = fids[off : off + 50]
                payload: Dict[str, str] = {"pid": pid_k, "ignore_warn": "1"}
                for idx_f, fid_v in enumerate(chunk):
                    payload[f"fid[{idx_f}]"] = fid_v
                try:
                    rd = requests.post(
                        "https://webapi.115.com/rb/delete",
                        data=payload,
                        headers=hdr,
                        timeout=20,
                    )
                    if rd.status_code == 200 and rd.json().get("state"):
                        deleted_ok += len(chunk)
                except Exception as de_err:
                    logger.debug(f"[JavOrganizer] 115 rb/delete 失败: {de_err}")
        if deleted_ok > 0:
            logger.info(f"[JavOrganizer] 批量离线后置清理广告垃圾: 已移入回收站 {deleted_ok} 个文件")

        renamed_ok = 0
        pairs = [(k, v) for k, v in renames.items() if k not in junk_fids]
        for off in range(0, len(pairs), 50):
            chunk = pairs[off : off + 50]
            try:
                rr = requests.post(
                    "https://webapi.115.com/files/batch_rename",
                    data={f"files_new_name[{k}]": v for k, v in chunk},
                    headers=hdr,
                    timeout=20,
                )
                if rr.status_code == 200 and rr.json().get("state"):
                    renamed_ok += len(chunk)
            except Exception as re_err:
                logger.debug(f"[JavOrganizer] 115 batch_rename 失败: {re_err}")
        if renamed_ok > 0:
            logger.info(f"[JavOrganizer] 批量离线后置补后缀 (-{tag}): 已重命名 {renamed_ok} 个云端文件")
        return renamed_ok, deleted_ok

    def _rename_batch_files_with_suffix(
        self,
        hdr: Dict[str, str],
        cid: str,
        batch_numbers: Set[str],
        suffix: str,
    ) -> int:
        renamed_ok, _ = self._post_submit_process_files(
            hdr, cid, batch_numbers, suffix=suffix, clean_junk=False
        )
        return renamed_ok

    @staticmethod
    def _count_watch_items(hdr: Dict[str, str], cid: str) -> Optional[int]:
        try:
            r = requests.get(
                f"https://webapi.115.com/files?cid={cid}&limit=20&show_dir=1",
                headers=hdr,
                timeout=15,
            )
            if r.status_code == 200:
                j = r.json()
                if j.get("state"):
                    return int(j.get("count") or 0)
        except Exception:
            pass
        return None

    def _wait_for_drain(
        self,
        stop_ev: threading.Event,
        hdr: Dict[str, str],
        cid: str,
        target_floor: int,
        batch_no: int,
        wait_timeout: int,
        state: Dict[str, Any],
    ) -> None:
        wait_start = time.time()
        last_cnt: Optional[int] = None
        stable_ticks = 0
        while (time.time() - wait_start) < wait_timeout:
            if _wait_stop(stop_ev, 60):
                return
            organizing = bool(self.is_organizing_fn()) if self.is_organizing_fn else False
            cur_cnt = self._count_watch_items(hdr, cid)
            if cur_cnt is None:
                continue
            state["watch_items_now"] = cur_cnt
            self._save_state(state)
            elapsed = int(time.time() - wait_start)
            if organizing:
                stable_ticks = 0
                logger.info(
                    f"[JavOrganizer] 批量离线第 #{batch_no} 批等待当前 115 转存整理完成 (目录剩余={cur_cnt}, 已等={elapsed}s)"
                )
                last_cnt = cur_cnt
                continue
            logger.info(f"[JavOrganizer] 批量离线第 #{batch_no} 批等待入库消化: 目录剩余={cur_cnt}, 已等={elapsed}s")
            if cur_cnt <= target_floor:
                break
            if last_cnt is not None and cur_cnt >= last_cnt:
                stable_ticks += 1
                if stable_ticks == 2:
                    try:
                        threading.Thread(target=self.trigger_scan_fn, daemon=True).start()
                    except Exception:
                        pass
                if stable_ticks >= 4 and elapsed >= 240:
                    logger.info(f"[JavOrganizer] 第 #{batch_no} 批目录数稳定在 {cur_cnt}，继续下一批")
                    break
            else:
                stable_ticks = 0
            last_cnt = cur_cnt

    def _resolve_target_dir(self, cfg: Dict[str, Any]) -> str:
        raw = cfg.get("batch_offline_target_dir")
        if isinstance(raw, list):
            raw = raw[0] if raw else ""
        custom = str(raw or "").strip()
        if custom:
            return custom
        wdirs = [x.strip() for x in str(cfg.get("cloud115_watch_dirs") or "/云下载").split(",") if x.strip()]
        return wdirs[0] if wdirs else "/云下载"

    def _worker_loop(
        self,
        stop_ev: threading.Event,
        batch_size: int,
        cooldown: int,
        notify: bool,
        wait_timeout: int,
        download_only: Optional[bool] = None,
        suffix: Optional[str] = None,
        clean_junk: Optional[bool] = None,
    ) -> None:
        q = self._load_queue()
        items = q.get("items") or []
        total = len(items)
        state = self._load_state(total_items=total)
        state["status"] = "running"
        state["paused_reason"] = ""
        self._save_state(state)

        def _is_dl_only(c: Optional[Dict[str, Any]]) -> bool:
            if download_only is not None:
                return bool(download_only)
            return bool((c or {}).get("batch_offline_download_only", False))

        def _get_suffix(c: Optional[Dict[str, Any]]) -> str:
            if suffix is not None:
                return normalize_suffix_tag(suffix)
            return normalize_suffix_tag(str((c or {}).get("batch_offline_suffix", "") or ""))

        def _is_clean_junk(c: Optional[Dict[str, Any]]) -> bool:
            if clean_junk is not None:
                return bool(clean_junk)
            return bool((c or {}).get("batch_offline_clean_junk", False))

        try:
            # If resuming mid-queue with items still waiting in watch dir, wait drain first (skipped in download-only mode)
            if state["batches_done"] > 0 and state["next_index"] < total and not stop_ev.is_set():
                try:
                    cfg0 = self.get_config_fn() or {}
                    ck0 = str(cfg0.get("cloud115_cookie") or "").strip()
                    wdir0 = self._resolve_target_dir(cfg0)
                    if ck0 and not _is_dl_only(cfg0):
                        hdr0 = self._headers(ck0)
                        cid0 = self._get_watch_cid(hdr0, wdir0)
                        cur0 = self._count_watch_items(hdr0, cid0)
                        if cur0 is not None:
                            state["watch_items_now"] = cur0
                            self._save_state(state)
                            if cur0 > 15:
                                self._wait_for_drain(
                                    stop_ev, hdr0, cid0, target_floor=12,
                                    batch_no=state["batches_done"], wait_timeout=wait_timeout, state=state,
                                )
                except Exception:
                    pass

            while state["next_index"] < total and not stop_ev.is_set():
                cfg = self.get_config_fn() or {}
                cookie_str = str(cfg.get("cloud115_cookie") or "").strip()
                if not cookie_str:
                    reason = "115 Cookie 未配置或为空（若 115网盘Plus 仅使用 OpenAPI 授权而无 Cookie，请在「115 网盘 → 115 Cookie」填写一次后再继续）"
                    state["status"] = "paused"
                    state["paused_reason"] = reason
                    self._save_state(state)
                    self._emit_notify(notify, "JavOrganizer 批量离线已暂停", reason)
                    return

                watch_dir = self._resolve_target_dir(cfg)
                idx = int(state["next_index"])
                batch = items[idx : idx + batch_size]
                batch_no = int(state["batches_done"]) + 1

                uid = self._parse_uid(cookie_str)
                hdr = self._headers(cookie_str)
                cid = self._get_watch_cid(hdr, watch_dir)
                pre_cnt = self._count_watch_items(hdr, cid) or 0

                # Quota check before submitting
                rq = requests.get(
                    "https://115.com/web/lixian/?ct=lixian&ac=get_quota_package_info",
                    headers=hdr,
                    timeout=15,
                )
                if rq.status_code in (403, 429):
                    raise RuntimeError(f"HTTP {rq.status_code} 触发流控或拦截")
                rq_json = rq.json()
                if rq_json.get("state") is False and _is_risk_or_auth_error(rq_json.get("errcode") or rq_json.get("errno"), str(rq_json.get("error_msg") or "")):
                    raise RuntimeError(f"115 Cookie 已失效或触发风控: {rq_json.get('error_msg') or rq_json.get('errcode')}")
                if rq.status_code != 200 or rq_json.get("state") is False:
                    raise RuntimeError("115 离线额度查询未成功")
                surplus = int(rq_json["surplus"] if "surplus" in rq_json else rq_json["package"]["1"]["surplus"])
                if surplus < len(batch):
                    reason = f"115 离线配额不足：剩余 {surplus} < 本批 {len(batch)}（断点 {idx}/{total}）"
                    logger.warning(f"[JavOrganizer] {reason}")
                    state["status"] = "paused"
                    state["paused_reason"] = reason
                    self._save_state(state)
                    self._emit_notify(notify, "JavOrganizer 批量离线暂停（配额不足）", reason)
                    return

                # Fetch sign & time token
                rsp = requests.get("https://115.com/?ct=offline&ac=space", headers=hdr, timeout=15)
                if rsp.status_code in (403, 429):
                    raise RuntimeError(f"HTTP {rsp.status_code} 触发流控")
                sp_json = rsp.json()
                if not sp_json.get("state"):
                    raise RuntimeError(f"115 离线签名获取失败（CK 可能已失效）: {json.dumps(sp_json, ensure_ascii=False)[:150]}")

                cur_suffix = _get_suffix(cfg)
                form: List[Tuple[str, str]] = [
                    ("uid", uid),
                    ("sign", str(sp_json["sign"])),
                    ("time", str(int(sp_json["time"]))),
                    ("wp_path_id", cid),
                ]
                for i, item in enumerate(batch):
                    sub_url = rewrite_ed2k_url_with_suffix(item["url"], cur_suffix) if cur_suffix else item["url"]
                    form.append((f"url[{i}]", sub_url))

                if stop_ev.is_set():
                    break
                rpost = requests.post(
                    "https://115.com/web/lixian/?ct=lixian&ac=add_task_urls",
                    data=form,
                    headers=hdr,
                    timeout=30,
                )
                if rpost.status_code in (403, 429):
                    raise RuntimeError(f"115 批量离线返回 HTTP {rpost.status_code} 触发流控")

                pdata = rpost.json()
                ec_global = pdata.get("errcode") if pdata.get("errcode") is not None else pdata.get("errno")
                em_global = str(pdata.get("error_msg") or pdata.get("error") or "")
                if not pdata.get("state"):
                    raise RuntimeError(f"115 离线提交中止: errcode={ec_global} {em_global}")

                results = pdata.get("result") or []
                b_sub = 0
                b_exists = 0
                for i, res_item in enumerate(results):
                    src = batch[i] if i < len(batch) else {"number": "?"}
                    if res_item.get("state"):
                        b_sub += 1
                    else:
                        ec = res_item.get("errcode")
                        em = str(res_item.get("error_msg") or "")
                        ec_str = str(ec).strip() if ec is not None else ""
                        if ec_str == "10008" or "存在" in em:
                            b_exists += 1
                        elif _is_risk_or_auth_error(ec, em):
                            raise RuntimeError(f"第 #{batch_no} 批单条触发风控/认证 ({src.get('number')}): errcode={ec} {em}")
                        else:
                            if len(state["failed_items"]) < 500:
                                state["failed_items"].append({
                                    "number": src.get("number", ""),
                                    "filename": src.get("filename", ""),
                                    "errcode": ec,
                                    "error_msg": em,
                                })

                if not results:
                    b_sub = len(batch)

                state["submitted"] = int(state["submitted"]) + b_sub
                state["already_in_115"] = int(state["already_in_115"]) + b_exists
                state["next_index"] = idx + len(batch)
                state["batches_done"] = batch_no
                self._save_state(state)
                logger.info(
                    f"[JavOrganizer] 批量离线第 #{batch_no} 批已提交 {len(batch)} 条 "
                    f"(新={b_sub}, 已存在={b_exists}, 总进度={state['next_index']}/{total})"
                )

                if stop_ev.is_set():
                    break
                if batch_no % 5 == 0:
                    self._emit_notify(
                        notify,
                        f"JavOrganizer 批量离线进度 ({state['next_index']}/{total})",
                        f"已完成第 {batch_no} 批，累计新建离线 {state['submitted']} 条，已存在 {state['already_in_115']} 条，115 剩余配额约 {max(0, surplus - len(batch))}。",
                    )

                cur_suffix = _get_suffix(cfg)
                cur_clean_junk = _is_clean_junk(cfg)
                if cur_suffix or cur_clean_junk:
                    batch_nums = {str(it.get("number") or "").upper().strip() for it in batch if it.get("number")}
                    if _wait_stop(stop_ev, 5):
                        break
                    self._post_submit_process_files(
                        hdr,
                        cid,
                        batch_nums,
                        suffix=cur_suffix,
                        clean_junk=cur_clean_junk,
                    )

                dl_only_now = _is_dl_only(cfg)
                if not dl_only_now:
                    try:
                        threading.Thread(target=self.trigger_scan_fn, daemon=True).start()
                    except Exception:
                        pass

                if state["next_index"] < total and not stop_ev.is_set():
                    if dl_only_now:
                        logger.info(
                            f"[JavOrganizer] 批量离线第 #{batch_no} 批（仅离线模式）已提交，等待冷却 {cooldown}s 后继续下一批"
                        )
                        if _wait_stop(stop_ev, cooldown):
                            break
                    else:
                        if _wait_stop(stop_ev, 25):
                            break
                        drain_floor = (pre_cnt + 5) if pre_cnt > 15 else 15
                        self._wait_for_drain(
                            stop_ev, hdr, cid, target_floor=drain_floor,
                            batch_no=batch_no, wait_timeout=wait_timeout, state=state,
                        )
                        if not stop_ev.is_set():
                            if _wait_stop(stop_ev, cooldown):
                                break

            if stop_ev.is_set():
                if state.get("status") == "running":
                    state["status"] = "paused_reload" if _BO_RT.get("pause_reload") else "paused"
                    if _BO_RT.get("pause_reason"):
                        state["paused_reason"] = str(_BO_RT.get("pause_reason"))
                    self._save_state(state)
                return

            state["status"] = "completed"
            state["paused_reason"] = ""
            self._save_state(state)
            self._emit_notify(
                notify,
                "JavOrganizer 批量离线已全部完成",
                f"共 {total}/{total} 条已提交完成（累计新建 {state['submitted']}，已存在 {state['already_in_115']}，失败 {len(state['failed_items'])}）。",
            )
            logger.info(f"[JavOrganizer] 批量离线全部完成: {total}/{total}")
        except Exception as e:
            reason = str(e)
            logger.warning(f"[JavOrganizer] 批量离线已自动暂停（保留断点）: {reason}")
            state["status"] = "paused"
            state["paused_reason"] = reason
            self._save_state(state)
            self._emit_notify(
                notify,
                "⚠️ JavOrganizer 批量离线已暂停",
                f"原因：{reason}\n当前断点：{state['next_index']}/{total}（第 {state['batches_done']} 批）。\n请在插件更新 115 Cookie 或解除风控后重新点击「保存后启动 / 继续断点」。",
            )
