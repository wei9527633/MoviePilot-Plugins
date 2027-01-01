"""qB space reservations and authenticated Sakura activity leases."""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import requests

from app.log import logger

GIB = 1024**3


def remaining(t):
    if float(t.progress) == 1:
        return 0
    left = int(getattr(t, "amount_left", -1))
    if left <= 0:
        left = int(getattr(t, "total_size", 0)) - int(getattr(t, "completed", 0))
    if left <= 0:
        raise ValueError("无法确定下载剩余量")
    return left


def running(t):
    return (float(t.progress) < 1 and not str(t.state).lower().startswith(
        ("stopped", "paused", "error", "missing")))


def managed(t):
    return bool({"JavOrganizer", "LTX破解"} & {tag.strip() for tag in t.tags.split(",")})


def budget(path, threshold, reserved):
    return shutil.disk_usage(path).free - math.ceil(max(0, threshold) * GIB) - reserved


def notify(plugin, downloading):
    url = getattr(getattr(plugin, "_translator", None), "mac_url", "")
    if not url:
        return
    batch = (plugin._manual_rescrape_status.get("running") or plugin._batch_retranslate_status.get("running")
             or plugin._ltx_lock.locked() or plugin._local_scan_lock.locked() or plugin._scan_lock.locked())
    mode = "batch" if batch else "download" if downloading else "idle"
    try:
        key = Path("/config/embysubrefiner-v2/private/worker.key").read_text().strip()
        with requests.Session() as session:
            session.trust_env = False
            session.post(url.rsplit("/", 1)[0] + "/activity", json={"mode": mode},
                         headers={"Authorization": "Bearer " + key}, timeout=(2, 4), allow_redirects=False)
    except (OSError, requests.RequestException):
        pass  # The worker expires the lease independently.


def check(plugin):
    if not plugin._enabled:
        return
    active = False
    try:
        if plugin._config.get("mteam_enabled"):
            dirs = plugin._watch_local_dirs()
            if not dirs:
                return
            threshold = float(plugin._config.get("mteam_min_free_gb", 100) or 0)
            reserved, owned = 0, []
            for name, qb in plugin._get_qb_services():
                rows, failed = qb.get_torrents()
                if failed or rows is None:
                    raise ValueError("qB")
                for t in rows:
                    if running(t):
                        reserved += remaining(t)
                        if managed(t):
                            active = True
                            if plugin._mteam_store.get_state(f"owner:{name}:{t.hash.lower()}"):
                                owned.append((qb, t.hash))
            if threshold > 0 and budget(dirs[0], threshold, reserved) < 0 and owned:
                stopped = sum(bool(qb.stop_torrents(ids=[h])) for qb, h in owned)
                logger.warning(f"[JavOrganizer] 预计剩余空间不足，暂停自有下载 {stopped}/{len(owned)}，需手动恢复")
                active = False
    except Exception as exc:
        logger.warning(f"[JavOrganizer] qB 空间核对失败 {type(exc).__name__}")
    finally:
        notify(plugin, active)
