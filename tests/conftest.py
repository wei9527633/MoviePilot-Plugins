"""Local pytest bootstrap: install lightweight MoviePilot `app.*` stubs only when absent."""
from __future__ import annotations

import logging
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock


def _ensure_moviepilot_stubs() -> None:
    try:
        import app.plugins  # noqa: F401
        return
    except ImportError:
        pass

    def _mkpkg(name: str) -> types.ModuleType:
        mod = sys.modules.get(name)
        if mod is None:
            mod = types.ModuleType(name)
            mod.__path__ = []  # type: ignore[attr-defined]
            sys.modules[name] = mod
        return mod

    for pkg in (
        "app",
        "app.chain",
        "app.core",
        "app.db",
        "app.helper",
        "app.plugins",
        "app.schemas",
        "app.modules",
        "app.modules.filemanager",
        "app.modules.filemanager.storages",
    ):
        _mkpkg(pkg)

    class _PluginBase:
        def __init__(self, *args, **kwargs):
            pass

        def get_data_path(self) -> Path:
            return Path(".")

        def get_config(self) -> dict:
            return {}

        def update_config(self, cfg: dict) -> None:
            pass

        def post_message(self, *args, **kwargs) -> None:
            pass

    sys.modules["app.plugins"]._PluginBase = _PluginBase  # type: ignore[attr-defined]

    class FileItem:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
            for k in (
                "storage",
                "type",
                "path",
                "name",
                "basename",
                "extension",
                "size",
                "fileid",
                "parent_fileid",
                "modify_time",
                "pickcode",
            ):
                if not hasattr(self, k):
                    setattr(self, k, None)

    class RefreshMediaItem:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    class TransferInfo:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    schemas = sys.modules["app.schemas"]
    schemas.FileItem = FileItem  # type: ignore[attr-defined]
    schemas.RefreshMediaItem = RefreshMediaItem  # type: ignore[attr-defined]
    schemas.TransferInfo = TransferInfo  # type: ignore[attr-defined]

    types_mod = types.ModuleType("app.schemas.types")

    class _EnumVal(str):
        @property
        def value(self) -> str:
            return str(self)

    class _Enum:
        def __getattr__(self, name: str) -> _EnumVal:
            return _EnumVal(name)

    types_mod.ChainEventType = _Enum()  # type: ignore[attr-defined]
    types_mod.EventType = _Enum()  # type: ignore[attr-defined]
    types_mod.MediaType = _Enum()  # type: ignore[attr-defined]
    types_mod.NotificationType = _Enum()  # type: ignore[attr-defined]
    sys.modules["app.schemas.types"] = types_mod

    sc_mod = types.ModuleType("app.chain.storage")
    sc_mod.StorageChain = MagicMock  # type: ignore[attr-defined]
    sys.modules["app.chain.storage"] = sc_mod

    cfg_mod = types.ModuleType("app.core.config")
    cfg_mod.settings = types.SimpleNamespace(PROXY=None, PROXY_HOST=None, API_TOKEN="test", USER_AGENT="MoviePilot")  # type: ignore[attr-defined]
    sys.modules["app.core.config"] = cfg_mod

    ev_mod = types.ModuleType("app.core.event")
    ev_mod.Event = MagicMock  # type: ignore[attr-defined]

    class _EventManager:
        def register(self, *args, **kwargs):
            return lambda fn: fn

    ev_mod.eventmanager = _EventManager()  # type: ignore[attr-defined]
    sys.modules["app.core.event"] = ev_mod

    for modname, attr in (
        ("app.db.site_oper", "SiteOper"),
        ("app.helper.downloader", "DownloaderHelper"),
        ("app.helper.mediaserver", "MediaServerHelper"),
    ):
        m = types.ModuleType(modname)
        setattr(m, attr, MagicMock)
        sys.modules[modname] = m

    log_mod = types.ModuleType("app.log")
    log_mod.logger = logging.getLogger("moviepilot")  # type: ignore[attr-defined]
    sys.modules["app.log"] = log_mod


_ensure_moviepilot_stubs()
