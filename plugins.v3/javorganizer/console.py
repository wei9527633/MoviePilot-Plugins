"""Read models for the MoviePilot dashboard and explicitly requested diagnostics."""
from __future__ import annotations

import io
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import requests

from . import maintenance, upgrades, issue_ops, recovery
from .batch_offline import BatchOfflineManager
from .db import connect_db

SITES = {
    "r18dev": "r18.dev", "dmm": "www.dmm.co.jp", "javbus": "www.javbus.com",
    "javdb": "javdb.com", "avbase": "www.avbase.net", "mgstage": "www.mgstage.com",
    "jav321": "www.jav321.com", "javmenu": "javmenu.com", "javgg": "javgg.net",
    "fc2": "fc2ppvdb.com", "madou": "madou.club",
}


def overview(plugin, busy):
    state = maintenance.dashboard(plugin)
    state.pop("issues")
    state["stats"] = plugin._get_history_summary()
    state["enabled"] = plugin._enabled
    state["version"] = plugin.plugin_version
    state["subtitle_prefetch"] = plugin._lookahead.status()
    state["pending"] = len(plugin._get_pending_115_uploads())
    state["busy"] = busy
    state["offline"] = plugin._batch_offline.get_status()
    state["manual"] = {k: v for k, v in plugin._load_manual_status().items()
                       if k in ("running", "done", "total", "failed", "ok", "skipped", "current")}
    state["retranslate"] = {k: v for k, v in plugin._batch_retranslate_status.items()
                            if k in ("running", "done", "total")}
    state["monitor"] = bool(plugin._config.get("cloud115_enabled"))
    state.update(mteam=bool(plugin._config.get("mteam_enabled")),
                 cleanup=bool(plugin._config.get("qb_auto_delete_enabled", True)),
                 resume=bool(plugin._config.get("quota_resume")))
    state["upgrades"] = [{k: r.get(k) for k in ("number", "phase", "reason", "destination", "rollback", "origin")}
                         for r in list(upgrades.ledger(getattr(plugin, "_mteam_store", None), history=True).values())[:30]]
    state["provider"] = plugin._translator.provider
    state["mac_managed"] = bool(getattr(plugin._translator, "mac_url", ""))
    state["sites"] = [k for k in plugin._scraper.enabled_sources if k in SITES]
    state["dict_ready"] = bool(plugin._dict_pack and plugin._dict_pack.enabled and plugin._dict_pack.is_ready())
    with connect_db(plugin._history_db) as db:
        checked, missing = db.execute("SELECT count(*),sum(missing) FROM library_checks").fetchone()
        state.update(checked=checked, missing=missing or 0)
    return state


def remember(plugin, result):
    with connect_db(plugin._history_db) as db:
        for item in result.get("items", []):
            if "video" not in item or item.get("error"):
                continue
            missing = int(not item["video"] or any(not item[k] for k in ("nfo", "poster", "subtitle")))
            db.execute("INSERT OR REPLACE INTO library_checks VALUES(?,?,?,?)",
                       (item["id"], json.dumps(item, ensure_ascii=False), missing, int(time.time())))


def feed(plugin, section, query, state, page, limit):
    issues = section == "issues"
    limit = min(48, max(1, limit))
    page = max(1, page)
    query = query.strip().lower()[:150]
    args = [query]
    if issues:
        path = plugin._watcher.db_path
        table = "issues"
        fields = "id,file_key,src,reason,attempts,retry_at,corrected,target"
        where = "instr(lower(src||' '||coalesce(corrected,'')),?)>0"
        if state == "scheduled":
            where += " AND retry_at=0"
        elif state == "manual":
            where += " AND retry_at<0 AND reason IN ('network','no_meta','verify','subtitle','conflict','qb_timeout','qb_failed','qb_review')"
        elif state == "review":
            where += " AND reason IN ('verify','subtitle','conflict','qb_failed','qb_timeout','qb_review')"
        elif state in maintenance.REASONS:
            where += " AND reason=? AND retry_at<>0"
            args.append(state)
        order = "id DESC"
    else:
        path = plugin._history_db
        table = "organize_history h LEFT JOIN library_checks c ON h.id=c.history_id"
        fields = ("h.id,h.number,h.title,h.src_path,h.dest_path,h.created_at,h.badges,h.status,"
                  "h.entry_type,h.subtitle_source,h.message,h.storage,c.payload,c.checked_at")
        where = "instr(lower(h.number||' '||coalesce(h.title,'')||' '||h.dest_path||' '||h.src_path),?)>0"
        if state == "missing":
            where += " AND c.missing=1"
        elif state == "complete":
            where += " AND c.missing=0"
        elif state == "today":
            where += " AND h.status='成功' AND h.created_at LIKE ?"
            args.append(datetime.now().strftime("%Y-%m-%d") + "%")
        elif state in ("成功", "失败", "跳过"):
            where += " AND h.status=?"
            args.append(state)
        order = "h.id DESC"
    with connect_db(path) as db:
        db.row_factory = sqlite3.Row
        total = db.execute(f"SELECT count(*) FROM {table} WHERE {where}", args).fetchone()[0]
        page = min(page, max(1, (total + limit - 1)//limit))
        sql = f"SELECT {fields} FROM {table} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
        items = [dict(row) for row in db.execute(sql, [*args, limit, (page-1)*limit])]
    for row in items:
        if issues:
            row["inflight"] = row["reason"].startswith("qb_") and row["src"] in getattr(plugin, "_rescue_inflight", ())
            row["progress"] = recovery.PROGRESS.get(row["src"], "等待整理") if row["inflight"] else ""
            row["stamp"] = issue_ops.signature(row)
            row.pop("file_key")
            row["label"] = maintenance.REASONS.get(row["reason"], "待复核")
        else:
            row["check"] = json.loads(row.pop("payload") or "{}")
            row["quality"] = plugin._extract_quality_label(Path(row["dest_path"]).name)
    return {"items": items, "total": total, "page": page}


def thumbnail(plugin, history_id):
    """Resolve only a recorded sibling poster. Never accept a path or a URL from the client."""
    from PIL import Image
    from fastapi import Response
    with connect_db(plugin._history_db) as db:
        row = db.execute("SELECT dest_path FROM organize_history WHERE id=? AND status='成功'",
                         (history_id,)).fetchone()
    headers = {"Cache-Control": "private, max-age=120"}
    if row:
        video = Path(row[0])
        if video.is_absolute() and ".." not in video.parts and video.parent.resolve() == video.parent:
            for ext in (".jpg", ".jpeg", ".png", ".webp"):
                path = video.with_name(video.stem + "-poster" + ext)
                try:
                    if path.is_symlink() or not path.is_file() or path.stat().st_size > 25 * 1024**2:
                        continue
                    with Image.open(path) as image:
                        if image.width * image.height > 32_000_000:
                            continue
                        image.thumbnail((320, 480))
                        out = io.BytesIO()
                        image.convert("RGB").save(out, format="JPEG", quality=80)
                        return Response(out.getvalue(), media_type="image/jpeg", headers=headers)
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
    return Response(status_code=204, headers=headers)


def diagnose(plugin, service):
    """Use saved settings and fixed test inputs. No submissions, cleanup or account changes."""
    try:
        if service == "115":
            cookie = plugin._resolve_115_cookie()
            if not cookie:
                return "没有可用的 115 Cookie，无法查询离线额度"
            r = requests.get("https://115.com/web/lixian/?ct=lixian&ac=get_quota_package_info",
                             headers=BatchOfflineManager._headers(cookie), timeout=12)
            r.raise_for_status()
            data = r.json()
            if data.get("state") is False:
                return "115 未通过验证，请检查 Cookie 或稍后重试"
            remaining = int(data["surplus"] if "surplus" in data else data["package"]["1"]["surplus"])
            return f"115 离线授权有效，剩余额度 {remaining} 项"
        if service == "qb":
            results = []
            for name, qb in plugin._get_qb_services():
                try:
                    _, failed = qb.get_torrents()
                    results.append(f"{name} " + ("读取失败" if failed else "连接正常"))
                except Exception:
                    results.append(f"{name} 连接失败")
            return " · ".join(results) or "没有可用的 qB 下载器"
        if service == "ai":
            tr = plugin._translator
            if tr.provider == "google":
                text = tr._translate_google("今日は晴れです。")
            elif tr.is_ai_ready():
                text, _, used = tr.translate_title_and_plot("今日は晴れです。")
                if not used:
                    text = ""
            else:
                return "翻译服务未配置、已关闭或正在冷却"
            return ("测试译文　" + text[:100]) if text else "未收到译文，请检查服务设置"
        if service in SITES and service in plugin._scraper.enabled_sources:
            until = plugin._scraper.health().get(service, {}).get("until_ts", 0)
            if until > time.time():
                return f"{service} 冷却中，已跳过"
            started = time.monotonic()
            with requests.get("https://" + SITES[service] + "/", proxies=plugin._scraper.client._proxies,
                              timeout=6, stream=True, allow_redirects=False) as response:
                return f"{service} HTTP {response.status_code} · {(time.monotonic()-started):.1f} 秒"
    except Exception as exc:
        return f"{service} 检查失败（{type(exc).__name__}）"
    return "未启用此服务"
