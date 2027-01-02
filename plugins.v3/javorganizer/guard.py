"""qB space reservations and authenticated Sakura activity leases."""
from __future__ import annotations

import json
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


PAUSED = "space_paused:v1"


def identity(t, owner):
    return [owner, str(getattr(t, "save_path", "") or ""), int(getattr(t, "added_on", 0) or 0)]


def manage(plugin, dirs, threshold):
    store = plugin._mteam_store
    saved = json.loads(store.get_state(PAUSED, "{}"))
    reserved = 0
    owned, waiting = [], []
    active = False
    for name, qb in plugin._get_qb_services():
        rows, failed = qb.get_torrents()
        if failed or rows is None:
            raise ValueError("qB")
        marks = saved.setdefault(name, {})
        observed = set()
        for t in rows:
            live = running(t)
            if live:
                reserved += remaining(t)
            if not managed(t) or float(t.progress) >= 1:
                continue
            active |= live
            h = str(t.hash).lower()
            owner = store.get_state(f"owner:{name}:{h}")
            if not owner:
                continue
            stamp = identity(t, owner)
            if live:
                owned.append((name, qb, h, stamp, remaining(t)))
            elif (str(t.state).lower() in ("pauseddl", "stoppeddl") and marks.get(h) == stamp
                  and stamp[1] and stamp[2] > 0):
                observed.add(h)
                waiting.append((remaining(t), name, qb, h, stamp))
        # Manual starts, removals, completed or re-added torrents lose the old pause claim.
        for h in set(marks) - observed:
            del marks[h]

    def persist():
        value = json.dumps({k:v for k,v in saved.items() if v}, sort_keys=True)
        if store.get_state(PAUSED, "{}") != value:
            store.set_state(PAUSED, value)

    persist()
    available = budget(dirs[0], threshold, reserved)
    if threshold > 0 and available < 0:
        stopped_hashes = set()
        for name, qb, h, stamp, left in sorted(owned, key=lambda entry: -entry[-1]):
            if not plugin._enabled or not plugin._config.get("mteam_enabled"):
                break
            if qb.stop_torrents(ids=[h]):
                saved[name][h] = stamp
                stopped_hashes.add((name, h))
                persist()
                logger.warning(f"[JavOrganizer] 预计剩余空间不足，已请求暂停 {stamp[0]}，空间充足后自动恢复")
                available += left
                if available >= 0:
                    break
        if stopped_hashes and len(stopped_hashes) == len(owned):
            active = False
        return active

    # Do not spend the same free bytes twice. Leave a cushion for unrelated writes.
    for left, name, qb, h, stamp in sorted(waiting, key=lambda entry: entry[0]):
        if not plugin._enabled or not plugin._config.get("mteam_enabled"):
            break
        if available < left + GIB:
            break
        if qb.start_torrents(ids=[h]):
            available -= left
            del saved[name][h]
            persist()
            active = True
            logger.info(f"[JavOrganizer] 空间充足，已请求恢复下载 {stamp[0]}")
    return active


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
            active = manage(plugin, dirs, threshold)
    except Exception as exc:
        logger.warning(f"[JavOrganizer] qB 空间核对失败 {type(exc).__name__}")
    finally:
        notify(plugin, active)
