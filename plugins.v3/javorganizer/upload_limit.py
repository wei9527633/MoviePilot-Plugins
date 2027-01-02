"""Temporarily reserve upstream bandwidth for a real 115 multipart upload."""
from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path

from app.log import logger

from .cloud115 import PROVIDERS

CAP = 100 * 1024
MIN_PROFILE_BYTES = 10 * 1024 * 1024
KEY = "qb_115_upload_restore"
# Shared by old and new instances when MoviePilot reloads the plugin.
_runtime = vars(sys).setdefault("_javorganizer_upload_limit", {"lock": threading.RLock(), "users": 0})


def _saved(store):
    return json.loads(store.get_state(KEY, "{}") or "{}")


def _identity(qb):
    return hashlib.sha256(str((qb._host, qb._port)).encode()).hexdigest()


def _client(qb):
    if not getattr(qb, "qbc", None):
        qb.transfer_info()
    return qb.qbc


def recover(plugin):
    """Restore owned limits after the last transfer, including interrupted sessions."""
    store = getattr(plugin, "_mteam_store", None)
    if not store:
        return
    with _runtime["lock"]:
        if _runtime["users"]:
            return
        try:
            pending = _saved(store)
            if not pending:
                return
            services = dict(plugin._get_qb_services(allow_fallback_all=True))
            for name, entry in list(pending.items()):
                qb = services.get(name)
                if not qb or _identity(qb) != entry["host"]:
                    continue
                client = _client(qb)
                if str(client.transfer_speed_limits_mode()) != entry["mode"]:
                    continue
                if int(client.transfer_upload_limit()) == CAP:
                    client.transfer_set_upload_limit(limit=entry["previous"])
                    if int(client.transfer_upload_limit()) != entry["previous"]:
                        continue
                    logger.info("[JavOrganizer] 115 上传结束，已恢复 qB 上传上限")
                # User changes made during an upload always take precedence.
                del pending[name]
                store.set_state(KEY, json.dumps(pending))
        except Exception as exc:
            logger.warning(f"[JavOrganizer] 恢复 qB 限速待重试 ({type(exc).__name__})")


def _begin(plugin):
    with _runtime["lock"]:
        _runtime["users"] += 1
        if _runtime["users"] != 1:
            return
        try:
            store = plugin._mteam_store
            pending = _saved(store)
            for name, qb in plugin._get_qb_services():
                if name in pending:
                    continue
                client = _client(qb)
                mode = str(client.transfer_speed_limits_mode())
                previous = int(client.transfer_upload_limit())
                if previous < -1 or 0 < previous <= CAP:
                    continue
                pending[name] = dict(mode=mode, previous=previous, host=_identity(qb))
                store.set_state(KEY, json.dumps(pending))
                if str(client.transfer_speed_limits_mode()) == mode and int(client.transfer_upload_limit()) == previous:
                    client.transfer_set_upload_limit(limit=CAP)
                    logger.info("[JavOrganizer] 115 开始分片上传，qB 上传上限调整为 100 KiB/s")
        except Exception as exc:
            logger.warning(f"[JavOrganizer] 无法临时调整 qB 上传上限 ({type(exc).__name__})")


def upload(plugin, send, folder, source, name):
    """Both supported providers enter oss2.Bucket.upload_part only after instant transfer misses."""
    if not getattr(plugin, "_config", {}).get("qb_limit_115_upload") or sys.getprofile() is not None:
        return send(folder, source, name)
    storage = getattr(folder, "storage", None) or plugin._cloud_storage_name()
    if storage not in PROVIDERS:
        return send(folder, source, name)
    try:
        if source is not None and Path(source).is_file() and Path(source).stat().st_size < MIN_PROFILE_BYTES:
            return send(folder, source, name)
    except OSError:
        pass
    started = False

    def observe(frame, event, arg):
        nonlocal started
        if event == "call" and frame.f_code.co_name == "upload_part" and frame.f_globals.get("__name__") == "oss2.api":
            # Only this thread, and only until the first part. No SDK or global hooks.
            sys.setprofile(None)
            started = True
            _begin(plugin)

    try:
        sys.setprofile(observe)
        return send(folder, source, name)
    finally:
        if sys.getprofile() is observe:
            sys.setprofile(None)
        if started:
            with _runtime["lock"]:
                _runtime["users"] -= 1
                recover(plugin)
