"""MoviePilot v3 Emby favorite AI subtitle refiner plugin (EmbySubRefiner)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote

import requests
from apscheduler.triggers.interval import IntervalTrigger

try:
    from app.sdk.plugin import _PluginBase
except ImportError:
    from app.plugins import _PluginBase

try:
    from app.sdk.logging import logger
except ImportError:
    from app.log import logger

try:
    from app.sdk.services import MediaServerHelper
except ImportError:
    from app.helper.mediaserver import MediaServerHelper

try:
    from app.schemas.types import MessageType as _MsgType
except ImportError:
    from app.schemas.types import NotificationType as _MsgType

try:
    from app.chain.storage import StorageChain
except ImportError:
    StorageChain = None  # type: ignore

try:
    from app.schemas import FileItem
except ImportError:
    FileItem = None  # type: ignore

from . import core, ui

_RUN_LOCK = threading.Lock()
_POLL_LOCK = threading.Lock()
_U115_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()
_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".wmv", ".mov", ".ts", ".m2ts", ".flv", ".iso"}
_FOLDER_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_FOLDER_CACHE_TTL = 300.0
_115_CIRCUIT_UNTIL: float = 0.0
_115_LAST_RETRY_TS: float = 0.0


def _cache_get_folder(storage_name: str, path_str: str) -> Optional[Any]:
    entry = _FOLDER_CACHE.get((storage_name, path_str))
    if not entry:
        return None
    ts, item = entry
    if (time.time() - ts) > _FOLDER_CACHE_TTL:
        _FOLDER_CACHE.pop((storage_name, path_str), None)
        return None
    return item


def _cache_set_folder(storage_name: str, path_str: str, item: Any) -> None:
    if not item:
        return
    if len(_FOLDER_CACHE) >= 2000:
        _FOLDER_CACHE.clear()
    _FOLDER_CACHE[(storage_name, path_str)] = (time.time(), item)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _session_for_url(url: str) -> requests.Session:
    s = requests.Session()
    if core.is_lan_url(url):
        s.trust_env = False
        s.proxies = {}
    return s


class EmbySubRefiner(_PluginBase):
    """监听 Emby 收藏影片，自动 AI 听写精翻中字、补打角标、迁移目录并刷新 Emby。"""

    plugin_name = "精翻字幕助手"
    plugin_desc = "监听 Emby 收藏影片，自动 AI 听写精翻中字、补打角标、迁移目录并刷新 Emby。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/embysubrefiner.png"
    plugin_version = "1.10.0"
    plugin_author = "wei9527633"
    author_url = "https://github.com/wei9527633/MoviePilot-Plugins"
    plugin_config_prefix = "embysubrefiner_"
    plugin_order = 16
    auth_level = 1

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._enabled = False
        self._poll_interval_min = 3
        self._mediaservers: List[str] = []
        self._watch_users = ""
        self._path_prefix_filter = ""
        self._unfavorite_after_done = False
        self._notify_enabled = True
        self._worker_url = ""
        self.whisper_model = "small"
        self.asr_mode = core.DEFAULT_JA_MODE
        self._source_language = "ja"
        self._translate_api_url = ""
        self._translate_api_key = ""
        self._translate_model = ""
        self._translate_proxy = ""
        self._batch_size = 18
        self._context_window = 3
        self._max_retries = 3
        self._audio_normalize = True
        self._vad_threshold = 0.0
        self._prefetch_audio = True
        self._enable_checkpoint = True
        self._auto_review = True
        self._keep_ja_srt = True
        self._reuse_ja_srt = False
        self._ja_cache_days = 30
        self._manual_paths = ""
        self._use_glossary = True
        self._custom_glossary = ""
        self._add_sub_badge = True
        self._u115_storage_name = "u115"
        self._emby_path_prefix = "/媒体库"
        self._local_path_prefix = "/媒体库"
        self._cloud115_path_prefix = "/媒体库"
        self._move_target_dir = ""
        self._backup_old_sub = True
        self._cloud115_upload_delay = 1.0
        self._cloud115_retry_cooldown_min = 30
        self._current_job: Optional[Dict[str, Any]] = None

    def init_plugin(self, config: Optional[dict] = None) -> None:
        _STOP_EVENT.clear()
        config = dict(config or {})
        with self._lock:
            self._enabled = bool(config.get("enabled", False))
            raw_interval = config.get("poll_interval_min")
            self._poll_interval_min = max(1, min(120, 3 if raw_interval in (None, "") else int(raw_interval)))
            self._mediaservers = list(config.get("mediaservers") or [])
            self._watch_users = str(config.get("watch_users") or "").strip()
            self._path_prefix_filter = str(config.get("path_prefix_filter") or "").strip()
            self._unfavorite_after_done = bool(config.get("unfavorite_after_done", False))
            self._notify_enabled = bool(config.get("notify_enabled", True))
            self._worker_url = str(config.get("worker_url") or "").strip().rstrip("/")
            self.whisper_model = core.normalize_whisper_model(config.get("whisper_model"), default="small")
            self._source_language = core.normalize_source_language(config.get("source_language"), default="ja")
            self.asr_mode = core.effective_asr_mode(config.get("asr_mode"), self._source_language)
            self._translate_api_url = str(config.get("translate_api_url") or "").strip().rstrip("/")
            self._translate_api_key = str(config.get("translate_api_key") or "").strip()
            self._translate_model = str(config.get("translate_model") or "").strip()
            self._translate_proxy = str(config.get("translate_proxy") or "").strip()
            self._batch_size = core.clamp_int(config.get("batch_size"), 18, 1, 50)
            self._context_window = core.clamp_int(config.get("context_window"), 3, 0, 10)
            self._max_retries = core.clamp_int(config.get("max_retries"), 3, 0, 10)
            self._audio_normalize = bool(config.get("audio_normalize", True))
            raw_vad = config.get("vad_threshold")
            self._vad_threshold = 0.0 if raw_vad in (None, "") else core.clamp_float(raw_vad, 0.0, 0.0, 0.9)
            self._prefetch_audio = bool(config.get("prefetch_audio", True))
            self._enable_checkpoint = bool(config.get("enable_checkpoint", True))
            self._auto_review = bool(config.get("auto_review", True))
            self._keep_ja_srt = bool(config.get("keep_ja_srt", True))
            self._reuse_ja_srt = bool(config.get("reuse_ja_srt", False))
            raw_ja_days = config.get("ja_cache_days")
            self._ja_cache_days = 30 if raw_ja_days in (None, "") else core.clamp_int(raw_ja_days, 30, 0, 3650)
            self._manual_paths = str(config.get("manual_paths") or "")
            self._use_glossary = bool(config.get("use_glossary", True))
            self._custom_glossary = str(config.get("custom_glossary") or "")
            self._add_sub_badge = bool(config.get("add_sub_badge", True))
            self._u115_storage_name = str(config.get("u115_storage_name") or "u115").strip() or "u115"
            self._emby_path_prefix = str(config.get("emby_path_prefix") or "/媒体库").strip() or "/媒体库"
            self._local_path_prefix = str(config.get("local_path_prefix") or "/媒体库").strip() or "/媒体库"
            self._cloud115_path_prefix = str(config.get("cloud115_path_prefix") or "/媒体库").strip() or "/媒体库"
            self._move_target_dir = str(config.get("move_target_dir") or "").strip()
            self._backup_old_sub = bool(config.get("backup_old_sub", True))
            raw_up_delay = config.get("cloud115_upload_delay")
            self._cloud115_upload_delay = (
                1.0 if raw_up_delay in (None, "") else core.clamp_float(raw_up_delay, 1.0, 0.0, 30.0)
            )
            raw_retry_min = config.get("cloud115_retry_cooldown_min")
            self._cloud115_retry_cooldown_min = (
                30 if raw_retry_min in (None, "") else core.clamp_int(raw_retry_min, 30, 0, 1440)
            )

        if self._enabled and config.get("manual_run_once"):
            saved_cfg = dict(config)
            saved_cfg["manual_run_once"] = False
            try:
                self.update_config(saved_cfg)
            except Exception:
                pass
            added = self._enqueue_manual_paths(self._manual_paths)
            if added and not _RUN_LOCK.locked():
                threading.Thread(target=self.poll_and_process, daemon=True).start()

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_service(self) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        return [
            {
                "id": "EmbySubRefinerPoll",
                "name": "收藏精翻字幕轮询",
                "trigger": IntervalTrigger(minutes=max(1, self._poll_interval_min)),
                "func": self.poll_and_process,
                "kwargs": {},
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/scan_now",
                "endpoint": self.api_scan_now,
                "methods": ["POST"],
                "summary": "立即扫描 Emby 收藏并处理队列",
            },
            {
                "path": "/run_manual",
                "endpoint": self.api_run_manual,
                "methods": ["POST"],
                "summary": "将手动路径加入精翻队列并立即执行",
            },
            {
                "path": "/ping_worker",
                "endpoint": self.api_ping_worker,
                "methods": ["GET"],
                "summary": "检测 Mac 算力 Worker 状态",
            },
            {
                "path": "/clear_history",
                "endpoint": self.api_clear_history,
                "methods": ["POST"],
                "summary": "清空精翻历史记录",
            },
            {
                "path": "/retry_pending_115",
                "endpoint": self.api_retry_pending_115,
                "methods": ["POST"],
                "summary": "一键补传 115 失败文件",
            },
            {
                "path": "/status",
                "endpoint": self.api_status,
                "methods": ["GET"],
                "summary": "获取实时队列与任务状态",
            },
        ]

    def api_scan_now(self) -> Dict[str, Any]:
        if not self._enabled:
            return {"success": False, "message": "插件未启用"}
        if _RUN_LOCK.locked():
            return {"success": False, "message": "已有精翻任务正在执行中"}
        threading.Thread(target=self.poll_and_process, daemon=True).start()
        return {"success": True, "message": "已开始扫描 Emby 收藏"}

    def api_run_manual(self) -> Dict[str, Any]:
        if not self._enabled:
            return {"success": False, "message": "插件未启用"}
        added = self._enqueue_manual_paths(self._manual_paths)
        if not added:
            return {"success": False, "message": "未在手动路径中找到可处理的影片文件"}
        if not _RUN_LOCK.locked():
            threading.Thread(target=self.poll_and_process, daemon=True).start()
        return {"success": True, "message": f"已将 {added} 部手动指定影片加入精翻队列"}

    def api_ping_worker(self) -> Dict[str, Any]:
        h = self.ping_worker_quick(timeout=3.0)
        return {"success": bool(h.get("ok")), **h}

    def api_clear_history(self, reset_processed: bool = False) -> Dict[str, Any]:
        self.save_data("history", [])
        if reset_processed:
            self.save_data("processed", [])
        return {"success": True, "message": "已清空历史记录"}

    def api_retry_pending_115(self) -> Dict[str, Any]:
        pending = self.get_pending_115_snapshot()
        if not pending:
            return {"success": True, "message": "暂无待补传的 115 文件"}
        if _RUN_LOCK.locked():
            return {"success": False, "message": "已有任务正在执行中，请稍候再补传"}
        threading.Thread(target=self._run_pending_115_bg, daemon=True).start()
        return {"success": True, "message": f"已启动后台补传，共 {len(pending)} 个文件"}

    def _run_pending_115_bg(self) -> None:
        if not _RUN_LOCK.acquire(blocking=False):
            return
        try:
            self._process_pending_115(force=True)
        finally:
            _RUN_LOCK.release()

    def api_status(self) -> Dict[str, Any]:
        pending = self.get_pending_115_snapshot()
        return {
            "enabled": self._enabled,
            "whisper_model": self.whisper_model,
            "asr_mode": self.asr_mode,
            "auto_review": self._auto_review,
            "worker": self.ping_worker_quick(timeout=2.0),
            "current_job": self.get_current_job_snapshot(),
            "queue": self.get_queue_snapshot(),
            "pending_115_count": len(pending),
            "pending_115": pending[:30],
            "circuit_remaining_sec": max(0, int(_115_CIRCUIT_UNTIL - time.time())),
            "history": self.get_history_snapshot()[:30],
        }

    def get_form(self) -> Tuple[Optional[List[dict]], Dict[str, Any]]:
        defaults: Dict[str, Any] = {
            "_tabs": "basic_tab",
            "enabled": False,
            "poll_interval_min": 3,
            "mediaservers": [],
            "watch_users": "",
            "path_prefix_filter": "",
            "unfavorite_after_done": False,
            "notify_enabled": True,
            "worker_url": "",
            "whisper_model": "small",
            "asr_mode": core.DEFAULT_JA_MODE,
            "source_language": "ja",
            "translate_api_url": "",
            "translate_api_key": "",
            "translate_model": "",
            "translate_proxy": "",
            "batch_size": 18,
            "context_window": 3,
            "max_retries": 3,
            "audio_normalize": True,
            "vad_threshold": 0.0,
            "prefetch_audio": True,
            "enable_checkpoint": True,
            "auto_review": True,
            "keep_ja_srt": True,
            "reuse_ja_srt": False,
            "ja_cache_days": 30,
            "use_glossary": True,
            "custom_glossary": "",
            "add_sub_badge": True,
            "u115_storage_name": "u115",
            "emby_path_prefix": "/媒体库",
            "local_path_prefix": "/媒体库",
            "cloud115_path_prefix": "/媒体库",
            "move_target_dir": "",
            "backup_old_sub": True,
            "cloud115_upload_delay": 1.0,
            "cloud115_retry_cooldown_min": 30,
            "manual_paths": "",
            "manual_run_once": False,
        }
        health = self.ping_worker_quick(timeout=1.5)
        status_summary = {
            "enabled": self._enabled,
            "asr_modes": health.get("asr_modes", []),
            "review_ready": bool(health.get("review_ready")),
            "scene_review_ready": bool(health.get("scene_review_ready")),
            "dialogue_review_ready": bool(health.get("dialogue_review_ready")),
            "asr_labels": core.ASR_LABELS,
            "worker_ok": bool(health.get("ok")),
            "whisper_backend": str(health.get("whisper_backend") or ""),
            "queue_count": len(self.get_queue_snapshot()),
            "pending_115_count": len(self.get_pending_115_snapshot()),
        }
        return ui.build_form(self._server_options(), status_summary=status_summary), defaults

    def get_page(self) -> List[dict]:
        return ui.build_page(self)

    def stop_service(self) -> None:
        _STOP_EVENT.set()

    # --- Data helpers ---
    def get_queue_snapshot(self) -> List[Dict[str, Any]]:
        data = self.get_data("queue")
        return list(data) if isinstance(data, list) else []

    def get_history_snapshot(self) -> List[Dict[str, Any]]:
        data = self.get_data("history")
        return list(data) if isinstance(data, list) else []

    def get_processed_set(self) -> Set[str]:
        data = self.get_data("processed")
        return {str(x) for x in data} if isinstance(data, list) else set()

    def get_pending_115_snapshot(self) -> List[Dict[str, Any]]:
        data = self.get_data("pending_115")
        return [dict(x) for x in data if isinstance(x, dict)] if isinstance(data, list) else []

    def _enqueue_pending_115(self, entries: List[Dict[str, Any]]) -> None:
        if not entries:
            return
        cur = self.get_pending_115_snapshot()
        merged = core.merge_pending_115_entries(cur, entries)
        self.save_data("pending_115", merged)

    def _trip_115_circuit(self, reason: str = "") -> None:
        global _115_CIRCUIT_UNTIL
        cooldown_sec = max(600, int(self._cloud115_retry_cooldown_min or 30) * 60)
        _115_CIRCUIT_UNTIL = time.time() + cooldown_sec
        logger.warning(f"【EmbySubRefiner】触发 115 防风控熔断，冷却 {cooldown_sec // 60} 分钟后再补传（{reason}）")

    def get_current_job_snapshot(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._current_job) if self._current_job else None

    def _set_current_job(self, info: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self._current_job = dict(info) if info else None

    def _append_history(self, record: Dict[str, Any]) -> None:
        hist = self.get_history_snapshot()
        hist.insert(0, record)
        self.save_data("history", hist[:100])

    # --- MediaServer / Emby helpers ---
    def _server_services(self) -> Dict[str, Any]:
        try:
            helper = MediaServerHelper()
            services = helper.get_services(name_filters=self._mediaservers or None) or {}
            return {k: v for k, v in services.items() if str(getattr(v, "type", "")).lower() == "emby"}
        except Exception as e:
            logger.warning(f"【EmbySubRefiner】获取 Emby 服务列表失败: {e}")
            return {}

    def _server_options(self) -> List[Dict[str, str]]:
        opts = []
        for name in self._server_services().keys():
            opts.append({"title": name, "value": name})
        return opts

    @staticmethod
    def _emby_creds(inst: Any) -> Tuple[str, str]:
        host = str(getattr(inst, "_host", "") or "").rstrip("/")
        apikey = str(getattr(inst, "_apikey", "") or "").strip()
        if not host.startswith(("http://", "https://")) and host:
            host = f"http://{host}"
        return host, apikey

    def _emby_get_json(self, inst: Any, rel_url: str) -> Any:
        host, apikey = self._emby_creds(inst)
        if host and apikey:
            sep = "&" if "?" in rel_url else "?"
            url = f"{host}/emby/{rel_url.lstrip('/')}{sep}api_key={quote(apikey)}"
            sess = _session_for_url(url)
            r = sess.get(url, timeout=15)
            if 200 <= r.status_code < 300:
                return r.json()
        resp = inst.get_data(url=f"[HOST]{rel_url.lstrip('/')}")
        if resp is not None and callable(getattr(resp, "json", None)):
            return resp.json()
        return None

    def _emby_post(self, inst: Any, rel_url: str, payload: Optional[Dict[str, Any]] = None) -> bool:
        host, apikey = self._emby_creds(inst)
        if host and apikey:
            sep = "&" if "?" in rel_url else "?"
            url = f"{host}/emby/{rel_url.lstrip('/')}{sep}api_key={quote(apikey)}"
            sess = _session_for_url(url)
            r = sess.post(url, json=payload, timeout=15)
            return 200 <= r.status_code < 300
        try:
            resp = inst.post_data(url=f"[HOST]{rel_url.lstrip('/')}", data=json.dumps(payload) if payload else None)
            st = getattr(resp, "status_code", None)
            return bool(200 <= int(st) < 300) if st is not None else bool(resp)
        except Exception:
            return False

    def _emby_delete(self, inst: Any, rel_url: str) -> bool:
        host, apikey = self._emby_creds(inst)
        if not (host and apikey):
            return False
        sep = "&" if "?" in rel_url else "?"
        url = f"{host}/emby/{rel_url.lstrip('/')}{sep}api_key={quote(apikey)}"
        sess = _session_for_url(url)
        r = sess.delete(url, timeout=15)
        return 200 <= r.status_code < 300

    # --- Mac Worker helpers ---
    def ping_worker_quick(self, timeout: float = 2.0) -> Dict[str, Any]:
        if not self._worker_url:
            return {"ok": False, "error": "未配置 Worker 地址"}
        url = f"{self._worker_url}/health"
        try:
            sess = _session_for_url(url)
            r = sess.get(url, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                return data if isinstance(data, dict) else {"ok": True}
            return {"ok": False, "error": f"HTTP {r.status_code}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --- Notification ---
    def _notify(self, title: str, text: str) -> None:
        if not self._notify_enabled:
            return
        try:
            self.post_message(mtype=_MsgType.MediaServer, title=title, text=text)
        except Exception as e:
            logger.debug(f"【EmbySubRefiner】发送通知失败: {e}")

    # --- Polling & Queueing ---
    def _enqueue_manual_paths(self, raw_paths: str) -> int:
        media_files = core.scan_manual_media_paths(raw_paths)
        if not media_files:
            return 0
        with _POLL_LOCK:
            queue = self.get_queue_snapshot()
            queued_paths = {str(q.get("emby_path") or "") for q in queue}
            first_srv = next(iter(self._server_services().keys()), "")
            added = 0
            for mf in media_files:
                emby_p = core.map_local_to_emby(str(mf), self._local_path_prefix, self._emby_path_prefix)
                if emby_p in queued_paths:
                    continue
                nfo_meta = core.parse_nfo_metadata(mf.parent / f"{mf.stem}.nfo")
                queue.append(
                    {
                        "server_name": first_srv,
                        "user_id": "",
                        "user_name": "手动指定",
                        "item_id": "",
                        "title": nfo_meta.get("title") or mf.stem,
                        "original_title": nfo_meta.get("original_title") or "",
                        "emby_path": emby_p,
                        "status": "queued",
                        "enqueued_at": _now_str(),
                    }
                )
                queued_paths.add(emby_p)
                added += 1
            if added:
                self.save_data("queue", queue)
                logger.info(f"【EmbySubRefiner】手动入队 {added} 部影片")
        return added

    def _poll_emby_favorites(self) -> int:
        services = self._server_services()
        if not services:
            return 0
        allowed_users = {u.lower() for u in core.parse_csv_or_lines(self._watch_users)}
        path_prefixes = core.parse_csv_or_lines(self._path_prefix_filter)
        with _POLL_LOCK:
            processed = self.get_processed_set()
            queue = self.get_queue_snapshot()
            queued_ids = {str(q.get("item_id")) for q in queue if q.get("item_id")}
            added = 0

            for srv_name, srv in services.items():
                inst = getattr(srv, "instance", None)
                if not inst:
                    continue
                try:
                    users = self._emby_get_json(inst, "Users") or []
                except Exception as e:
                    logger.warning(f"【EmbySubRefiner】读取 Emby 用户失败 ({srv_name}): {e}")
                    continue
                for u in users:
                    uid = str(u.get("Id") or "").strip()
                    uname = str(u.get("Name") or "").strip()
                    if not uid:
                        continue
                    if allowed_users and uname.lower() not in allowed_users:
                        continue
                    try:
                        data = self._emby_get_json(
                            inst,
                            f"Users/{uid}/Items?Recursive=true&Filters=IsFavorite&IncludeItemTypes=Movie&Fields=Path,MediaSources,OriginalTitle",
                        ) or {}
                    except Exception as e:
                        logger.warning(f"【EmbySubRefiner】读取收藏失败 ({srv_name}/{uname}): {e}")
                        continue
                    for item in data.get("Items") or []:
                        if not core.should_process_favorite(item, path_prefixes, processed, queued_ids):
                            continue
                        item_id = str(item.get("Id") or "")
                        queue.append(
                            {
                                "server_name": srv_name,
                                "user_id": uid,
                                "user_name": uname,
                                "item_id": item_id,
                                "title": str(item.get("Name") or "").strip(),
                                "original_title": str(item.get("OriginalTitle") or "").strip(),
                                "emby_path": str(item.get("Path") or "").strip(),
                                "status": "queued",
                                "enqueued_at": _now_str(),
                            }
                        )
                        queued_ids.add(item_id)
                        added += 1

            if added:
                self.save_data("queue", queue)
                logger.info(f"【EmbySubRefiner】新增 {added} 部 Emby 收藏影片至精翻队列")
        return added

    def poll_and_process(self) -> None:
        if not self._enabled or _STOP_EVENT.is_set():
            return
        if not _RUN_LOCK.acquire(blocking=False):
            # Still poll Emby favorites so newly starred movies appear in the queue immediately
            try:
                self._poll_emby_favorites()
            except Exception as exc:
                logger.warning(f"【EmbySubRefiner】运行中实时扫描收藏异常: {exc}")
            return
        try:
            self._poll_emby_favorites()
            queue = self.get_queue_snapshot()
            if not queue:
                self._process_pending_115(force=False)
                return
            health = self.ping_worker_quick(timeout=3.0)
            if not health.get("ok"):
                logger.info(f"【EmbySubRefiner】Mac Worker 暂不在线 ({health.get('error')})，{len(queue)} 部任务继续排队等待")
                self._process_pending_115(force=False)
                return

            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="embysub_prefetch")
            prefetch_future: Optional[Future] = None
            prefetch_target_path = ""
            try:
                while queue and self._enabled and not _STOP_EVENT.is_set():
                    if not self.ping_worker_quick(timeout=2.0).get("ok"):
                        logger.info("【EmbySubRefiner】Mac Worker 离线，暂停队列等待恢复")
                        break
                    job = queue[0]
                    job_path = str(job.get("emby_path") or "").strip()
                    prefetched_wav: Optional[Path] = None
                    prefetched_tmpdir = ""

                    if prefetch_future is not None and prefetch_target_path == job_path:
                        try:
                            res = prefetch_future.result()
                            if res and res[0] == job_path and res[1].is_file() and res[1].stat().st_size >= 1024:
                                prefetched_wav = res[1]
                                prefetched_tmpdir = res[2]
                        except Exception as exc:
                            logger.warning(f"【EmbySubRefiner】预抽音轨异常，回退现场抽取: {exc}")
                        finally:
                            prefetch_future = None
                            prefetch_target_path = ""
                    elif prefetch_future is not None:
                        try:
                            stale = prefetch_future.result(timeout=0.1) if prefetch_future.done() else None
                            if stale and stale[2]:
                                shutil.rmtree(stale[2], ignore_errors=True)
                        except Exception:
                            pass
                        prefetch_future = None
                        prefetch_target_path = ""

                    def _maybe_prefetch_next() -> None:
                        nonlocal prefetch_future, prefetch_target_path
                        if not self._prefetch_audio or _STOP_EVENT.is_set() or prefetch_future is not None:
                            return
                        if len(queue) < 2:
                            return
                        nxt = queue[1]
                        nxt_path = str(nxt.get("emby_path") or "").strip()
                        if not nxt_path:
                            return
                        logger.info(f"【EmbySubRefiner】启动单槽预抽音轨流水线: {nxt.get('title') or nxt_path}")
                        prefetch_target_path = nxt_path
                        prefetch_future = executor.submit(self._prefetch_job_audio, nxt)

                    try:
                        ok = self._process_one_job(
                            job,
                            prefetched_wav=prefetched_wav,
                            on_submitted_cb=_maybe_prefetch_next,
                        )
                    finally:
                        if prefetched_tmpdir:
                            shutil.rmtree(prefetched_tmpdir, ignore_errors=True)

                    done_id = str(job.get("item_id") or "")
                    done_path = str(job.get("emby_path") or "").strip()
                    with _POLL_LOCK:
                        latest_q = self.get_queue_snapshot()
                        rem_q = []
                        removed = False
                        for q_item in latest_q:
                            if not removed and (
                                (done_id and str(q_item.get("item_id") or "") == done_id)
                                or (done_path and str(q_item.get("emby_path") or "").strip() == done_path)
                            ):
                                removed = True
                                continue
                            rem_q.append(q_item)
                        self.save_data("queue", rem_q)
                        queue = rem_q
                    if self._enabled and not _STOP_EVENT.is_set():
                        self._poll_emby_favorites()
                        queue = self.get_queue_snapshot()
                    if not ok:
                        if not self.ping_worker_quick(timeout=2.0).get("ok"):
                            break
            finally:
                if prefetch_future is not None:
                    try:
                        leftover = prefetch_future.result(timeout=5.0) if prefetch_future.done() else None
                        if leftover and leftover[2]:
                            shutil.rmtree(leftover[2], ignore_errors=True)
                    except Exception:
                        pass
                executor.shutdown(wait=False)
        finally:
            self._set_current_job(None)
            _RUN_LOCK.release()

    # --- Audio extraction ---
    @staticmethod
    def _find_ffmpeg() -> str:
        for cand in ("/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
            if Path(cand).is_file():
                return cand
        return shutil.which("ffmpeg") or "ffmpeg"

    def _extract_audio_wav(
        self,
        src_url_or_path: str,
        out_wav: Path,
        timeout_sec: int = 1200,
        stall_timeout_sec: int = 90,
    ) -> None:
        ffmpeg = self._find_ffmpeg()
        af_parts = ["aresample=async=1:first_pts=0"]
        if self._audio_normalize and self.asr_mode == "whisper":
            af_parts.append("highpass=f=80,dynaudnorm=f=150:g=15:p=0.9")
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            src_url_or_path,
            "-vn",
            "-af",
            ",".join(af_parts),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
        stderr_chunks: List[str] = []
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        def _drain_stderr() -> None:
            if not proc.stderr:
                return
            for line in proc.stderr:
                if len(stderr_chunks) < 40:
                    stderr_chunks.append(line.rstrip())

        err_t = threading.Thread(target=_drain_stderr, daemon=True)
        err_t.start()
        start_ts = time.time()
        last_growth_ts = start_ts
        last_size = 0
        grace_sec = 30.0
        try:
            while proc.poll() is None:
                if _STOP_EVENT.is_set():
                    proc.terminate()
                    raise RuntimeError("任务已中止，停止抽音轨")
                time.sleep(2.0)
                now = time.time()
                cur_size = out_wav.stat().st_size if out_wav.is_file() else 0
                if cur_size > last_size:
                    last_size = cur_size
                    last_growth_ts = now
                elapsed = now - start_ts
                if elapsed > timeout_sec:
                    proc.terminate()
                    raise RuntimeError(f"ffmpeg 抽音轨超过总超时 {timeout_sec}s")
                if elapsed > grace_sec and (now - last_growth_ts) > stall_timeout_sec:
                    proc.terminate()
                    raise RuntimeError(f"ffmpeg 抽音轨连续 {stall_timeout_sec}s 无进度，已主动中止")
            rc = proc.wait()
            err_t.join(timeout=2.0)
            if rc != 0 or not out_wav.is_file() or out_wav.stat().st_size < 1024:
                err = " | ".join(stderr_chunks).strip()[:300]
                raise RuntimeError(f"ffmpeg 抽音轨失败 (rc={rc}): {err}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except Exception:
                    proc.kill()

    # --- 115 Storage helpers (with 5-min folder cache, throttling, circuit breaker) ---
    def _ensure_115_dir(self, sc: Any, folder_path: str, storage_name: str) -> Optional[Any]:
        clean = "/" + folder_path.strip().strip("/")
        if clean == "/":
            return FileItem(storage=storage_name, path="/", fileid="0", type="dir")
        cached_target = _cache_get_folder(storage_name, clean)
        if cached_target:
            return cached_target

        parts = [p for p in clean.split("/") if p]
        cur_path = "/"
        cur_item = FileItem(storage=storage_name, path="/", fileid="0", type="dir")
        start_idx = 0
        for i in range(len(parts) - 1, 0, -1):
            anc_path = "/" + "/".join(parts[:i])
            anc_item = _cache_get_folder(storage_name, anc_path)
            if anc_item:
                cur_item = anc_item
                cur_path = anc_path
                start_idx = i
                break

        for part in parts[start_idx:]:
            next_path = f"{cur_path.rstrip('/')}/{part}"
            found = _cache_get_folder(storage_name, next_path)
            if not found:
                found = sc.get_item(FileItem(storage=storage_name, path=next_path + "/")) or sc.get_item(
                    FileItem(storage=storage_name, path=next_path)
                )
            if not found:
                found = sc.create_folder(cur_item, part)
                if not found:
                    found = sc.get_item(FileItem(storage=storage_name, path=next_path + "/")) or sc.get_item(
                        FileItem(storage=storage_name, path=next_path)
                    )
            if not found:
                return None
            _cache_set_folder(storage_name, next_path, found)
            cur_item = found
            cur_path = next_path
        return cur_item

    def _get_115_oper(self, sc: Any, storage_name: str) -> Optional[Any]:
        """Resolve the underlying 115 storage operator (MoviePilot StorageChain has no move_file)."""
        candidates: List[str] = []
        if storage_name:
            candidates.append(storage_name)
        if "u115" not in candidates:
            candidates.append("u115")
        for sname in candidates:
            try:
                oper = sc.run_module("storage_oper", storage=sname)
                if oper:
                    return oper
            except Exception:
                pass
        try:
            from app.modules.filemanager.storages.u115 import U115Pan  # type: ignore

            pan = U115Pan()
            pan.init_storage()
            return pan
        except Exception as e:
            logger.warning(f"【EmbySubRefiner】获取 115 操作器失败: {e}")
            return None

    def _upload_115_batch(
        self,
        sc: Any,
        cloud_dir: str,
        local_files: List[Path],
        storage_name: str,
    ) -> Tuple[List[Path], List[Dict[str, Any]]]:
        """Upload files gently to 115 (1x list_files lookup, upload delay, 1.5s delete cooldown, 403 breaker).

        Returns `(succeeded_paths, failed_pending_entries)`.
        """
        succeeded: List[Path] = []
        failed_entries: List[Dict[str, Any]] = []
        valid_files = [Path(fp) for fp in local_files if Path(fp).is_file()]
        if not valid_files:
            return succeeded, failed_entries

        clean_dir = "/" + cloud_dir.strip().strip("/")
        now = time.time()
        if now < _115_CIRCUIT_UNTIL:
            rem = int(_115_CIRCUIT_UNTIL - now)
            logger.info(f"【EmbySubRefiner】115 熔断冷却中（剩余 {rem}s），{len(valid_files)} 个文件直接入待补传队列: {clean_dir}")
            for fp in valid_files:
                failed_entries.append(
                    {"cloud_dir": clean_dir, "local_path": str(fp), "file_name": fp.name, "reason": f"熔断冷却中 ({rem}s)", "ts": _now_str()}
                )
            return succeeded, failed_entries

        with _U115_LOCK:
            dir_item = self._ensure_115_dir(sc, clean_dir, storage_name)
            if not dir_item:
                for fp in valid_files:
                    failed_entries.append(
                        {"cloud_dir": clean_dir, "local_path": str(fp), "file_name": fp.name, "reason": "115 目录不可达", "ts": _now_str()}
                    )
                return succeeded, failed_entries

            oper = self._get_115_oper(sc, storage_name)
            existing_map: Dict[str, Any] = {}
            try:
                for it in sc.list_files(dir_item, recursion=False) or []:
                    nm = str(getattr(it, "name", "") or "")
                    if nm and str(getattr(it, "type", "")).lower() == "file":
                        existing_map[nm] = it
            except Exception as e:
                logger.warning(f"【EmbySubRefiner】读取 115 目录列表失败 ({clean_dir}): {e}")

            delay = max(0.0, float(self._cloud115_upload_delay))
            circuit_tripped = False
            for idx, fp in enumerate(valid_files):
                if circuit_tripped:
                    failed_entries.append(
                        {"cloud_dir": clean_dir, "local_path": str(fp), "file_name": fp.name, "reason": "熔断保护跳过", "ts": _now_str()}
                    )
                    continue
                if idx > 0 and delay > 0:
                    time.sleep(delay)
                try:
                    if fp.name in existing_map:
                        old_it = existing_map[fp.name]
                        if oper and hasattr(oper, "delete"):
                            oper.delete(old_it)
                        else:
                            sc.delete_file(old_it)
                        time.sleep(1.5)
                    up = sc.upload_file(dir_item, fp, fp.name)
                    if up:
                        succeeded.append(fp)
                    else:
                        circuit_tripped = True
                        self._trip_115_circuit(f"上传返回空 ({fp.name})")
                        failed_entries.append(
                            {"cloud_dir": clean_dir, "local_path": str(fp), "file_name": fp.name, "reason": "上传返回空(疑似风控)", "ts": _now_str()}
                        )
                except Exception as ue:
                    err_s = str(ue)[:160]
                    if core.is_115_risk_error(err_s):
                        circuit_tripped = True
                        self._trip_115_circuit(err_s[:80])
                    failed_entries.append(
                        {"cloud_dir": clean_dir, "local_path": str(fp), "file_name": fp.name, "reason": err_s, "ts": _now_str()}
                    )
                    logger.warning(f"【EmbySubRefiner】上传 115 失败 ({clean_dir}/{fp.name}): {err_s}")
        return succeeded, failed_entries

    def _process_pending_115(self, force: bool = False) -> None:
        global _115_LAST_RETRY_TS
        pending = self.get_pending_115_snapshot()
        if not pending or _STOP_EVENT.is_set():
            return
        now = time.time()
        if now < _115_CIRCUIT_UNTIL:
            return
        if not force:
            if self._cloud115_retry_cooldown_min <= 0:
                return
            if (now - _115_LAST_RETRY_TS) < self._cloud115_retry_cooldown_min * 60:
                return
        sc = StorageChain() if StorageChain else None
        if not (sc and FileItem):
            return
        _115_LAST_RETRY_TS = now
        logger.info(f"【EmbySubRefiner】开始温和补传 115 待补传队列（共 {len(pending)} 个文件）")

        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for entry in pending:
            cdir, _ = core.pending_115_key(entry)
            if cdir:
                grouped.setdefault(cdir, []).append(entry)

        succeeded_keys: Set[Tuple[str, str]] = set()
        for cdir, items in grouped.items():
            if time.time() < _115_CIRCUIT_UNTIL or _STOP_EVENT.is_set():
                break
            fps = [Path(it["local_path"]) for it in items if it.get("local_path") and Path(it["local_path"]).is_file()]
            for it in items:
                lp = it.get("local_path") or ""
                if not lp or not Path(lp).is_file():
                    succeeded_keys.add(core.pending_115_key(it))
            if not fps:
                continue
            ok_fps, _fail = self._upload_115_batch(sc, cdir, fps, self._u115_storage_name)
            for fp in ok_fps:
                succeeded_keys.add((cdir.rstrip("/"), fp.name))

        if succeeded_keys:
            rem = core.prune_pending_115_entries(pending, succeeded_keys)
            self.save_data("pending_115", rem)
            logger.info(f"【EmbySubRefiner】115 补传完成: 成功 {len(succeeded_keys)} 个，剩余 {len(rem)} 个")

    def _move_115_folder(self, sc: Any, src_dir_path: str, dst_dir_path: str, storage_name: str) -> bool:
        src_clean = "/" + src_dir_path.strip().strip("/")
        dst_clean = "/" + dst_dir_path.strip().strip("/")
        dst_parent = str(PurePosixPath(dst_clean).parent)
        dst_name = PurePosixPath(dst_clean).name

        oper = self._get_115_oper(sc, storage_name)
        if not oper or not hasattr(oper, "move"):
            logger.warning("【EmbySubRefiner】未找到支持 move 的 115 操作器")
            return False

        src_item = (
            sc.get_item(FileItem(storage=storage_name, path=src_clean + "/"))
            or sc.get_item(FileItem(storage=storage_name, path=src_clean))
        )
        if not src_item:
            logger.warning(f"【EmbySubRefiner】115 源目录不存在: {src_clean}")
            return False

        parent_item = self._ensure_115_dir(sc, dst_parent, storage_name)
        if not parent_item:
            logger.warning(f"【EmbySubRefiner】无法创建 115 目标父目录: {dst_parent}")
            return False

        # Clean empty placeholder destination dir if present so move() won't collide
        dst_existing = (
            sc.get_item(FileItem(storage=storage_name, path=dst_clean + "/"))
            or sc.get_item(FileItem(storage=storage_name, path=dst_clean))
        )
        if dst_existing:
            try:
                dst_children = sc.list_files(dst_existing, recursion=False) or []
                if not dst_children:
                    sc.delete_file(dst_existing)
                    time.sleep(0.3)
            except Exception:
                pass

        # Primary: single atomic directory move via 115 /open/ufile/move (preserves pickcode)
        try:
            moved = bool(oper.move(src_item, Path(dst_parent), dst_name))
            if moved or sc.get_item(FileItem(storage=storage_name, path=dst_clean)):
                return True
        except Exception as e:
            logger.warning(f"【EmbySubRefiner】115 整目录 oper.move 失败，回退逐项迁移: {e}")

        # Fallback: create target folder & move every entry recursively using oper.move
        dst_item = self._ensure_115_dir(sc, dst_clean, storage_name)
        if not dst_item:
            return False
        ok_all = self._move_115_children_recursive(sc, oper, src_item, dst_clean, storage_name)
        if ok_all:
            try:
                sc.delete_file(src_item)
            except Exception:
                pass
        return ok_all

    def _move_115_children_recursive(
        self,
        sc: Any,
        oper: Any,
        src_dir_item: Any,
        dst_dir_path: str,
        storage_name: str,
    ) -> bool:
        children = sc.list_files(src_dir_item, recursion=False) or []
        ok_all = True
        for ch in children:
            cname = str(getattr(ch, "name", "") or PurePosixPath(str(getattr(ch, "path", ""))).name)
            ctype = str(getattr(ch, "type", "") or "").lower()
            if ctype == "dir":
                sub_dst = f"{dst_dir_path.rstrip('/')}/{cname}"
                sub_dst_item = self._ensure_115_dir(sc, sub_dst, storage_name)
                if not sub_dst_item or not self._move_115_children_recursive(sc, oper, ch, sub_dst, storage_name):
                    ok_all = False
            else:
                try:
                    if not oper.move(ch, Path(dst_dir_path), cname):
                        ok_all = False
                except Exception:
                    ok_all = False
        return ok_all

    def _resolve_job_stream_src(self, job: Dict[str, Any]) -> Tuple[Path, Path, str, str]:
        emby_path = str(job.get("emby_path") or "").strip()
        if not emby_path:
            raise RuntimeError("Emby 条目缺少 Path 路径")
        local_media = Path(core.map_emby_to_local(emby_path, self._emby_path_prefix, self._local_path_prefix))
        if not local_media.exists():
            raise RuntimeError(f"本地文件不存在: {local_media}")
        movie_dir = local_media.parent if local_media.is_file() else local_media
        stem = local_media.stem if local_media.is_file() else movie_dir.name
        if local_media.suffix.lower() == ".strm":
            stream_src = core.extract_strm_url(local_media)
            if not stream_src:
                raise RuntimeError(f".strm 文件为空: {local_media}")
        else:
            stream_src = str(local_media)
        return local_media, movie_dir, stem, stream_src

    def _prefetch_job_audio(self, job: Dict[str, Any]) -> Optional[Tuple[str, Path, str]]:
        emby_path = str(job.get("emby_path") or "").strip()
        tmpdir = tempfile.mkdtemp(prefix="embysub_pre_")
        try:
            _, _, _, stream_src = self._resolve_job_stream_src(job)
            wav_path = Path(tmpdir) / f"{uuid.uuid4().hex[:10]}.wav"
            self._extract_audio_wav(stream_src, wav_path)
            logger.info(f"【EmbySubRefiner】预抽音轨完成: {job.get('title') or emby_path}")
            return emby_path, wav_path, tmpdir
        except Exception as exc:
            logger.warning(f"【EmbySubRefiner】预抽音轨失败 ({job.get('title') or emby_path}): {exc}")
            shutil.rmtree(tmpdir, ignore_errors=True)
            return None

    def _ja_cache_dir(self) -> Path:
        d = self.get_data_path() / "ja_cache"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _prune_ja_cache(self, max_age_days: Optional[int] = None) -> int:
        days = self._ja_cache_days if max_age_days is None else core.clamp_int(max_age_days, 30, 0, 3650)
        if days <= 0:
            return 0
        cutoff = time.time() - days * 86400
        removed = 0
        try:
            cache_dir = self._ja_cache_dir()
            for f in cache_dir.glob("*.ja.srt"):
                try:
                    if f.is_file() and f.stat().st_mtime < cutoff:
                        f.unlink()
                        removed += 1
                except Exception:
                    continue
        except Exception:
            return removed
        if removed:
            logger.info(f"【EmbySubRefiner】已自动清理 {removed} 个超过 {days} 天的 .ja.srt 缓存")
        return removed

    def _find_cached_ja_srt(self, movie_dir: Path, stem: str, number: str = "") -> Optional[Path]:
        self._prune_ja_cache()
        candidates = [movie_dir / f"{stem}.ja.srt"] if self.asr_mode == "whisper" else []
        try:
            cache_dir = self._ja_cache_dir()
            candidates.append(cache_dir / core.ja_cache_name(stem, self.asr_mode))
            if number:
                candidates.append(cache_dir / core.ja_cache_name(number, self.asr_mode))
        except Exception:
            pass
        for cand in candidates:
            try:
                if cand.is_file() and cand.stat().st_size >= 64:
                    return cand
            except Exception:
                continue
        return None

    # --- Main single-job pipeline ---
    def _process_one_job(
        self,
        job: Dict[str, Any],
        prefetched_wav: Optional[Path] = None,
        on_submitted_cb: Optional[Any] = None,
    ) -> bool:
        t_start = time.time()
        item_id = str(job.get("item_id") or "")
        title = str(job.get("title") or "").strip()
        emby_path = str(job.get("emby_path") or "").strip()
        srv_name = str(job.get("server_name") or "")
        user_id = str(job.get("user_id") or "")
        whisper_model = self.whisper_model

        self._set_current_job(
            {
                "item_id": item_id,
                "title": title,
                "stage": "准备本地文件与 NFO",
                "progress": 2,
                "whisper_model": whisper_model,
                "asr_mode": self.asr_mode,
            }
        )

        srv = self._server_services().get(srv_name)
        emby_inst = getattr(srv, "instance", None) if srv else None

        try:
            local_media, movie_dir, stem, stream_src = self._resolve_job_stream_src(job)
            nfo_path = movie_dir / f"{stem}.nfo"
            nfo_meta = core.parse_nfo_metadata(nfo_path)

            # 1. Reuse cached .ja.srt OR extract 16kHz mono WAV (or reuse prefetched WAV)
            cached_ja_text = ""
            if self._reuse_ja_srt:
                cached_ja_path = self._find_cached_ja_srt(movie_dir, stem, str(nfo_meta.get("number") or ""))
                if cached_ja_path is not None:
                    try:
                        raw_ja = cached_ja_path.read_text(encoding="utf-8", errors="replace").strip()
                        if raw_ja and "-->" in raw_ja:
                            cached_ja_text = raw_ja
                            logger.info(f"【EmbySubRefiner】命中 .ja.srt 缓存，跳过抽音与听写: {cached_ja_path}")
                    except Exception as exc:
                        logger.warning(f"【EmbySubRefiner】读取 .ja.srt 缓存失败，将回退完整听写: {exc}")

            with tempfile.TemporaryDirectory(prefix="embysub_") as tmpdir:
                wav_path: Optional[Path] = None
                if not cached_ja_text:
                    if self.asr_mode != "whisper":
                        health = self.ping_worker_quick(timeout=5.0)
                        if self.asr_mode not in (health.get("asr_modes") or []):
                            raise RuntimeError("Worker 未就绪或不支持选定的日语方案，请检查多路安装")
                    if prefetched_wav is not None and prefetched_wav.is_file() and prefetched_wav.stat().st_size >= 1024:
                        wav_path = prefetched_wav
                        logger.info(f"【EmbySubRefiner】命中预抽音轨流水线，跳过抽音轨: {title}")
                    else:
                        self._set_current_job(
                            {
                                "item_id": item_id,
                                "title": title,
                                "number": nfo_meta.get("number", ""),
                                "stage": "ffmpeg 流式抽取音轨中...",
                                "progress": 5,
                                "whisper_model": whisper_model,
                                "asr_mode": self.asr_mode,
                            }
                        )
                        wav_path = Path(tmpdir) / f"{uuid.uuid4().hex[:10]}.wav"
                        self._extract_audio_wav(stream_src, wav_path)

                # 2. Build dynamic glossary & submit to Mac Worker
                glossary = core.build_job_glossary(
                    nfo_meta=nfo_meta,
                    custom_glossary_text=self._custom_glossary,
                    use_jav_dict=self._use_glossary,
                )
                job_id = uuid.uuid4().hex[:12]
                meta_payload = {
                    "job_id": job_id,
                    "whisper_model": whisper_model,
                    "asr_mode": self.asr_mode,
                    "source_language": self._source_language,
                    "audio_normalize": self._audio_normalize,
                    "translate_api_url": self._translate_api_url,
                    "translate_api_key": self._translate_api_key,
                    "translate_model": self._translate_model,
                    "translate_proxy": self._translate_proxy,
                    "batch_size": self._batch_size,
                    "context_window": self._context_window,
                    "max_retries": self._max_retries,
                    "vad_threshold": self._vad_threshold,
                    "enable_checkpoint": self._enable_checkpoint,
                    "auto_review": self._auto_review and self.asr_mode == "quiet" and not cached_ja_text,
                    "number": nfo_meta.get("number", ""),
                    "title_zh": title,
                    "actors": nfo_meta.get("actors", []),
                    "glossary": glossary,
                }
                submit_url = f"{self._worker_url}/jobs"
                sess = _session_for_url(submit_url)
                if cached_ja_text:
                    self._set_current_job(
                        {
                            "item_id": item_id,
                            "title": title,
                            "number": nfo_meta.get("number", ""),
                            "stage": "复用 .ja.srt 缓存，提交仅重翻中文...",
                            "progress": 10,
                            "whisper_model": whisper_model,
                            "asr_mode": self.asr_mode,
                        }
                    )
                    resp = sess.post(
                        submit_url,
                        json={**meta_payload, "jp_srt_text": cached_ja_text},
                        timeout=60,
                    )
                else:
                    meta_b64 = base64.b64encode(json.dumps(meta_payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
                    self._set_current_job(
                        {
                            "item_id": item_id,
                            "title": title,
                            "number": nfo_meta.get("number", ""),
                            "stage": "上传音轨至 Mac Worker...",
                            "progress": 10,
                            "whisper_model": whisper_model,
                            "asr_mode": self.asr_mode,
                        }
                    )
                    assert wav_path is not None
                    with open(wav_path, "rb") as wf:
                        resp = sess.post(
                            submit_url,
                            data=wf,
                            headers={
                                "Content-Type": "application/octet-stream",
                                "X-Job-Meta": meta_b64,
                            },
                            timeout=300,
                        )
                if resp.status_code not in (200, 202):
                    raise RuntimeError(f"Worker 提交失败: HTTP {resp.status_code} {resp.text[:200]}")

            if on_submitted_cb is not None:
                try:
                    on_submitted_cb()
                except Exception as exc:
                    logger.warning(f"【EmbySubRefiner】预抽回调触发异常: {exc}")

            # 3. Poll Worker until completion
            poll_url = f"{self._worker_url}/jobs/{job_id}"
            worker_result: Optional[Dict[str, Any]] = None
            while not _STOP_EVENT.is_set():
                time.sleep(5.0)
                r = sess.get(poll_url, timeout=15)
                if r.status_code != 200:
                    raise RuntimeError(f"Worker 查询失败: HTTP {r.status_code}")
                data = r.json()
                st = str(data.get("status") or "")
                w_prog = int(data.get("progress") or 0)
                mapped_prog = 10 + int(w_prog * 0.78)
                self._set_current_job(
                    {
                        "item_id": item_id,
                        "title": title,
                        "number": nfo_meta.get("number", ""),
                        "stage": str(data.get("stage") or st),
                        "progress": mapped_prog,
                        "whisper_model": whisper_model,
                        "asr_mode": self.asr_mode,
                    }
                )
                if st == "done":
                    if not cached_ja_text and data.get("asr_mode", "whisper") != self.asr_mode:
                        raise RuntimeError("Worker 返回的听写方案不一致，已停止写入")
                    worker_result = data
                    break
                if st in ("error", "cancelled"):
                    raise RuntimeError(str(data.get("error") or st))

            if not worker_result:
                raise RuntimeError("任务被中止")

            srt_text = core.sanitize_srt_text(str(worker_result.get("srt_text") or ""))
            ok_srt, seg_count, reason = core.validate_srt_text(srt_text)
            if not ok_srt:
                raise RuntimeError(f"字幕校验未通过: {reason}")

            # 4. Write local .chs.srt (+ optional backup)
            self._set_current_job(
                {
                    "item_id": item_id,
                    "title": title,
                    "stage": "写入字幕、补打角标并回传 115...",
                    "progress": 90,
                    "whisper_model": whisper_model,
                    "asr_mode": self.asr_mode,
                }
            )
            local_srt = movie_dir / f"{stem}.chs.srt"
            if self._backup_old_sub and local_srt.is_file():
                bak = movie_dir / f"{stem}.chs.srt.bak"
                shutil.copy2(local_srt, bak)
            local_srt.write_text(srt_text, encoding="utf-8")

            # Save source .ja.srt into plugin local cache only (do not pollute Emby library or 115)
            ja_srt_text = str(worker_result.get("jp_srt_text") or "").strip()
            if self._keep_ja_srt and ja_srt_text and "-->" in ja_srt_text:
                try:
                    cache_file = self._ja_cache_dir() / core.ja_cache_name(stem, self.asr_mode)
                    cache_file.write_text(ja_srt_text + ("\n" if not ja_srt_text.endswith("\n") else ""), encoding="utf-8")
                    self._prune_ja_cache()
                except Exception as exc:
                    logger.warning(f"【EmbySubRefiner】保存 .ja.srt 缓存失败: {exc}")

            updated_files: List[Path] = [local_srt]
            if self._add_sub_badge:
                updated_files.extend(core.restamp_sub_badge(movie_dir, stem, nfo_meta))
                if core.ensure_nfo_sub_tag(nfo_path):
                    updated_files.append(nfo_path)

            # 5. Optional full-folder migration FIRST (115 + local) so final upload hits 1 directory only
            cloud_warnings: List[str] = []
            old_cloud_dir = core.map_emby_to_115(
                str(PurePosixPath(emby_path).parent),
                self._emby_path_prefix,
                self._cloud115_path_prefix,
            )
            sc = StorageChain() if StorageChain else None
            dest_display = "原地入库"
            moved_new_emby_dir = ""
            final_cloud_dir = old_cloud_dir
            final_local_dir = movie_dir
            target_cloud_dir = core.compute_migration_target(old_cloud_dir, self._move_target_dir)
            if target_cloud_dir:
                self._set_current_job(
                    {
                        "item_id": item_id,
                        "title": title,
                        "stage": "整目录迁移至目标目录...",
                        "progress": 93,
                        "whisper_model": whisper_model,
                        "asr_mode": self.asr_mode,
                    }
                )
                target_local_dir = Path(
                    core.map_emby_to_local(target_cloud_dir, self._cloud115_path_prefix, self._local_path_prefix)
                )
                if sc and FileItem:
                    with _U115_LOCK:
                        moved_115 = self._move_115_folder(sc, old_cloud_dir, target_cloud_dir, self._u115_storage_name)
                    if not moved_115:
                        cloud_warnings.append(f"115 目录迁移失败: {old_cloud_dir} -> {target_cloud_dir}")
                        logger.warning(f"【EmbySubRefiner】115 目录迁移失败: {old_cloud_dir} -> {target_cloud_dir}")
                    else:
                        final_cloud_dir = target_cloud_dir
                        _FOLDER_CACHE.pop((self._u115_storage_name, old_cloud_dir.rstrip("/")), None)
                target_local_dir.parent.mkdir(parents=True, exist_ok=True)
                if target_local_dir.exists():
                    for item_fp in list(movie_dir.iterdir()):
                        dst_fp = target_local_dir / item_fp.name
                        if dst_fp.exists():
                            if dst_fp.is_dir():
                                shutil.rmtree(dst_fp)
                            else:
                                dst_fp.unlink()
                        shutil.move(str(item_fp), str(dst_fp))
                    try:
                        movie_dir.rmdir()
                    except Exception:
                        pass
                else:
                    shutil.move(str(movie_dir), str(target_local_dir))
                final_local_dir = target_local_dir
                dest_display = target_cloud_dir
                moved_new_emby_dir = core.map_local_to_emby(
                    str(target_local_dir), self._local_path_prefix, self._emby_path_prefix
                )

            # 6. Gently upload updated files to final 115 dir (1x list_files + delay + 1.5s delete cooldown + 403 breaker)
            final_upload_files = [final_local_dir / fp.name for fp in updated_files if (final_local_dir / fp.name).is_file()]
            if sc and FileItem and final_upload_files:
                self._set_current_job(
                    {
                        "item_id": item_id,
                        "title": title,
                        "stage": "按防风控节奏回传 115...",
                        "progress": 96,
                        "whisper_model": whisper_model,
                        "asr_mode": self.asr_mode,
                    }
                )
                _, fail_entries = self._upload_115_batch(sc, final_cloud_dir, final_upload_files, self._u115_storage_name)
                if fail_entries:
                    self._enqueue_pending_115(fail_entries)
                    cloud_warnings.append(f"{len(fail_entries)} 个文件已入 115 待补传队列")

            # 7. Refresh Emby
            if emby_inst:
                old_emby_dir = str(PurePosixPath(emby_path).parent)
                if moved_new_emby_dir:
                    self._emby_post(
                        emby_inst,
                        "Library/Media/Updated",
                        {
                            "Updates": [
                                {"Path": old_emby_dir, "UpdateType": "Deleted"},
                                {"Path": moved_new_emby_dir, "UpdateType": "Created"},
                            ]
                        },
                    )
                elif item_id:
                    self._emby_post(
                        emby_inst,
                        f"Items/{item_id}/Refresh?Recursive=true&MetadataRefreshMode=FullRefresh"
                        "&ImageRefreshMode=FullRefresh&ReplaceAllMetadata=true&ReplaceAllImages=true",
                    )
                else:
                    self._emby_post(
                        emby_inst,
                        "Library/Media/Updated",
                        {"Updates": [{"Path": old_emby_dir, "UpdateType": "Modified"}]},
                    )

                if self._unfavorite_after_done and user_id and item_id:
                    self._emby_delete(emby_inst, f"Users/{user_id}/FavoriteItems/{item_id}")

            # 8. Record processed & history
            if item_id:
                processed = self.get_processed_set()
                processed.add(item_id)
                self.save_data("processed", sorted(processed))

            elapsed = round(time.time() - t_start, 1)
            review = worker_result.get("review") or {}
            if meta_payload["auto_review"] and not review:
                review = {"state": "unavailable"}
            review_note = ui.review_text(review)
            if review_note:
                logger.info(f"【EmbySubRefiner】{review_note}")
            hist_status = "success" if not cloud_warnings else "partial"
            warn_text = ("\n115 告警：" + "；".join(cloud_warnings[:4])) if cloud_warnings else ""
            self._append_history(
                {
                    "item_id": item_id,
                    "title": title or stem,
                    "whisper_model": whisper_model,
                    "asr_mode": self.asr_mode,
                    "segments": seg_count,
                    "asr_seconds": worker_result.get("asr_seconds", {}),
                    "review": review,
                    "retranslated": bool(cached_ja_text),
                    "elapsed_sec": elapsed,
                    "dest_dir": dest_display,
                    "status": hist_status,
                    "error": "；".join(cloud_warnings[:4]) if cloud_warnings else "",
                    "finished_at": _now_str(),
                }
            )
            self._notify(
                "收藏精翻字幕完成" if not cloud_warnings else "精翻完成（115 同步存在告警）",
                f"影片：{title or stem}\n方案：{core.ASR_LABELS[self.asr_mode]}\n字幕：{seg_count} 条\n耗时：{elapsed}s\n目录：{dest_display}{warn_text}" + (f"\n{review_note}" if review_note else ""),
            )
            logger.info(f"【EmbySubRefiner】完成: {title or stem} ({seg_count} 条, {elapsed}s -> {dest_display}, 115告警={len(cloud_warnings)})")
            return True
        except Exception as e:
            elapsed = round(time.time() - t_start, 1)
            logger.error(f"【EmbySubRefiner】处理失败 ({title or item_id}): {e}")
            self._append_history(
                {
                    "item_id": item_id,
                    "title": title or item_id,
                    "whisper_model": whisper_model,
                    "asr_mode": self.asr_mode,
                    "segments": 0,
                    "elapsed_sec": elapsed,
                    "dest_dir": "-",
                    "status": "failed",
                    "error": str(e),
                    "finished_at": _now_str(),
                }
            )
            self._notify("收藏精翻字幕失败", f"影片：{title or item_id}\n原因：{e}")
            return False
