"""MoviePilot v3 plugin: JavOrganizer (成人电影刮削整理)."""
from __future__ import annotations

import base64
import json
import os
import queue as _queue_mod
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from apscheduler.triggers.interval import IntervalTrigger

from app.chain.storage import StorageChain
from app.core.config import settings
from app.core.event import Event, eventmanager
from app.db.site_oper import SiteOper
from app.helper.downloader import DownloaderHelper
from app.helper.mediaserver import MediaServerHelper
from app.log import logger
from app.plugins import _PluginBase
from app.schemas import FileItem, RefreshMediaItem
try:
    from app.schemas.types import ChainEventType, EventType, MediaType, NotificationType
except Exception:  # pragma: no cover
    from app.schemas.types import ChainEventType, EventType, MediaType  # type: ignore

    NotificationType = None  # type: ignore

from . import upload_limit, recovery, pipeline, replacement_files
from . import console, maintenance, guard, upgrades, issue_ops
from .db import connect_db, init_db_wal, is_in_mirror_root
from .artwork import (
    WATERMARK_FONTS,
    WATERMARK_STYLES,
    _resolve_proxy,
    download_extrafanart_files,
    download_image,
    generate_artwork_files,
    list_custom_font_files,
    render_style_preview_bytes,
)
from .batch_offline import BatchOfflineManager
from .cloud115 import (
    Cloud115Watcher, NATIVE, PLUS, PROVIDERS, stream_url,
    SYSTEM_JUNK_DIRS,
    is_cleanable_manual_source_dir,
    is_cleanable_watch_subfolder,
    is_disposable_cloud_entry,
    is_junk_ad_file,
)
from .dict_pack import DEFAULT_DICT_PACK_BASE_URL, TranslationDictPack
from .models import ActorInfo, JavMetadata, ParsedFile, SubtitleResult
from .mteam import MTeamClient, MTeamRateLimitError, MTeamStore, detect_mteam_features, is_torrent_free, torrent_hashes
from .nfo import write_nfo
from .parser import apply_forced_feature_tag, is_video_file, parse_file
from .router import (
    DEFAULT_FILE_TEMPLATE,
    DEFAULT_FOLDER_TEMPLATE,
    DEFAULT_MULTI_ACTOR_LABEL,
    DEFAULT_MULTI_ACTOR_THRESHOLD,
    DEFAULT_ROUTING_RULES,
    DEFAULT_TARGET_ROOT,
    DEFAULT_UNKNOWN_ACTOR,
    build_target_paths,
    parse_routing_rules,
    resolve_target_dir,
)
from .safety import assign_subs, bonus_main, cleanup_files, match_subs, qb_manifest, same_cloud_file, stable_listing, subtitle_language, subtitle_name
from .scrapers import ScraperEngine
from .subtitles import SUB_EXTS, SubtitleFinder, probe_video_duration_sec, stream_cid
from .tg_bot import TgOfflineBot
from .translator import DEFAULT_GEMINI_MODEL, SakuraUnavailable, Translator, _is_pure_english_text

_RT = getattr(sys, "_javorganizer_runtime_locks", None)
if not isinstance(_RT, dict):
    _RT = {
        "post": threading.Lock(),
        "u115": threading.RLock(),
        "scan_115": threading.Lock(),
        "scan_local": threading.Lock(),
        "ck_alert_ts": 0.0,
        "manual_stop": threading.Event(),
    }
    setattr(sys, "_javorganizer_runtime_locks", _RT)
if "manual_stop" not in _RT:
    _RT["manual_stop"] = threading.Event()
_MAINT_LOCK = _RT.setdefault("maintenance", threading.Lock())
_POST_LOCK = _RT["post"]
_U115_LOCK = _RT["u115"]
_GLOBAL_SCAN_LOCK = _RT["scan_115"]
_GLOBAL_LOCAL_SCAN_LOCK = _RT["scan_local"]
_MANUAL_STOP_EVENT: threading.Event = _RT["manual_stop"]
_U115_DIR_CACHE: Dict[str, Tuple[float, List[str]]] = {}


class JavOrganizer(_PluginBase):
    plugin_name = "番号刮削助手"
    plugin_desc = "支持 qB / 本地 / 115 全入口刮削整理、AI 翻译、封面角标、字幕同步与 Emby 联动。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/javorganizer-v2.png"
    plugin_version = "2.5.0"
    plugin_author = "wei9527633"
    author_url = "https://github.com/wei9527633/MoviePilot-Plugins"
    plugin_config_prefix = "javorganizer_"
    plugin_order = 15
    auth_level = 1
    _mteam_page_delay = 2.5

    def __init__(self):
        super().__init__()
        self._enabled = False
        self._config: Dict[str, Any] = {}
        self._data_dir = Path("/config/plugins/JavOrganizer")
        self._history_db = self._data_dir / "history.db"
        self._scraper: Optional[ScraperEngine] = None
        self._dict_pack: Optional[TranslationDictPack] = None
        self._translator: Optional[Translator] = None
        self._sub_finder: Optional[SubtitleFinder] = None
        self._watcher: Optional[Cloud115Watcher] = None
        self._mteam_store: Optional[MTeamStore] = None
        self._batch_offline: Optional[BatchOfflineManager] = None
        self._tg_bot: Optional[TgOfflineBot] = None
        self._tg_last_reported_total_ok: Optional[int] = None
        self._scan_lock = _GLOBAL_SCAN_LOCK
        self._local_scan_lock = _GLOBAL_LOCAL_SCAN_LOCK
        self._mteam_lock = threading.Lock()
        self._ltx_lock = _RT.setdefault("ltx", threading.Lock())
        self._cleanup_lock = _RT.setdefault("qb_cleanup", threading.Lock())
        self._rescue_lock = _RT.setdefault("rescue_lock", threading.Lock())
        self._lookahead = pipeline.Lookahead()
        self._mp_ahead = pipeline.Lookahead()
        self._rescue_exec_lock = _RT.setdefault("rescue_exec", threading.Lock())
        self._stranded_rescue_lock = threading.Lock()
        self._manual_rescrape_lock = threading.Lock()
        self._dict_pack_lock = threading.Lock()
        self._batch_retranslate_lock = threading.Lock()
        self._batch_retranslate_status: Dict[str, Any] = {"running": False}
        self._backfill_artwork_lock = threading.Lock()
        self._backfill_artwork_status: Dict[str, Any] = {"running": False}
        self._manual_rescrape_status: Dict[str, Any] = {"running": False}
        self._rescue_inflight: set[str] = _RT.setdefault("rescue_inflight", set())
        self._rescue_fail_ts: Dict[str, float] = {}
        self._last_115_full_scan: float = 0.0

    def init_plugin(self, config: dict = None):
        self.stop_service()
        # Ensure local/Docker-bridge addresses (e.g. OneSTRM 172.17.0.1) never route through HTTP_PROXY
        os.environ.pop("HTTP_PROXY", None)
        for np_key in ("no_proxy", "NO_PROXY"):
            cur_np = os.environ.get(np_key, "")
            if "172.17.0.1" not in cur_np:
                os.environ[np_key] = f"{cur_np},172.17.0.1".lstrip(",")

        self._data_dir.mkdir(parents=True, exist_ok=True)
        (self._data_dir / "fonts").mkdir(parents=True, exist_ok=True)
        self._init_history_db()
        self._mteam_store = MTeamStore(self._data_dir / "mteam.db")

        cfg = dict(config or {})
        self._config = cfg
        self._enabled = bool(cfg.get("enabled", False))

        use_mp_proxy = bool(cfg.get("use_mp_proxy", True))
        proxy = str(cfg.get("proxy", "") or "").strip()
        source_keys = ("r18dev", "dmm", "javbus", "javdb", "avbase", "mgstage", "jav321", "javmenu", "javgg", "fc2", "madou")
        if any(f"src_{k}" in cfg for k in source_keys):
            sources_raw = [k for k in source_keys if bool(cfg.get(f"src_{k}", True))]
            if not sources_raw:
                sources_raw = list(source_keys)
        else:
            sources_raw = cfg.get("sources") or list(source_keys)
            if isinstance(sources_raw, str):
                sources_raw = [s.strip() for s in sources_raw.split(",") if s.strip()]
            else:
                sources_raw = list(sources_raw)
            for new_src in ("jav321", "javmenu", "javgg"):
                if new_src not in sources_raw:
                    sources_raw.append(new_src)

        self._scraper = ScraperEngine(
            cache_dir=self._data_dir,
            proxy=proxy or None,
            use_mp_proxy=use_mp_proxy,
            javdb_cookie=str(cfg.get("javdb_cookie", "") or "").strip(),
            enabled_sources=list(sources_raw),
        )
        self._dict_pack = TranslationDictPack(
            cache_dir=self._data_dir / "translations",
            enabled=bool(cfg.get("dict_pack_enabled", False)),
            base_url=str(cfg.get("dict_pack_url", "") or "").strip(),
            proxy=proxy or None,
            use_mp_proxy=use_mp_proxy,
        )
        self._translator = Translator(
            worker_binding=(self._data_dir / "private/worker.url" if cfg.get("sakura_worker", True) else None),
            provider=str(cfg.get("ai_provider", "gemini") or "gemini"),
            api_key=str(cfg.get("ai_api_key", "") or ""),
            model=str(cfg.get("ai_model", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL),
            base_url=str(cfg.get("ai_base_url", "") or ""),
            proxy=proxy or None,
            use_mp_proxy=use_mp_proxy,
            plot_translate_mode=str(cfg.get("plot_translate_mode", "follow_ai") or "follow_ai"),
            dict_pack=self._dict_pack,
            custom_glossary=str(cfg.get("sakura_custom_glossary", "") or ""),
            dict_pack_skip_titles=bool(cfg.get("dict_pack_skip_titles", False)),
            ai_override_javdb_title=bool(cfg.get("ai_override_javdb_title", False)),
        )
        self._sub_finder = SubtitleFinder(
            local_sub_dir=str(cfg.get("local_sub_dir", "") or "").strip(),
            enable_thunder=bool(cfg.get("sub_thunder", True)),
            enable_subtitlecat=bool(cfg.get("sub_subtitlecat", True)),
            enable_opensubtitles=bool(cfg.get("sub_opensubtitles", False)),
            opensubtitles_api_key=str(cfg.get("opensubtitles_api_key", "") or "").strip(),
            enable_subdl=bool(cfg.get("sub_subdl", False)),
            subdl_api_key=str(cfg.get("subdl_api_key", "") or "").strip(),
            translate_foreign_sub=bool(cfg.get("sub_translate_foreign", False)),
            skip_online_if_subbed=bool(cfg.get("sub_skip_if_hardsub", True)),
            enable_ffsubsync=bool(cfg.get("sub_ffsubsync", False)),
            translator=self._translator,
            proxy=proxy or None,
            use_mp_proxy=use_mp_proxy,
        )
        self._watcher = Cloud115Watcher(self._data_dir / "cloud115.db")
        self._watcher.same_account = bool(self._config.get("cloud115_same_account", False))
        self._batch_offline = self._build_batch_offline_manager()
        try:
            mr_file = self._data_dir / "manual_rescrape_status.json"
            if mr_file.exists() and not self._manual_rescrape_status.get("running"):
                mr_disk = json.loads(mr_file.read_text(encoding="utf-8"))
                if mr_disk.get("running"):
                    mr_disk["running"] = False
                    mr_file.write_text(json.dumps(mr_disk, ensure_ascii=False), encoding="utf-8")
                    self._manual_rescrape_status = mr_disk
        except Exception:
            pass
        tg_token = str(cfg.get("tg_bot_token", "") or "").strip()
        tg_proxies = _resolve_proxy(proxy or None, use_mp_proxy)
        tg_watch_dir_fn = self._offline_target_dir
        if bool(cfg.get("manual_rescrape_stop_now", False)):
            cfg["manual_rescrape_stop_now"] = False
            self._config = cfg
            self.update_config(cfg)
            self._tg_stop_manual_scrape()
        if bool(cfg.get("manual_rescrape_resume_now", False)):
            cfg["manual_rescrape_resume_now"] = False
            self._config = cfg
            self.update_config(cfg)
            threading.Thread(target=self.run_resume_manual_rescrape, daemon=True).start()

        if self._enabled and bool(cfg.get("tg_bot_enabled", False)) and tg_token:
            self._tg_bot = TgOfflineBot(
                token=tg_token,
                command=str(cfg.get("tg_bot_command", "/lx") or "/lx"),
                allowed_chat_ids=str(cfg.get("tg_bot_chat_ids", "") or ""),
                proxies=tg_proxies,
                get_batch_manager=lambda: self._batch_offline,
                get_batch_options=lambda: {
                    "ed2k_only": bool((self._config or {}).get("batch_offline_ed2k_only", True)),
                    "dedup": bool((self._config or {}).get("batch_offline_dedup", True)),
                    "notify": bool((self._config or {}).get("batch_offline_notify", True)),
                    "batch_size": int((self._config or {}).get("batch_offline_batch_size", 85) or 85),
                    "cooldown_sec": int((self._config or {}).get("batch_offline_cooldown", 60) or 60),
                    "zip_pwd": str((self._config or {}).get("batch_offline_zip_pwd", "") or ""),
                    "keywords": str((self._config or {}).get("batch_offline_keywords", "") or ""),
                    "download_only": bool((self._config or {}).get("batch_offline_download_only", False)),
                    "suffix": str((self._config or {}).get("batch_offline_suffix", "") or "").strip(),
                    "clean_junk": bool((self._config or {}).get("batch_offline_clean_junk", True)),
                },
                get_watch_dir=tg_watch_dir_fn,
                get_logs=self._tg_get_logs,
                get_scrape_progress=self._tg_get_scrape_progress,
                get_manual_progress=self._tg_get_manual_progress,
                trigger_manual_scrape=self._tg_trigger_manual_scrape,
                stop_manual_scrape=self._tg_stop_manual_scrape,
                resume_manual_scrape=self._tg_resume_manual_scrape,
                get_version_info=self._tg_get_version_info,
                trigger_update=self._tg_trigger_update,
            )
            self._tg_bot.start()

        if bool(cfg.get("tg_bot_test_run_once", False)):
            cfg["tg_bot_test_run_once"] = False
            self._config = cfg
            self.update_config(cfg)
            test_bot = self._tg_bot or TgOfflineBot(
                token=tg_token,
                command=str(cfg.get("tg_bot_command", "/lx") or "/lx"),
                allowed_chat_ids=str(cfg.get("tg_bot_chat_ids", "") or ""),
                proxies=tg_proxies,
                get_watch_dir=tg_watch_dir_fn,
                get_logs=self._tg_get_logs,
                get_scrape_progress=self._tg_get_scrape_progress,
                get_manual_progress=self._tg_get_manual_progress,
                trigger_manual_scrape=self._tg_trigger_manual_scrape,
                stop_manual_scrape=self._tg_stop_manual_scrape,
                resume_manual_scrape=self._tg_resume_manual_scrape,
                get_version_info=self._tg_get_version_info,
                trigger_update=self._tg_trigger_update,
            )
            threading.Thread(target=test_bot.send_test_message, daemon=True).start()

        if self._enabled:
            logger.info(
                f"JavOrganizer 已启用 | 目标存储={self._target_storage()} | 默认目标目录={self._default_target_root()} | "
                f"AI={self._translator.provider}:{self._translator.model}"
            )
            if cfg.get("maintenance_run"):
                if cfg.get("maintenance_action") == "preview":
                    cfg["manual_rescrape_run_once"] = False
                cfg["maintenance_run"] = False
                self.update_config(cfg)
                self.api_maintenance(action=cfg.get("maintenance_action") or "audit",
                    ids=str(cfg.get("maintenance_ids") or ""), number=str(cfg.get("maintenance_number") or ""),
                    paths=str(cfg.get("manual_rescrape_dir") or ""), before=cfg.get("maintenance_before") or 0)
            if bool(cfg.get("dict_pack_sync_now", False)):
                cfg["dict_pack_sync_now"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(target=self.run_sync_dict_pack, kwargs={"force": True}, daemon=True).start()
            elif self._dict_pack and self._dict_pack.enabled and not self._dict_pack.is_ready():
                threading.Thread(target=self.run_sync_dict_pack, kwargs={"force": False}, daemon=True).start()

            if bool(cfg.get("local_watch_run_once", False)):
                cfg["local_watch_run_once"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(target=self.run_local_watch, daemon=True).start()
            if bool(cfg.get("mteam_run_once", False)):
                cfg["mteam_run_once"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(target=self.run_mteam_batch, daemon=True).start()
            if bool(cfg.get("manual_rescrape_run_once", False)):
                manual_dirs = str(cfg.get("manual_rescrape_dir", "") or "").strip()
                manual_num = str(cfg.get("manual_rescrape_number", "") or "").strip()
                manual_tag = str(cfg.get("manual_rescrape_forced_tag", "") or "").strip()
                manual_on_exists = str(cfg.get("manual_rescrape_on_exists", "rename_diff_size") or "rename_diff_size").strip().lower()
                refresh_art = bool(cfg.get("manual_rescrape_refresh_artwork", True))
                sync_emby = bool(cfg.get("manual_rescrape_sync_emby", True))
                in_place = bool(cfg.get("manual_rescrape_in_place", False))
                in_place_mkdir = bool(cfg.get("manual_rescrape_in_place_mkdir", False))
                fill_missing = bool(cfg.get("manual_rescrape_fill_missing", False))
                sub_only = bool(cfg.get("manual_rescrape_sub_only", False))
                force_redownload_sub = bool(cfg.get("manual_rescrape_force_redownload_sub", False))
                cfg["manual_rescrape_run_once"] = False
                self._config = cfg
                self.update_config(cfg)
                if manual_dirs:
                    threading.Thread(
                        target=self.run_manual_rescrape_dirs,
                        args=(manual_dirs,),
                        kwargs={
                            "override_number": manual_num,
                            "refresh_artwork": refresh_art,
                            "sync_emby": sync_emby,
                            "force_scrape": True,
                            "forced_tag": manual_tag,
                            "on_exists": manual_on_exists,
                            "in_place": in_place,
                            "in_place_mkdir": in_place_mkdir,
                            "sub_only": sub_only,
                            "fill_missing": fill_missing,
                            "force_redownload_sub": force_redownload_sub,
                        },
                        daemon=True,
                    ).start()
            if bool(cfg.get("manual_retry_pending_uploads", False)):
                cfg["manual_retry_pending_uploads"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(target=self.run_retry_pending_115_uploads, daemon=True).start()
            if bool(cfg.get("dedup_run_once", False)):
                dedup_dirs = str(cfg.get("dedup_scan_dir", "") or "").strip() or self._default_target_root()
                dedup_empty = bool(cfg.get("dedup_clean_empty_dirs", True))
                dedup_dry = bool(cfg.get("dedup_dry_run", False))
                cfg["dedup_run_once"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(
                    target=self.run_local_dedup_and_clean_empty,
                    args=(dedup_dirs,),
                    kwargs={"clean_empty": dedup_empty, "dry_run": dedup_dry},
                    daemon=True,
                ).start()
            if bool(cfg.get("batch_retranslate_run_once", False)):
                bt_since = str(cfg.get("batch_retranslate_since", "2026-12-01 19:30:00") or "2026-12-01 19:30:00").strip()
                bt_rescrape = bool(cfg.get("batch_retranslate_rescrape_missing", True))
                bt_upload = bool(cfg.get("batch_retranslate_upload_115", True))
                bt_emby = bool(cfg.get("batch_retranslate_sync_emby", True))
                bt_reset = bool(cfg.get("batch_retranslate_reset_checkpoint", False))
                cfg["batch_retranslate_run_once"] = False
                cfg["batch_retranslate_reset_checkpoint"] = False
                self._config = cfg
                self.update_config(cfg)
                threading.Thread(
                    target=self.run_batch_retranslate,
                    kwargs={
                        "since": bt_since,
                        "rescrape_missing_plot": bt_rescrape,
                        "upload_115": bt_upload,
                        "sync_emby": bt_emby,
                        "reset_checkpoint": bt_reset,
                    },
                    daemon=True,
                ).start()

            bo_action = str(cfg.get("batch_offline_action", "none") or "none").strip().lower()
            bo_links = str(cfg.get("batch_offline_links", "") or "").strip()
            bo_file_raw = cfg.get("batch_offline_file", "")
            if isinstance(bo_file_raw, dict):
                bo_file_raw = bo_file_raw.get("value") or bo_file_raw.get("title") or ""
            bo_file = str(bo_file_raw or "").strip()
            bo_up_name = str(cfg.get("batch_offline_upload_name", "") or "").strip()
            bo_up_b64 = str(cfg.get("batch_offline_upload_b64", "") or "").strip()
            bo_pwd = str(cfg.get("batch_offline_zip_pwd", "") or "")
            bo_ed2k_only = bool(cfg.get("batch_offline_ed2k_only", True))
            bo_dedup = bool(cfg.get("batch_offline_dedup", True))
            bo_notify = bool(cfg.get("batch_offline_notify", True))
            bo_download_only = bool(cfg.get("batch_offline_download_only", False))
            bo_clean_junk = bool(cfg.get("batch_offline_clean_junk", True))
            bo_suffix_raw = cfg.get("batch_offline_suffix", "")
            if isinstance(bo_suffix_raw, dict):
                bo_suffix_raw = bo_suffix_raw.get("value") or bo_suffix_raw.get("title") or ""
            bo_suffix = str(bo_suffix_raw or "").strip()
            bo_batch_size = max(1, min(100, int(cfg.get("batch_offline_batch_size", 85) or 85)))
            bo_cooldown = max(10, int(cfg.get("batch_offline_cooldown", 60) or 60))

            if bo_up_b64:
                try:
                    saved_up = self._save_uploaded_batch_offline_file(bo_up_name, bo_up_b64)
                    if saved_up is not None:
                        bo_file = str(saved_up)
                        cfg["batch_offline_file"] = bo_file
                        logger.info(f"[JavOrganizer] 已接收上传的批量离线文件: {bo_file}")
                except Exception as ue:
                    logger.warning(f"[JavOrganizer] 保存上传的批量离线文件失败: {ue}")
                    self._send_plugin_notify("⚠️ JavOrganizer 批量离线文件上传失败", str(ue))
                finally:
                    cfg["batch_offline_upload_b64"] = ""
                    cfg["batch_offline_upload_name"] = ""
                    cfg["_bo_upload_tip"] = ""
                    self._config = cfg
                    self.update_config(cfg)

            if bo_action and bo_action != "none":
                cfg["batch_offline_action"] = "none"
                if bo_action in ("start", "import"):
                    cfg["batch_offline_links"] = ""
                self._config = cfg
                self.update_config(cfg)
                if bo_action == "reset":
                    self._batch_offline.reset()
                elif bo_action == "pause":
                    self._batch_offline.pause("用户在插件设置暂停")
                elif bo_action in ("start", "import"):
                    def _start_bo():
                        try:
                            if bo_links or bo_file:
                                self._batch_offline.import_and_save_queue(
                                    links_text=bo_links,
                                    file_path=bo_file,
                                    zip_password=bo_pwd,
                                    ed2k_only=bo_ed2k_only,
                                    dedup=bo_dedup,
                                    keywords=str(cfg.get("batch_offline_keywords", "") or ""),
                                )
                            if bo_action == "start":
                                self._batch_offline.start(
                                    batch_size=bo_batch_size,
                                    cooldown=bo_cooldown,
                                    notify=bo_notify,
                                    download_only=bo_download_only,
                                    suffix=bo_suffix,
                                    clean_junk=bo_clean_junk,
                                )
                        except Exception as boe:
                            logger.warning(f"[JavOrganizer] 启动 115 批量离线失败: {boe}")
                            self._send_plugin_notify("⚠️ JavOrganizer 批量离线导入失败", str(boe))
                    threading.Thread(target=_start_bo, daemon=True).start()
            else:
                cur_bo = self._batch_offline.get_status()
                if cur_bo.get("status") == "paused_reload" and cur_bo.get("next_index", 0) < cur_bo.get("total_items", 0):
                    self._batch_offline.start(
                        batch_size=bo_batch_size,
                        cooldown=bo_cooldown,
                        notify=bo_notify,
                        download_only=bo_download_only,
                        suffix=bo_suffix,
                        clean_junk=bo_clean_junk,
                    )

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    @staticmethod
    def get_render_mode():
        if (Path(__file__).parent / "ui" / "remoteEntry.js").is_file():
            return "vue", "ui"
        return "vuetify", None

    def api_overview(self):
        return console.overview(self, _MAINT_LOCK.locked())

    def api_feed(self, section: str = "issues", query: str = "", state: str = "",
                 page: int = 1, limit: int = 12):
        return console.feed(self, section, query, state, page, limit)

    def api_poster(self, history_id: int):
        return console.thumbnail(self, history_id)

    def api_cancel_offline(self, queue_id: str):
        return self._batch_offline.cancel(queue_id)

    def api_check(self, service: str):
        return {"result": console.diagnose(self, service)}

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            *[{"path": "/" + key, "endpoint": endpoint, "methods": [method], "auth": "bear",
               "summary": title, "description": title} for key, endpoint, method, title in (
                ("overview", self.api_overview, "GET", "运行概览与任务进度"),
                ("feed", self.api_feed, "GET", "分页查找待处理项与入库记录"),
                ("poster", self.api_poster, "GET", "读取历史记录的本地海报缩略图"),
                ("cancel_offline", self.api_cancel_offline, "POST", "取消并归档指定的 115 批量离线队列"),
                ("check", self.api_check, "POST", "按已保存配置检测服务"),
            )],
            {
                "path": "/maintenance",
                "endpoint": self.api_maintenance,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "健康状态、整理预览、115 复核、媒体库检查及补缺",
                "description": "默认仅读取状态。写入操作需明确指定任务编号或历史 ID。",
            },
            {
                "path": "/test_scrape",
                "endpoint": self.api_test_scrape,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "测试番号刮削与翻译",
                "description": "输入番号测试多源刮削、翻译与分流路径",
            },
            {
                "path": "/scan_115",
                "endpoint": self.api_scan_115,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "立即扫描 115 转存目录",
                "description": "扫描自定义 115 转存目录中的新增成人影片",
            },
            {
                "path": "/scan_local",
                "endpoint": self.api_scan_local,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "立即扫描本地下载目录并整理",
                "description": "扫描本地下载目录中尚未入库的成人影片并按配置的目标存储（本地或 115）自动刮削整理",
            },
            {
                "path": "/list_115_dirs",
                "endpoint": self.api_list_115_dirs,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "列出 115 子目录",
                "description": "读取所选 115 存储指定路径下的子目录",
            },
            {
                "path": "/history",
                "endpoint": self.api_history,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取整理历史",
                "description": "返回最近的成人电影刮削整理历史",
            },
            {
                "path": "/move_115",
                "endpoint": self.api_move_115,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "云端迁移 115 目录文件",
                "description": "将 115 指定目录下的文件迁移到目标目录并清理空目录",
            },
            {
                "path": "/retranslate",
                "endpoint": self.api_retranslate,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "用当前 AI 重新翻译并更新 NFO",
                "description": "强制用当前配置的翻译引擎重译指定番号并更新 115 与本地 NFO",
            },
            {
                "path": "/watermark_preview",
                "endpoint": self.api_watermark_preview,
                "methods": ["GET"],
                "allow_anonymous": True,
                "summary": "获取角标水印风格预览图",
                "description": "实时渲染指定角标风格、位置和字体的 JPEG 预览图",
            },
            {
                "path": "/mteam_preview",
                "endpoint": self.api_mteam_preview,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "预览馒头待下载 LTX 列表",
                "description": "按当前筛选条件试搜馒头站点（不推种）",
            },
            {
                "path": "/mteam_run",
                "endpoint": self.api_mteam_run,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "立即拉取一批馒头 LTX 到 qB",
                "description": "检索馒头免费 LTX 种子并推送到 qB /pt/小姐姐/ 目录",
            },
            {
                "path": "/qb_cleanup",
                "endpoint": self.api_qb_cleanup,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "查看或执行 qB 自动删种队列",
                "description": "查看待清理列表，传 run=true 时立即清理到期已完成任务",
            },
            {
                "path": "/sync_emby_actors",
                "endpoint": self.api_sync_emby_actors,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "同步演员头像到 Emby",
                "description": "使用代理下载高清女优头像并直接推送到 Emby 人物库",
            },
            {
                "path": "/trigger_onestrm",
                "endpoint": self.api_trigger_onestrm,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "补发 OneSTRM 通知生成 STRM",
                "description": "扫描本地镜像目录中缺少 .strm 的影片文件夹并向 OneSTRM 补发入库通知",
            },
            {
                "path": "/rescue_local",
                "endpoint": self.api_rescue_local,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "补救整理本地下载目录中未入库的影片",
                "description": "自动接管被 TMDB 误判或整理失败而滞留在本地 /pt/小姐姐/ 的影片",
            },
            {
                "path": "/notify_strm",
                "endpoint": self.api_notify_strm,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "按指定 115 路径补发 STRM 通知",
                "description": "解析指定 115 视频文件或目录的 fileid 并向 OneSTRM 补发完整 TransferComplete Webhook",
            },
            {
                "path": "/manual_rescrape",
                "endpoint": self.api_manual_rescrape,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "手动指定目录整理入库（支持本地与 115）",
                "description": "扫描指定的本地或 115 目录，支持强制指定番号、特征标签与同名处理策略(on_exists=skip|refresh|overwrite)，按分流与命名规则整理入库并刷新 Emby",
            },
            {
                "path": "/batch_retranslate",
                "endpoint": self.api_batch_retranslate,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "批量用当前 AI 重译历史入库影片并同步 NFO 与 Emby",
                "description": "使用当前配置的 AI（如 Gemini）批量重译指定时间后的入库影片（带 115 锁、断点续跑，并可选重刮缺失简介），更新 NFO 与 Emby",
            },
            {
                "path": "/backfill_artwork",
                "endpoint": self.api_backfill_artwork,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "批量补齐缺失封面、多版本 STRM 配套文件与 DMM 缩略图剧照",
                "description": "扫描本地镜像与缓存数据库，修复同目录多版本 STRM 缺失的 NFO/封面、补齐缺封面条目并升级下载 DMM 缩略图高清剧照（不重复翻译）",
            },
            {
                "path": "/clean_junk",
                "endpoint": self.api_clean_junk,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "扫描或清理指定目录中的广告垃圾文件",
                "description": "支持 115 与本地目录深度扫描，默认 dry_run=true 仅预览，传 dry_run=false 时才执行删除",
            },
            {
                "path": "/batch_offline",
                "endpoint": self.api_batch_offline,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "115 批量离线任务管理（查询状态/导入/启动/暂停/重置）",
                "description": "支持 action=status|start|pause|reset|import；支持 ed2k/磁力去重与分批防风控调度",
            },
            {
                "path": "/dict_pack",
                "endpoint": self.api_dict_pack,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "离线翻译词典包状态、拉取更新与查询测试",
                "description": "支持 action=status|sync|lookup；从 JavHub translations 分支增量拉取女优/分类/片商/厂牌/标题翻译包并本地 SHA-256 校验缓存",
            },
            {
                "path": "/dismiss_progress",
                "endpoint": self.api_dismiss_progress,
                "methods": ["GET", "POST"],
                "auth": "bear",
                "summary": "隐藏已完成/异常进度卡片",
                "description": "记录已确认忽略的批量离线或手动整理进度卡片时间戳，下次新任务启动时自动恢复展示",
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        services: List[Dict[str, Any]] = []
        if not self._enabled:
            return services
        if bool(self._config.get("local_watch_enabled", False)):
            local_mins = max(1, int(self._config.get("local_watch_interval", 5) or 5))
            services.append(
                {
                    "id": "JavOrganizerLocalWatch",
                    "name": "本地下载目录成人影片监控整理",
                    "trigger": IntervalTrigger(minutes=local_mins),
                    "func": self.run_local_watch,
                    "kwargs": {},
                }
            )
        if bool(self._config.get("cloud115_enabled", False)):
            interval_mins = max(1, int(self._config.get("cloud115_interval", 3) or 3))
            services.append(
                {
                    "id": "JavOrganizer115Watch",
                    "name": "115转存成人影片监控整理",
                    "trigger": IntervalTrigger(minutes=interval_mins),
                    "func": self.run_cloud115_watch,
                    "kwargs": {},
                }
            )
        if (self._config.get("mteam_enabled") or getattr(getattr(self, "_translator", None), "mac_url", "")
                or self._config.get("qb_limit_115_upload")
                or str(self._config.get("target_storage") or "") in ("u115", "115网盘Plus") or
                (getattr(self, "_mteam_store", None) and self._mteam_store.get_state(upload_limit.KEY, "{}") != "{}")):
            services.append({"id": "JavOrganizerSpace", "name": "下载空间检查与翻译保活",
                             "trigger": IntervalTrigger(seconds=30), "func": self.check_queue, "kwargs": {}})
        if self._config.get("dest_on_exists") == "verified_replace":
            services.append({"id": "JavOrganizerLtx", "name": "同番号替换核验",
                             "trigger": IntervalTrigger(seconds=30), "func": self.run_ltx, "kwargs": {}})
        if bool(self._config.get("mteam_enabled", False)):
            mt_mins = max(1, int(self._config.get("mteam_interval", 5) or 5))
            services.append(
                {
                    "id": "JavOrganizerMTeamBatch",
                    "name": "馒头滚动批量下载",
                    "trigger": IntervalTrigger(minutes=mt_mins),
                    "func": self.run_mteam_batch,
                    "kwargs": {},
                }
            )
        if bool(self._config.get("qb_auto_delete_enabled", True)):
            services.append(
                {
                    "id": "JavOrganizerQbCleanup",
                    "name": "qB 已整理成人种自动清理",
                    "trigger": IntervalTrigger(minutes=2),
                    "func": self.run_qb_cleanup,
                    "kwargs": {},
                }
            )
        raw_prog = self._config.get("tg_bot_progress_interval", 30)
        progress_mins = 30 if raw_prog is None or raw_prog == "" else int(raw_prog)
        if (
            bool(self._config.get("tg_bot_enabled", False))
            and bool(self._config.get("tg_bot_progress_enabled", True))
            and progress_mins > 0
        ):
            services.append(
                {
                    "id": "JavOrganizerTgProgress",
                    "name": "TG 离线与刮削进度定时播报",
                    "trigger": IntervalTrigger(minutes=max(1, progress_mins)),
                    "func": self.run_tg_progress_report,
                    "kwargs": {},
                }
            )
        if (
            bool(self._config.get("stranded_rescue_enabled", False))
            and not bool(self._config.get("local_watch_enabled", False))
            and self._watch_local_dirs()
        ):
            services.append(
                {
                    "id": "JavOrganizerStrandedRescue",
                    "name": "qB 滞留未入库影片定时补救",
                    "trigger": IntervalTrigger(minutes=15),
                    "func": self.run_stranded_rescue,
                    "kwargs": {},
                }
            )
        if bool(self._config.get("dict_pack_enabled", False)) and bool(self._config.get("dict_pack_auto_update", True)):
            services.append(
                {
                    "id": "JavOrganizerDictPackUpdate",
                    "name": "离线翻译词典包定时更新",
                    "trigger": IntervalTrigger(hours=24),
                    "func": self.run_sync_dict_pack,
                    "kwargs": {"force": False},
                }
            )
        if self._config.get("quota_alert") or self._config.get("quota_resume"):
            services.append({"id": "JavOrganizerQuota", "name": "115 离线额度检查",
                "trigger": IntervalTrigger(hours=3), "func": self._batch_offline.check_quota, "kwargs": {}})
        if self._config.get("daily_summary"):
            services.append({"id": "JavOrganizerDaily", "name": "昨日整理汇总",
                "trigger": IntervalTrigger(minutes=30), "func": self.run_daily_summary, "kwargs": {}})
        return services

    def run_daily_summary(self):
        if self._enabled and self._config.get("daily_summary"):
            maintenance.daily(self)

    def api_maintenance(self, action: str = "status", ids: str = "", number: str = "", paths: str = "",
                        limit: int = 20, before: int = 0, stamps: str = ""):
        if action == "status":
            return maintenance.dashboard(self)
        if not self._enabled or action not in ("manual_retry", "dismiss", "delete_source", "preview", "audit", "repair", "translate", "retry", "review", "rescrape", "subtitle", "poster"):
            return {"success": False, "message": "插件未启用或操作无效"}
        store = self._mteam_store
        def save(data):
            store.set_state("maintenance", json.dumps(dict(data, action=action), ensure_ascii=False))

        if not _MAINT_LOCK.acquire(blocking=False):
            return {"success": False, "message": "已有维护任务运行"}
        try:
            before = max(0, int(before))
            selected = list(dict.fromkeys(int(x) for x in re.split(r"[,，\s]+", ids.strip()) if x))
            if len(selected) > 50 or (not selected and action not in ("preview", "audit")):
                raise ValueError("请选择 1 至 50 个编号")
            if action in ("rescrape", "poster") and len(selected) != 1:
                raise ValueError("每次只能重刮或更换一部影片")
            if action == "preview" and not paths.strip():
                raise ValueError("请先填写手动整理路径")
            number = number.strip().upper()
            if action == "retry" and number:
                parsed = parse_file(number + ".mp4")
                if not parsed or parsed.number != number or len(selected) != 1:
                    raise ValueError("修正番号只适用于一条任务，请使用标准番号")
            if action in ("manual_retry", "dismiss", "delete_source"):
                try:
                    if action == "manual_retry":
                        message = issue_ops.retry_one(self, selected, stamps, _U115_LOCK)
                        return {"success": True, "message": message}
                    count = issue_ops.remove(self, selected, stamps, action == "delete_source", _U115_LOCK)
                    return {"success": True, "removed": count}
                except recovery.Pending as exc:
                    return {"success": False, "message": str(exc)}
                except ValueError as exc:
                    return {"success": False, "message": str(exc) if isinstance(exc, issue_ops.Refused) else "无法核对文件"}
                except Exception as exc:
                    logger.warning(f"[JavOrganizer] 待处理操作未确认 ({type(exc).__name__})")
                    return {"success": False, "message": "未确认操作结果，请刷新查看"}
                finally:
                    _MAINT_LOCK.release()
            save({"message": "维护任务执行中，请稍后刷新"})
        except (TypeError, ValueError):
            _MAINT_LOCK.release()
            message = "请核对路径、编号和修正番号，补缺及重试需要 1 至 50 个编号，修正番号限一条"
            save({"error": message})
            return {"success": False, "message": message}
        except Exception:
            _MAINT_LOCK.release()
            raise

        def work():
            try:
                if action == "retry":
                    count = self._watcher.retry(selected, number)
                    save({"message": f"已安排 {count} 条，下一轮 115 监控时重试。转存和字幕复核需人工确认。"})
                elif action == "review":
                    count = self._watcher.acknowledge(selected)
                    save({"message": f"已确认 {count} 条复核记录，未移动或删除文件。"})
                elif action == "preview":
                    save(maintenance.preview(self, _U115_LOCK, paths))
                else:
                    result = maintenance.audit(self, _U115_LOCK, action, selected,
                                               len(selected) or max(1, min(50, limit)), before if not selected else 0)
                    console.remember(self, result)
                    if selected and len(result["items"]) < len(selected):
                        result["message"] = "部分历史记录已失效或有更新版本，请使用最新入库记录"
                    save(result)
            except Exception as exc:
                save({"error": f"维护任务未完成 ({type(exc).__name__})"})
            finally:
                _MAINT_LOCK.release()
        threading.Thread(target=work, name="JavOrganizerMaintenance", daemon=True).start()
        return {"success": True, "async": True}

    # ------------------------------------------------------------------
    # History SQLite
    # ------------------------------------------------------------------
    def _init_history_db(self) -> None:
        init_db_wal(self._history_db)
        with connect_db(self._history_db) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS organize_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_type TEXT NOT NULL,
                    number TEXT NOT NULL,
                    title TEXT,
                    src_path TEXT NOT NULL,
                    dest_path TEXT NOT NULL,
                    badges TEXT,
                    subtitle_source TEXT,
                    status TEXT NOT NULL,
                    message TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            if "storage" not in {r[1] for r in conn.execute("PRAGMA table_info(organize_history)")}:
                conn.execute("ALTER TABLE organize_history ADD COLUMN storage TEXT DEFAULT ''")
            conn.execute("""CREATE TABLE IF NOT EXISTS library_checks (
                history_id INTEGER PRIMARY KEY, payload TEXT NOT NULL, missing INTEGER NOT NULL, checked_at INTEGER NOT NULL)""")
            conn.execute("CREATE INDEX IF NOT EXISTS history_dest ON organize_history(dest_path,status)")
            conn.commit()

    def _add_history(
        self,
        entry_type: str,
        number: str,
        title: str,
        src_path: str,
        dest_path: str,
        badges: List[str],
        subtitle_source: str,
        status: str,
        message: str = "",
        storage: str = "",
    ) -> None:
        try:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with connect_db(self._history_db) as conn:
                conn.execute(
                    """
                    INSERT INTO organize_history
                    (entry_type, number, title, src_path, dest_path, badges, subtitle_source, status, message, created_at, storage)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_type,
                        number,
                        title,
                        src_path,
                        dest_path,
                        ",".join(badges),
                        subtitle_source,
                        status,
                        message,
                        now_str,
                        storage,
                    ),
                )
                conn.commit()
        except Exception as e:
            logger.debug(f"写入 JavOrganizer 历史失败: {e}")

    def _get_history(self, limit: int = 30, entry_type: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            with connect_db(self._history_db) as conn:
                conn.row_factory = sqlite3.Row
                if entry_type:
                    rows = conn.execute(
                        "SELECT * FROM organize_history WHERE entry_type = ? ORDER BY id DESC LIMIT ?",
                        (entry_type, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM organize_history ORDER BY id DESC LIMIT ?", (limit,)
                    ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def _get_history_summary(self) -> Dict[str, Any]:
        summary = {"total_ok": 0, "today_ok": 0, "manual_ok": 0, "fail_count": 0}
        db_path = getattr(self, "_history_db", None)
        if not db_path:
            return summary
        today_prefix = datetime.now().strftime("%Y-%m-%d")
        try:
            with connect_db(db_path) as conn:
                row = conn.execute(
                    """
                    SELECT
                        COALESCE(SUM(CASE WHEN status='成功' THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN status='成功' AND created_at LIKE ? THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN entry_type IN ('手动整理', '手动重刮', '手动补救') AND status='成功' THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN status!='成功' THEN 1 ELSE 0 END), 0)
                    FROM organize_history
                    """,
                    (f"{today_prefix}%",),
                ).fetchone()
                if row:
                    summary = {
                        "total_ok": int(row[0] or 0),
                        "today_ok": int(row[1] or 0),
                        "manual_ok": int(row[2] or 0),
                        "fail_count": int(row[3] or 0),
                    }
        except Exception:
            pass
        return summary

    # ------------------------------------------------------------------
    # Config helpers
    # ------------------------------------------------------------------
    def _watch_local_dirs(self) -> List[str]:
        raw = str(self._config.get("watch_local_dirs", "/pt/小姐姐/") or "/pt/小姐姐/")
        return ["/" + x.strip().strip("/") for x in raw.replace("\n", ",").split(",") if x.strip()]

    def _default_target_root(self) -> str:
        raw = str(self._config.get("target_115_root", DEFAULT_TARGET_ROOT) or DEFAULT_TARGET_ROOT)
        return "/" + raw.strip().strip("/")

    def _target_storage(self) -> str:
        raw = str((getattr(self, "_config", None) or {}).get("target_storage", "local") or "local").strip()
        return "local" if raw.lower() == "local" else raw

    @staticmethod
    def _iter_mp_storages() -> List[Tuple[str, str]]:
        """Return list of (storage_type, storage_name) from StorageHelper / SystemConfigOper."""
        found: List[Tuple[str, str]] = []
        try:
            from app.helper.storage import StorageHelper
            raw = StorageHelper().get_storages()
            items = list(raw.values()) if isinstance(raw, dict) else (list(raw) if isinstance(raw, (list, tuple)) else [])
            for s in items:
                if isinstance(s, dict):
                    stype = str(s.get("type") or s.get("name") or "").strip()
                    sname = str(s.get("name") or stype).strip()
                else:
                    stype = str(getattr(s, "type", "") or getattr(s, "name", "") or "").strip()
                    sname = str(getattr(s, "name", "") or stype).strip()
                if stype:
                    found.append((stype, sname))
        except Exception as e:
            logger.debug(f"[JavOrganizer] 读取 StorageHelper.get_storages 失败: {e}")

        if not found:
            try:
                from app.db.systemconfig_oper import SystemConfigOper
                from app.schemas.types import SystemConfigKey
                raw_cfg = SystemConfigOper().get(SystemConfigKey.Storages)
                items = list(raw_cfg.values()) if isinstance(raw_cfg, dict) else (list(raw_cfg) if isinstance(raw_cfg, list) else [])
                for s in items:
                    if isinstance(s, dict):
                        stype = str(s.get("type") or s.get("name") or "").strip()
                        sname = str(s.get("name") or stype).strip()
                        if stype:
                            found.append((stype, sname))
            except Exception as e:
                logger.debug(f"[JavOrganizer] 读取 SystemConfigKey.Storages 失败: {e}")
        return found

    def _ensure_cloud_folder(self, sc: Any, folder_path: str, storage_name: Optional[str] = None) -> Optional[Any]:
        sname = storage_name or self._cloud_storage_name()
        if sname == "u115":
            return Cloud115Watcher.ensure_u115_folder(sc, folder_path)
        return Cloud115Watcher.ensure_u115_folder(sc, folder_path, sname)

    def _get_cloud_oper(self, sc: Any, storage_name: Optional[str] = None) -> Optional[Any]:
        sname = storage_name or self._cloud_storage_name()
        if sname == "u115":
            return Cloud115Watcher.get_u115_oper(sc)
        return Cloud115Watcher.get_u115_oper(sc, sname)

    def _cloud_storage_name(self) -> str:
        ts = self._target_storage()
        if ts and ts != "local":
            return ts
        storages = self._iter_mp_storages()
        for stype, _ in storages:
            if stype == "u115":
                return "u115"
        for stype, sname in storages:
            if stype and ("115" in stype or "115" in sname):
                return stype
        return "u115"

    def _resolve_115_cookie(self) -> str:
        """Return configured 115 Cookie, falling back to MoviePilot u115 / 115网盘Plus / 115网盘储存 config."""
        direct = str((getattr(self, "_config", None) or {}).get("cloud115_cookie") or "").strip()
        if direct:
            return direct

        def _extract_ck(obj: Any) -> str:
            if not isinstance(obj, dict):
                return ""
            for k in ("cookies", "cookie", "ck", "115_cookie", "u115_cookie", "cookie_str", "user_cookie"):
                v = str(obj.get(k) or "").strip()
                low = v.lower()
                if v and ("uid=" in low or "cid=" in low or "seid=" in low):
                    return v
            for v in obj.values():
                if isinstance(v, dict):
                    nested = _extract_ck(v)
                    if nested:
                        return nested
                elif isinstance(v, str):
                    s = v.strip()
                    low = s.lower()
                    if "uid=" in low and "cid=" in low and "seid=" in low:
                        return s
            return ""

        # 1. Try StorageHelper().get_storages()
        try:
            from app.helper.storage import StorageHelper
            storages = StorageHelper().get_storages() or []
            for s in storages:
                stype = str(getattr(s, "type", "") or "").strip()
                sname = str(getattr(s, "name", "") or "").strip()
                if "115" not in stype and "115" not in sname:
                    continue
                cfg = getattr(s, "config", None) or {}
                ck = _extract_ck(cfg)
                if ck:
                    return ck
        except Exception:
            pass

        # 2. Try SystemConfigKey.Storages
        try:
            from app.db.systemconfig_oper import SystemConfigOper
            from app.schemas.types import SystemConfigKey
            raw_cfg = SystemConfigOper().get(SystemConfigKey.Storages)
            items = list(raw_cfg.values()) if isinstance(raw_cfg, dict) else (list(raw_cfg) if isinstance(raw_cfg, list) else [])
            for s in items:
                if not isinstance(s, dict):
                    continue
                stype = str(s.get("type") or s.get("name") or "").strip()
                sname = str(s.get("name") or "").strip()
                if "115" not in stype and "115" not in sname:
                    continue
                ck = _extract_ck(s.get("config") or s)
                if ck:
                    return ck
        except Exception:
            pass

        # 3. Try running plugins (e.g. 115网盘储存 / 115网盘Plus / 115网盘STRM助手)
        try:
            from app.core.plugin import PluginManager
            pm = PluginManager()
            running = getattr(pm, "running_plugins", None) or {}
            for pid, pinst in running.items():
                pname = str(getattr(pinst, "plugin_name", "") or "")
                if "115" not in str(pid) and "115" not in pname:
                    continue
                if hasattr(pinst, "get_config"):
                    ck = _extract_ck(pinst.get_config())
                    if ck:
                        return ck
        except Exception:
            pass

        # 4. Try SystemConfigOper().all() for any plugin.* config containing a 115 cookie
        try:
            from app.db.systemconfig_oper import SystemConfigOper
            oper = SystemConfigOper()
            all_cfg = oper.all() if hasattr(oper, "all") else {}
            if isinstance(all_cfg, dict):
                for k, val in all_cfg.items():
                    ks = str(k or "")
                    if "115" in ks or ks.startswith("plugin."):
                        ck = _extract_ck(val)
                        if ck:
                            return ck
        except Exception:
            pass

        return ""

    def _fetch_storage_options(self) -> List[dict]:
        opts: List[dict] = [
            {"title": "本地存储 (local，无需 115)", "value": "local"},
            {"title": "115 网盘 (u115)", "value": "u115"},
        ]
        seen = {"local", "u115"}
        for stype, sname in self._iter_mp_storages():
            if not stype or stype in seen:
                continue
            opts.append({"title": f"{sname} ({stype})" if sname != stype else stype, "value": stype})
            seen.add(stype)
        if "115网盘Plus" not in seen:
            opts.append({"title": "115网盘Plus (第三方存储插件)", "value": "115网盘Plus"})
            seen.add("115网盘Plus")
        cur = str((getattr(self, "_config", None) or {}).get("target_storage") or "").strip()
        if cur and cur not in seen:
            opts.append({"title": cur, "value": cur})
        return opts

    def _local_transfer_mode(self) -> str:
        raw = str((getattr(self, "_config", None) or {}).get("local_transfer_mode", "link") or "link").strip().lower()
        return raw if raw in ("link", "move", "copy", "softlink") else "link"

    @staticmethod
    def _is_file_settled(fp: Path, min_age_sec: float = 10.0) -> bool:
        """Return True if local file is not a temp download fragment and hasn't just been modified."""
        low = fp.name.lower()
        if low.endswith((".!qb", ".part", ".tmp", ".downloading", ".aria2")):
            return False
        if min_age_sec > 0:
            try:
                if (time.time() - fp.stat().st_mtime) < min_age_sec:
                    return False
            except OSError:
                return False
        return True

    @staticmethod
    def _transfer_local_file(src: Path, dst: Path, mode: str = "link") -> str:
        """Organize local video to dst via link/move/copy/softlink; fallback link->copy on EXDEV."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            if dst.exists() or dst.is_symlink():
                return "exists"
            if src.resolve() == dst.resolve():
                return "exists"
        except OSError:
            if dst.exists() or dst.is_symlink():
                return "exists"

        m = (mode or "link").strip().lower()
        if m == "link":
            try:
                os.link(src, dst)
                return "link"
            except FileExistsError:
                return "exists"
            except OSError as exc:
                logger.warning(f"[JavOrganizer] 硬链接失败（可能跨磁盘），自动降级为复制: {src} -> {dst} ({exc})")
                shutil.copy2(src, dst)
                return "copy"
        if m == "softlink":
            os.symlink(src, dst)
            return "softlink"
        if m == "move":
            shutil.move(str(src), str(dst))
            return "move"
        shutil.copy2(src, dst)
        return "copy"

    def _routing_rules_text(self) -> str:
        return str(self._config.get("routing_rules", DEFAULT_ROUTING_RULES) or DEFAULT_ROUTING_RULES)

    def _naming_kwargs(self) -> Dict[str, Any]:
        cfg = self._config or {}
        raw_thresh = cfg.get("multi_actor_threshold", DEFAULT_MULTI_ACTOR_THRESHOLD)
        try:
            thresh = max(0, int(DEFAULT_MULTI_ACTOR_THRESHOLD if raw_thresh is None or raw_thresh == "" else raw_thresh))
        except (TypeError, ValueError):
            thresh = DEFAULT_MULTI_ACTOR_THRESHOLD
        return {
            "folder_template": str(cfg.get("folder_template", DEFAULT_FOLDER_TEMPLATE) or DEFAULT_FOLDER_TEMPLATE).strip(),
            "file_template": str(cfg.get("file_template", DEFAULT_FILE_TEMPLATE) or DEFAULT_FILE_TEMPLATE).strip(),
            "unknown_actor": str(cfg.get("unknown_actor", DEFAULT_UNKNOWN_ACTOR) or DEFAULT_UNKNOWN_ACTOR).strip(),
            "multi_actor_threshold": thresh,
            "multi_actor_label": str(cfg.get("multi_actor_label", DEFAULT_MULTI_ACTOR_LABEL) or DEFAULT_MULTI_ACTOR_LABEL).strip(),
        }

    def _cloud115_watch_dirs(self) -> List[str]:
        raw = str(self._config.get("cloud115_watch_dirs", "/云下载") or "/云下载")
        return ["/" + x.strip().strip("/") for x in raw.replace("\n", ",").split(",") if x.strip()]

    def _offline_target_dir(self) -> str:
        raw = (self._config or {}).get("batch_offline_target_dir")
        if isinstance(raw, list):
            raw = raw[0] if raw else ""
        custom = str(raw or "").strip()
        if custom:
            return custom
        dirs = self._cloud115_watch_dirs()
        return dirs[0] if dirs else "/云下载"

    def run_tg_progress_report(self) -> Dict[str, Any]:
        """Periodically push 115 batch offline and scraping progress to TG Bot."""
        if not self._enabled or not self._tg_bot:
            return {"sent": 0, "reason": "disabled"}
        if not getattr(self._tg_bot, "allowed_chat_ids", None):
            return {"sent": 0, "reason": "no_chat_ids"}

        bo = self._batch_offline.get_status() if self._batch_offline else {}
        summary = self._get_history_summary()
        total_items = int(bo.get("total_items", 0) or 0)
        next_idx = int(bo.get("next_index", 0) or 0)
        total_ok = int(summary.get("total_ok", 0) or 0)
        today_ok = int(summary.get("today_ok", 0) or 0)
        scrape_fail = int(summary.get("fail_count", 0) or 0)
        watch_now = int(bo.get("watch_items_now", 0) or 0)

        mr = self._load_manual_status()
        is_bo_active = bool(bo.get("running")) or (str(bo.get("status") or "") in ("paused", "paused_reload") and total_items > 0)
        is_mr_active = bool(mr.get("running", False))
        has_new_scrape = self._tg_last_reported_total_ok is not None and total_ok > self._tg_last_reported_total_ok
        has_pending_watch = total_items > 0 and watch_now > 0

        if not (is_bo_active or is_mr_active or has_new_scrape or has_pending_watch):
            self._tg_last_reported_total_ok = total_ok
            return {"sent": 0, "reason": "idle"}

        status_map = {"running": "运行中", "paused": "已暂停", "paused_reload": "重载续跑中", "done": "已全部提交", "idle": "空闲"}
        st_cn = status_map.get(str(bo.get("status") or "idle"), str(bo.get("status") or "未知"))
        pct = round((next_idx / total_items) * 100, 1) if total_items > 0 else 0.0
        interval_mins = max(1, int((self._config or {}).get("tg_bot_progress_interval", 30) or 30))
        watch_dir = self._offline_target_dir()

        lines = [
            f"📊 115 离线与刮削进度播报（每 {interval_mins} 分钟）",
        ]
        if is_bo_active:
            lines.extend([
                "━━━━━━━━━━━━━━",
                f"📥 批量离线：{st_cn}",
                f"• 队列进度：{next_idx}/{total_items}（{pct}%，第 {bo.get('batches_done', 0)}/{bo.get('total_batches', 0)} 批）",
                f"• 已提交：{bo.get('submitted', 0)} | 已存在：{bo.get('already_in_115', 0)} | 失败：{bo.get('failed_count', 0)}",
                f"• 离线目录：{watch_dir}（当前待处理 {watch_now} 项）",
            ])
            paused_reason = str(bo.get("paused_reason") or "").strip()
            if paused_reason:
                lines.append(f"⏸ 暂停原因：{paused_reason}")
        if is_mr_active:
            mr_total = int(mr.get("total", 0) or 0)
            mr_done = int(mr.get("done", 0) or 0)
            mr_pct = round(min(100.0, (mr_done * 100.0) / max(1, mr_total)), 1) if mr_total > 0 else 0.0
            lines.extend([
                "━━━━━━━━━━━━━━",
                "📋 手动整理：进行中",
                f"• 进度：{mr_done}/{mr_total}（{mr_pct}%） | 成功 {int(mr.get('ok', 0) or 0)} · 跳过 {int(mr.get('skipped', 0) or 0)} · 失败 {int(mr.get('failed', 0) or 0)}",
            ])
            if mr.get("current"):
                lines.append(f"• 当前：{mr.get('current')}")
        lines.extend([
            "━━━━━━━━━━━━━━",
            "🎬 刮削整理进度：",
            f"• 今日入库：{today_ok} 部 | 累计入库：{total_ok} 部 | 失败：{scrape_fail}",
        ])
        recent_rows = self._get_history(limit=5)
        if recent_rows:
            lines.append("━━━━━━━━━━━━━━")
            lines.append("📌 最近 5 条整理记录：")
            for r in recent_rows:
                lines.append(f"• {r.get('number', '?')} | {r.get('status', '')} | {r.get('created_at', '')}")

        sent = self._tg_bot.send_broadcast("\n".join(lines))
        self._tg_last_reported_total_ok = total_ok
        return {"sent": sent, "total_ok": total_ok, "next_index": next_idx, "total_items": total_items}

    @staticmethod
    def _plus_cooldown():
        # Plus does not expose an OpenAPI cooldown counter. Read only its own errors.
        now = time.time()
        for path in (Path("/config/logs/plugins/p115disk.log"), Path("/config/logs/moviepilot.log")):
            try:
                with path.open("rb") as f:
                    f.seek(max(0, path.stat().st_size - 131072))
                    lines = f.read().decode(errors="ignore").splitlines()
                for line in reversed(lines):
                    if not re.search(r"P115Disk|115网盘Plus", line, re.I):
                        continue
                    if not re.search(r"访问上限|频繁|限流|风控|Too Many Requests|HTTP[ /]+429", line, re.I):
                        continue
                    at = re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line)
                    if at:
                        elapsed = now - datetime.strptime(at[0], "%Y-%m-%d %H:%M:%S").timestamp()
                        if 0 <= elapsed < 3600:
                            return max(1, int(3600-elapsed))
            except (OSError, ValueError):
                continue
        return 0

    def _detect_115_risk_cooldown(self, u115_oper: Any = None) -> int:
        """Detect active 115 risk-control cooldown (in seconds) from oper/module attributes or latest log tails."""
        now_ts = time.time()
        if u115_oper is not None:
            for attr in ("_cooldown_until", "cooldown_until", "risk_until", "_risk_until", "block_until"):
                val = getattr(u115_oper, attr, None)
                if isinstance(val, (int, float)) and val > now_ts:
                    return max(1, int(val - now_ts))

        if self._cloud_storage_name() == PLUS:
            return self._plus_cooldown()
        for path in (Path("/config/logs/moviepilot.log"), Path("/config/logs/plugins/javorganizer.log")):
            try:
                with path.open("rb") as f:
                    f.seek(max(0, path.stat().st_size - 262144))
                    lines = f.read().decode(errors="ignore").splitlines()
                for line in reversed(lines):
                    m = re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d).*?u115.*?风控冷却[^0-9]{0,9}(\d+)\s*秒", line)
                    if m:
                        elapsed = now_ts - datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").timestamp()
                        if 0 <= elapsed < int(m[2]):
                            return max(1, int(int(m[2])-elapsed))
                        break
            except (OSError, ValueError):
                continue
        candidates: List[Path] = []
        for log_dir in (Path("/config/logs"), Path("/config/logs/plugins")):
            if log_dir.is_dir():
                try:
                    for fp in log_dir.iterdir():
                        if fp.is_file() and fp.suffix.lower() == ".log":
                            candidates.append(fp)
                except Exception:
                    pass
        candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)

        for lp in candidates[:6]:
            try:
                sz = lp.stat().st_size
                with lp.open("rb") as fp:
                    if sz > 16384:
                        fp.seek(sz - 16384)
                    tail_txt = fp.read().decode("utf-8", errors="ignore")
                tail_lines = tail_txt.splitlines()[-40:]
                for line in reversed(tail_lines):
                    m = re.search(r"风控冷却中\s*[（(]\s*剩余\s*(\d+)\s*秒\s*[）)]", line)
                    if m:
                        sec = int(m.group(1))
                        m_tm = re.search(r"\b(\d{2}):(\d{2}):(\d{2})\b", line)
                        if m_tm:
                            hh, mm, ss = int(m_tm.group(1)), int(m_tm.group(2)), int(m_tm.group(3))
                            now_dt = datetime.now()
                            log_dt = now_dt.replace(hour=hh, minute=mm, second=ss, microsecond=0)
                            diff = (now_dt - log_dt).total_seconds()
                            if diff < -43200:
                                diff += 86400
                            if 0 <= diff <= 300 and sec > 0:
                                return max(1, sec - int(diff))
                        elif sec > 0:
                            return sec
            except Exception:
                continue
        return 0

    def _notify_115_risk_cooldown(self, source_label: str, cooldown_sec: int, detail_text: str = "") -> None:
        """Send TG/MP notification when 115 risk-control cooldown triggers (rate-limited for background watch)."""
        now_ts = time.time()
        if source_label == "115转存":
            last_ts = float(_RT.get("risk_alert_ts", 0.0) or 0.0)
            if now_ts - last_ts < 1800:
                return
            _RT["risk_alert_ts"] = now_ts
        if cooldown_sec > 0:
            mins = max(1, round(cooldown_sec / 60))
            eta_str = (datetime.now() + timedelta(seconds=cooldown_sec)).strftime("%H:%M")
            cd_desc = f"剩余约 {cooldown_sec} 秒（约 {mins} 分钟，预计 {eta_str} 左右恢复）"
        else:
            cd_desc = "连续多次 115 操作失败，疑似触发风控（底层未返回具体倒计时）"
        body = f"• 来源：{source_label}\n• 状态：{cd_desc}"
        if detail_text:
            body += f"\n{detail_text}"
        body += "\n• 建议：等待风控冷却结束后再重新运行"
        self._send_plugin_notify("⚠️ JavOrganizer 触发 115 风控冷却，已自动停止", body)

    def _tg_get_logs(self, limit: int = 100) -> str:
        """Read recent compact JavOrganizer log lines (filtered and trimmed to fit cleanly in TG)."""
        from collections import deque
        candidates = [
            Path("/config/logs/plugins/javorganizer.log"),
            Path("/config/logs/plugins/JavOrganizer.log"),
            Path("/config/logs/moviepilot.log"),
            Path("/config/logs/app.log"),
        ]
        max_lines = max(10, int(limit or 100))
        matched: deque = deque(maxlen=max_lines)
        noise_keys = ("dispatcher.py", "已触发媒体服务器", "GET /api/", "OSS Token", "SHA1 计算完成", "开始分片上传", "进度:")
        for lp in candidates:
            if not lp.is_file():
                continue
            try:
                is_plugin_log = lp.name.lower() == "javorganizer.log"
                sz = lp.stat().st_size
                with lp.open("rb") as fp:
                    if sz > 524288:
                        fp.seek(sz - 524288)
                    text_chunk = fp.read().decode("utf-8", errors="ignore")
                for raw_line in text_chunk.splitlines():
                    s = raw_line.strip()
                    if not s:
                        continue
                    if not is_plugin_log and ("JavOrganizer" not in s and "javorganizer" not in s.lower()):
                        continue
                    if any(nk in s for nk in noise_keys):
                        continue
                    lvl = ""
                    if "ERROR" in s or "【ERROR】" in s:
                        lvl = "ERR "
                    elif "WARNING" in s or "【WARNING】" in s:
                        lvl = "WARN "
                    m_t = re.search(r"\b(\d{2}:\d{2}:\d{2})\b", s)
                    tm_s = m_t.group(1) if m_t else ""
                    body = re.sub(
                        r"^(?:【?(?:INFO|WARNING|ERROR|DEBUG)】?:?\s*)?(?:\d{4}-\d{2}-\d{2}\s+)?\d{2}:\d{2}:\d{2}(?:[,.]\d+)?\s*(?:\[-\]\s*)?(?:-\s*)?(?:javorganizer\s*-\s*)?(?:\[JavOrganizer\]\s*)?",
                        "",
                        s,
                        flags=re.IGNORECASE,
                    ).strip()
                    if not body:
                        continue
                    if len(body) > 120:
                        body = body[:117] + "…"
                    prefix = f"[{lvl}{tm_s}] " if (lvl or tm_s) else ""
                    matched.append(f"{prefix}{body}")
                if matched:
                    return f"📜 最近日志（{lp.name}，最新 {len(matched)} 条）：\n\n" + "\n".join(matched)
            except Exception:
                continue

        rows = self._get_history(limit=min(30, max_lines))
        if not rows:
            return "📜 暂无可读取的插件日志文件或整理记录。"
        lines = ["📜 未找到日志文件，以下为最近整理记录："]
        for r in rows:
            lines.append(f"• [{r.get('created_at', '')}] {r.get('number', '')} | {r.get('status', '')} | {r.get('entry_type', '')}")
        return "\n".join(lines)

    def _load_manual_status(self) -> Dict[str, Any]:
        """Return the freshest manual organize status between memory and disk."""
        mem = dict(getattr(self, "_manual_rescrape_status", None) or {})
        disk: Dict[str, Any] = {}
        if hasattr(self, "_data_dir"):
            try:
                mp_file = self._data_dir / "manual_rescrape_status.json"
                if mp_file.exists():
                    disk = json.loads(mp_file.read_text(encoding="utf-8"))
            except Exception:
                disk = {}
        if not disk:
            return mem
        if not mem:
            return disk
        mem_ts = str(mem.get("updated_at") or "")
        disk_ts = str(disk.get("updated_at") or "")
        if disk_ts > mem_ts:
            return disk
        if disk_ts == mem_ts and bool(disk.get("running")) and not bool(mem.get("running")):
            return disk
        return mem

    def _tg_get_manual_progress(self) -> str:
        """Return formatted manual organize progress for Telegram bot (only when running)."""
        mr = self._load_manual_status()
        mr_running = bool(mr.get("running", False))
        if not mr_running:
            return "📭 暂无运行中的手动整理任务。"
        mr_total = int(mr.get("total", 0) or 0)
        mr_done = int(mr.get("done", 0) or 0)
        mr_pct = round(min(100.0, (mr_done * 100.0) / max(1, mr_total)), 1) if mr_total > 0 else 0.0
        lines = [
            "📋 手动整理入库进度（进行中）",
            "━━━━━━━━━━━━━━",
            f"• 进度：{mr_done} / {mr_total}（{mr_pct}%）",
            f"• 统计：成功 {int(mr.get('ok', 0) or 0)} · 跳过 {int(mr.get('skipped', 0) or 0)} · 失败 {int(mr.get('failed', 0) or 0)}",
        ]
        if mr.get("current"):
            lines.append(f"• 当前：{mr.get('current')}")
        if mr.get("updated_at"):
            lines.append(f"• 更新：{mr.get('updated_at')}")
        rows = self._get_history(limit=5, entry_type="手动整理")
        if rows:
            lines.append("━━━━━━━━━━━━━━")
            lines.append("📌 最近 5 条整理记录：")
            for r in rows:
                lines.append(f"• {r.get('number', '?')} | {r.get('status', '')} | {r.get('created_at', '')}")
        return "\n".join(lines)

    def _tg_get_scrape_progress(self) -> str:
        """Return formatted scraping & organization progress for Telegram bot."""
        summary = self._get_history_summary()
        bo = self._batch_offline.get_status() if self._batch_offline else {}
        mr = self._load_manual_status()
        mr_total = int(mr.get("total", 0) or 0)
        mr_done = int(mr.get("done", 0) or 0)
        mr_running = bool(mr.get("running", False))
        mr_pct = round(min(100.0, (mr_done * 100.0) / max(1, mr_total)), 1) if mr_total > 0 else 0.0
        mr_state = "进行中" if mr_running else ("已完成" if mr_total > 0 else "空闲")
        rows = self._get_history(limit=5)
        lines = [
            "🎬 刮削整理进度",
            "━━━━━━━━━━━━━━",
            f"• 今日入库：{summary.get('today_ok', 0)} 部",
            f"• 累计入库：{summary.get('total_ok', 0)} 部（失败 {summary.get('fail_count', 0)}）",
            f"• 115 监控扫描：{'已开启' if self._config.get('cloud115_enabled') else '未开启'} | 离线目录待处理：{bo.get('watch_items_now', 0)} 项",
            f"• 本地监控扫描：{'已开启' if self._config.get('local_watch_enabled') else '未开启'}",
            f"• 手动整理：{mr_state}" + (f" ({mr_done}/{mr_total}, {mr_pct}%, 成功 {int(mr.get('ok', 0) or 0)}/跳过 {int(mr.get('skipped', 0) or 0)}/失败 {int(mr.get('failed', 0) or 0)})" if mr_total > 0 or mr_running else ""),
        ]
        if mr_running and mr.get("current"):
            lines.append(f"• 当前处理：{mr.get('current')}")
        if rows:
            lines.append("━━━━━━━━━━━━━━")
            lines.append("📌 最近 5 条整理记录：")
            for r in rows:
                lines.append(f"• {r.get('number', '?')} | {r.get('status', '')} | {r.get('created_at', '')}")
        return "\n".join(lines)

    def _get_manual_resume_info(self) -> Dict[str, Any]:
        if not hasattr(self, "_data_dir"):
            return {}
        rf = self._data_dir / "manual_rescrape_resume.json"
        if not rf.is_file():
            return {}
        try:
            data = json.loads(rf.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _clear_manual_resume_info(self) -> None:
        old_t = _RT.pop("manual_resume_timer", None)
        if old_t is not None:
            try:
                old_t.cancel()
            except Exception:
                pass
        if hasattr(self, "_data_dir"):
            try:
                (self._data_dir / "manual_rescrape_resume.json").unlink(missing_ok=True)
            except Exception:
                pass

    def run_resume_manual_rescrape(self, auto_triggered: bool = False) -> Dict[str, Any]:
        """Resume the previously interrupted manual scrape/organize task from remaining video paths."""
        if not self._enabled:
            return {"success": False, "message": "插件未启用"}
        mr_now = self._load_manual_status()
        if bool(mr_now.get("running", False)):
            return {"success": False, "message": "当前已有手动整理任务正在运行中"}
        info = self._get_manual_resume_info()
        rem_paths = [str(p).strip() for p in (info.get("remaining_paths") or []) if str(p).strip()]
        if not rem_paths:
            return {"success": False, "message": "暂无可恢复的已中断手动任务"}
        logger.info(f"[JavOrganizer] {'自动' if auto_triggered else '手动'}恢复上次中断的手动整理任务: 剩余 {len(rem_paths)} 部")
        self._send_plugin_notify(
            "▶️ JavOrganizer 115 冷却结束，自动恢复手动任务" if auto_triggered else "▶️ JavOrganizer 已恢复上次中断的手动任务",
            f"• 剩余待处理：{len(rem_paths)} 部\n• 提示：如需取消可随时发送 /stopmanual",
        )
        kwargs = dict(info.get("kwargs") or {})
        return self.run_manual_rescrape_dirs("\n".join(rem_paths), **kwargs)

    def _tg_resume_manual_scrape(self) -> str:
        """Resume interrupted manual task via Telegram bot."""
        mr_now = self._load_manual_status()
        if bool(mr_now.get("running", False)):
            return "⏳ 当前已有手动整理任务正在运行中，请先用 📋 手动进度 查看。"
        info = self._get_manual_resume_info()
        rem = list(info.get("remaining_paths") or [])
        if not rem:
            return "📭 暂无可恢复的已中断手动整理任务。"
        threading.Thread(target=self.run_resume_manual_rescrape, kwargs={"auto_triggered": False}, daemon=True).start()
        return f"▶️ 已恢复执行上次中断的手动整理任务（剩余 {len(rem)} 部），可用 📋 手动进度 实时查看！"

    def _tg_stop_manual_scrape(self) -> str:
        """Request immediate cancellation of any running manual scrape/organize task."""
        old_t = _RT.pop("manual_resume_timer", None)
        if old_t is not None:
            try:
                old_t.cancel()
            except Exception:
                pass
        _MANUAL_STOP_EVENT.set()
        mr = self._load_manual_status()
        if bool(mr.get("running", False)):
            logger.info("[JavOrganizer] 收到取消指令，正在停止当前手动刮削任务（处理完当前步骤后立即退出）...")
            return "⏹ 已发送停止信号！当前正在处理的一步完成后会立即安全退出。"
        return "ℹ️ 已触发停止信号（当前无运行中的手动刮削任务）。"

    def _tg_trigger_manual_scrape(self) -> str:
        """Trigger an immediate scrape/organize pass from Telegram bot."""
        if bool((self._config or {}).get("cloud115_enabled", False)) or self._target_storage() in PROVIDERS:
            res = self.run_cloud115_watch(force=True)
            if isinstance(res, dict) and res.get("skipped"):
                return f"⏳ 115 刮削整理未执行：{res.get('reason') or res.get('skipped')}"
            ok_cnt = int((res or {}).get("organized", 0) or 0)
            fail_cnt = int((res or {}).get("failed", 0) or 0)
            return f"✅ 115 手动刮削整理完成：本次入库 {ok_cnt} 部，失败 {fail_cnt} 部。"
        res = self.run_local_watch()
        if isinstance(res, dict) and res.get("skipped"):
            return f"⏳ 本地刮削整理未执行：{res.get('reason') or res.get('skipped')}"
        ok_cnt = int((res or {}).get("organized", 0) or 0)
        fail_cnt = int((res or {}).get("failed", 0) or 0)
        return f"✅ 本地手动刮削整理完成：本次入库 {ok_cnt} 部，失败 {fail_cnt} 部。"

    def _fetch_remote_version_info(self) -> Dict[str, Any]:
        proxy = str((self._config or {}).get("proxy", "") or "").strip()
        use_mp_proxy = bool((self._config or {}).get("use_mp_proxy", True))
        proxies = _resolve_proxy(proxy or None, use_mp_proxy)
        url = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/package.v3.json"
        r = requests.get(url, proxies=proxies, timeout=12)
        r.raise_for_status()
        data = r.json() or {}
        info = data.get("JavOrganizer") or {}
        ver = str(info.get("version") or "").strip()
        hist = info.get("history") or {}
        changelog = str(hist.get(f"v{ver}") or hist.get(ver) or "").strip()
        return {"version": ver, "changelog": changelog}

    def _tg_get_version_info(self) -> str:
        cur = str(getattr(self, "plugin_version", "") or "unknown")
        try:
            remote = self._fetch_remote_version_info()
            rver = remote.get("version") or "未知"
            clog = remote.get("changelog") or ""
            status = "✅ 已是最新版本" if rver == cur else f"🆕 发现新版本 v{rver}（可发送 /update 更新）"
            lines = [
                "🏷 插件版本信息（JavOrganizer）",
                "━━━━━━━━━━━━━━",
                f"• 当前版本：v{cur}",
                f"• 仓库最新：v{rver}",
                f"• 状态：{status}",
            ]
            if clog:
                lines.append(f"• 最新说明：{clog}")
            return "\n".join(lines)
        except Exception as e:
            return f"🏷 当前插件版本：v{cur}\n⚠️ 检查仓库最新版本失败: {e}"

    def _tg_trigger_update(self) -> str:
        cur = str(getattr(self, "plugin_version", "") or "unknown")
        try:
            remote = self._fetch_remote_version_info()
            rver = remote.get("version") or ""
            clog = remote.get("changelog") or ""
        except Exception as e:
            return f"❌ 检查远程仓库版本失败（当前 v{cur}）: {e}"

        if rver and rver == cur:
            return f"✅ 当前已是最新版本 v{cur}，无需更新。"

        repo_url = "https://github.com/wei9527633/MoviePilot-Plugins/"
        try:
            from app.helper.plugin import PluginHelper  # type: ignore
            ph = PluginHelper()
            ok, msg = ph.install(pid="JavOrganizer", repo_url=repo_url)
            if ok:
                try:
                    from app.core.plugin import PluginManager  # type: ignore
                    PluginManager().reload_plugin("JavOrganizer")
                except Exception:
                    pass
                return (
                    f"✅ 已更新插件：v{cur} → v{rver}\n"
                    + (f"📝 更新内容：{clog}" if clog else "")
                )
            return f"⚠️ 发现新版本 v{rver}，自动更新返回：{msg or '失败'}，请前往 MoviePilot 插件市场手动点更新。"
        except Exception as e:
            return (
                f"🆕 发现新版本 v{rver}（当前 v{cur}）\n"
                f"⚠️ 调用 MP 自动更新接口失败: {e}\n"
                f"请前往 MoviePilot 插件列表点击更新。"
                + (f"\n📝 更新内容：{clog}" if clog else "")
            )

    def _cloud115_exclude_dirs(self) -> List[str]:
        raw = str(
            self._config.get("cloud115_exclude_dirs", "remux,4k特效remux,纪录片,种子文件")
            or "remux,4k特效remux,纪录片,种子文件"
        )
        return [x.strip() for x in raw.replace("\n", ",").split(",") if x.strip()]

    def _is_in_local_watch(self, path_str: str) -> bool:
        if not path_str or ".jo-ltx" in Path(path_str).parts:
            return False
        norm = "/" + str(path_str).strip().lstrip("/")
        for d in self._watch_local_dirs():
            if norm.startswith(d + "/") or norm == d:
                return True
        return False

    # ------------------------------------------------------------------
    # Scrape + Translate helper
    # ------------------------------------------------------------------
    def _scrape_and_translate(self, parsed: ParsedFile, force_refresh: bool = False) -> Optional[JavMetadata]:
        if not self._scraper or not self._translator:
            return None
        meta = self._scraper.scrape(parsed, force_refresh=force_refresh)
        if not meta:
            return JavMetadata(
                number=parsed.number,
                title=parsed.number,
                original_title=parsed.number,
                source="local",
                category=parsed.category,
            )
        if parsed.category == "domestic":
            from .translator import to_simplified
            meta.title_zh = to_simplified(meta.title_zh or meta.title)
            if meta.plot and not meta.plot_zh:
                meta.plot_zh = to_simplified(meta.plot)
            self._scraper.save_cache(meta)
            return meta

        orig_actor_glossary = (
            self._translator._extract_actress_glossary(list(meta.actors or []))
            if getattr(meta, "category", "") != "domestic"
            else []
        )
        dp = getattr(self, "_dict_pack", None)
        dict_changed = bool(dp and dp.enabled and dp.apply_to_metadata(meta))

        import re as _re
        has_kana = bool(_re.search(r"[\u3040-\u30ff]", meta.title_zh or ""))
        plot_mode = getattr(self._translator, "plot_translate_mode", "follow_ai")
        need_plot_zh = bool(meta.plot and not meta.plot_zh and plot_mode != "off")
        need_ai_title_override = bool(
            getattr(self._translator, "ai_override_javdb_title", False)
            and callable(getattr(self._translator, "is_ai_ready", None))
            and self._translator.is_ai_ready()
            and getattr(meta, "source", "") != "local"
            and not getattr(meta, "title_zh_by_ai", False)
            and (meta.original_title or meta.title)
        )
        if plot_mode == "off" and meta.plot_zh:
            meta.plot_zh = ""
        if not meta.title_zh or has_kana or need_plot_zh or force_refresh or need_ai_title_override:
            if force_refresh:
                src_title = meta.original_title or meta.title
                if src_title:
                    if orig_actor_glossary:
                        meta.title_zh = self._translator.translate_text(src_title, kind="title", extra_glossary=orig_actor_glossary) or meta.title_zh
                    else:
                        meta.title_zh = self._translator.translate_text(src_title, kind="title") or meta.title_zh
                if plot_mode == "off":
                    meta.plot_zh = ""
                elif meta.plot:
                    if orig_actor_glossary:
                        meta.plot_zh = self._translator.translate_plot(meta.plot, extra_glossary=orig_actor_glossary) or meta.plot_zh
                    else:
                        meta.plot_zh = self._translator.translate_plot(meta.plot) or meta.plot_zh
            else:
                translated = (
                    self._translator.translate_metadata(meta, extra_glossary=orig_actor_glossary)
                    if orig_actor_glossary
                    else self._translator.translate_metadata(meta)
                )
                if isinstance(translated, JavMetadata):
                    meta = translated
                else:
                    src_title = meta.original_title or meta.title
                    if src_title and (not meta.title_zh or has_kana):
                        if orig_actor_glossary:
                            meta.title_zh = self._translator.translate_text(src_title, kind="title", extra_glossary=orig_actor_glossary) or meta.title_zh
                        else:
                            meta.title_zh = self._translator.translate_text(src_title, kind="title") or meta.title_zh
                    if need_plot_zh:
                        if orig_actor_glossary:
                            meta.plot_zh = self._translator.translate_plot(meta.plot, extra_glossary=orig_actor_glossary) or meta.plot_zh
                        else:
                            meta.plot_zh = self._translator.translate_plot(meta.plot) or meta.plot_zh
            self._scraper.save_cache(meta)
        elif dict_changed:
            self._scraper.save_cache(meta)
        return meta

    # ------------------------------------------------------------------
    # MP Native Chain Hooks: MediaRecognize -> TransferRename -> TransferComplete
    # ------------------------------------------------------------------
    @eventmanager.register(ChainEventType.MediaRecognize)
    def handle_media_recognize(self, event: Event):
        if not self._enabled or not event or not event.event_data:
            return
        data = event.event_data
        # If another plugin already provided mediainfo, skip
        if isinstance(data.get("mediainfo"), dict):
            return
        raw_title = str(data.get("title") or "").strip()
        meta_obj = data.get("meta")
        org_str = str(getattr(meta_obj, "org_string", "") or "").strip() if meta_obj else ""
        if not raw_title and not org_str:
            return

        parsed = parse_file(raw_title + ".mp4") if raw_title else None
        if not parsed and org_str:
            parsed = parse_file(org_str + ".mp4")
        if not parsed:
            return

        meta = self._scrape_and_translate(parsed)
        if not meta or meta.source == "local":
            return

        logger.info(f"[JavOrganizer] 补充识别命中番号: {parsed.number} (原标题: {raw_title})")

        data["mediainfo"] = {
            "media_source": "jav",
            "media_id": parsed.number,
            "type": MediaType.MOVIE.value,
            "title": f"{parsed.number} {meta.display_title}".strip(),
            "original_title": meta.original_title or meta.title,
            "year": meta.year or "",
            "overview": meta.display_plot,
            "poster_path": meta.cover_url,
            "backdrop_path": meta.cover_url,
            "release_date": meta.release_date,
            "vote_average": meta.rating,
        }

    @eventmanager.register(ChainEventType.TransferIntercept)
    def handle_verified_transfer(self, event: Event):
        ed = getattr(event, "event_data", None)
        item = getattr(ed, "fileitem", None)
        if (not self._enabled or getattr(ed, "cancel", False)
                or getattr(item, "storage", "") != "local"):
            return
        path = Path(item.path)
        if not is_video_file(path) or not self._is_in_local_watch(str(path)):
            return
        if bonus_main(path):
            ed.cancel, ed.source, ed.reason = True, "JavOrganizer", "已识别附赠视频，仅整理正片"
            return
        if not upgrades.enabled(self):
            return
        parsed = parse_file(path)
        if not parsed:
            return
        try:
            if not upgrades.library(self, parsed.number.upper()):
                return
        except Exception:
            ed.cancel, ed.source, ed.reason = True, "JavOrganizer", "无法核对替换目录"
            return
        ed.cancel, ed.source, ed.reason = True, "JavOrganizer", "插件接管同番号验证替换"
        self._start_local_transfer(path, replacement_only=True)

    @eventmanager.register(ChainEventType.TransferRename)
    def handle_transfer_rename(self, event: Event):
        if not self._enabled or not event or not event.event_data:
            return
        ed = event.event_data
        source_path = str(getattr(ed, "source_path", "") or "")
        rename_dict = getattr(ed, "rename_dict", None) or {}
        in_watch = self._is_in_local_watch(source_path)

        # Only intercept files in watched local AV dirs or explicitly recognized by this plugin
        parsed = parse_file(source_path or str(rename_dict.get("original_name") or ""))
        if not parsed:
            return
        if not in_watch and not (self._scraper and self._scraper.get_cached(parsed.number)):
            return
        parsed = self._enrich_parsed_from_mteam(parsed)

        meta = self._scraper.get_cached(parsed.number) if self._scraper else None
        dest_base = getattr(ed, "path", None)
        preserve_suffix = bool(self._config.get("preserve_suffix", True))

        naming_kw = self._naming_kwargs()
        folder_abs, file_abs, rename_str = build_target_paths(
            parsed=parsed,
            default_root=self._default_target_root(),
            raw_rules=self._routing_rules_text(),
            preserve_suffix=preserve_suffix,
            meta=meta,
            library_root=str(dest_base) if dest_base else None,
            **naming_kw,
        )

        # If target_115_root differs from MP directory setting root, keep relative fallback for MP
        if rename_str.startswith("/") and dest_base:
            base_dir_resolved = resolve_target_dir(
                parsed,
                default_root=self._default_target_root(),
                raw_rules=self._routing_rules_text(),
                meta=meta,
                unknown_actor=naming_kw["unknown_actor"],
                multi_actor_threshold=naming_kw["multi_actor_threshold"],
                multi_actor_label=naming_kw["multi_actor_label"],
            )
            prefix = base_dir_resolved.rstrip("/") + "/"
            if file_abs.startswith(prefix):
                rename_str = file_abs[len(prefix):]
            else:
                stem = PurePosixPath(file_abs).stem
                rename_str = f"{PurePosixPath(folder_abs).name}/{stem}{parsed.ext}"

        ed.updated = True
        ed.updated_str = rename_str
        ed.source = "JavOrganizer"
        logger.info(f"[JavOrganizer] 整理重命名分流: {source_path} -> {rename_str}")
        # MoviePilot controls native uploads. Rename is the last pre-transfer event.
        if in_watch and self._target_storage() in PROVIDERS and is_video_file(source_path):
            try:
                self._mp_ahead.start(self, Path(source_path))
            except Exception as exc:
                logger.info(f"[JavOrganizer] 原生整理暂不预匹配 ({type(exc).__name__})")

    @eventmanager.register(EventType.TransferComplete)
    def handle_transfer_complete(self, event: Event):
        if not self._enabled or not event or not event.event_data:
            return
        data = event.event_data
        fileitem = data.get("fileitem")
        transferinfo = data.get("transferinfo")
        mediainfo = data.get("mediainfo")
        if not transferinfo or not getattr(transferinfo, "target_item", None):
            return

        target_item: FileItem = transferinfo.target_item
        if target_item.storage != "local" and target_item.storage != self._cloud_storage_name() and "115" not in str(target_item.storage):
            return

        src_path = fileitem.path if fileitem else ""
        media_source = getattr(mediainfo, "media_source", None) if mediainfo else None
        parsed = parse_file(target_item.path, extra_context=Path(src_path).name if src_path else "")
        if not parsed:
            return
        if ".jo-ltx" in Path(src_path).parts:
            return
        if media_source != "jav" and not self._is_in_local_watch(src_path):
            return

        # Run post-processing asynchronously so TransferChain isn't blocked
        t = threading.Thread(
            target=self._safe_post_process,
            args=(
                "qB整理",
                parsed,
                Path(src_path) if src_path else None,
                target_item,
                getattr(transferinfo, "target_diritem", None),
                data,
            ),
            daemon=True,
        )
        t.start()

    @eventmanager.register(EventType.TransferFailed)
    def handle_transfer_failed(self, event: Event):
        if not self._enabled or not event or not event.event_data:
            return
        data = event.event_data
        fileitem = data.get("fileitem")
        src_path = str(fileitem.path or "") if fileitem else ""
        if not src_path or not self._is_in_local_watch(src_path):
            return
        local_file = Path(src_path)
        if not local_file.is_file() or not is_video_file(local_file):
            return
        parsed = parse_file(local_file)
        if not parsed:
            return
        if parsed.number.upper() in self._auto_skip_numbers():
            return
        self._start_local_transfer(local_file)

    def _start_local_transfer(self, local_file, replacement_only=False):
        src_path = str(local_file)
        with self._rescue_lock:
            if src_path in self._rescue_inflight:
                return False
            self._rescue_inflight.add(src_path)
        try:
            threading.Thread(target=self._direct_transfer_local_file,
                             args=(local_file, replacement_only), daemon=True).start()
            return True
        except Exception:
            with self._rescue_lock:
                self._rescue_inflight.discard(src_path)
            raise

    def _auto_skip_numbers(self):
        done = self._done_numbers_from_history()
        if upgrades.enabled(self):
            done.difference_update(upgrades.library(self))
        return done

    def _direct_transfer_local_file(self, local_file: Path, replacement_only=False, *,
                                    backlog=False, following=None) -> Dict[str, Any]:
        src_path = str(local_file)
        res_out: Dict[str, Any] = {"success": False, "reason": "unknown"}
        timer = None
        try:
            if getattr(self, "_watcher", None):
                timer = threading.Timer(45 * 60, issue_ops.report_timeout, (self._watcher, local_file))
                timer.daemon = True
                timer.start()
            with pipeline.lane.turn(backlog), self._rescue_exec_lock:
                if not local_file.is_file() or not self._is_in_local_watch(src_path):
                    res_out = {"success": False, "reason": "invalid_local_file"}
                    return res_out
                if bonus_main(local_file):
                    res_out = {"success": False, "skipped": True, "reason": "bonus"}
                    return res_out
                parsed = parse_file(local_file)
                if not parsed:
                    res_out = {"success": False, "reason": "not_jav"}
                    return res_out
                if self._target_storage() in PROVIDERS and self._detect_115_risk_cooldown():
                    res_out = {"success": False, "reason": "storage_cooldown"}
                    return res_out
                prepared = None
                if backlog and self._target_storage() in PROVIDERS:
                    recovery.PROGRESS[src_path] = "核对提前匹配的字幕"
                    prepared = self._lookahead.claim(
                        self, local_file, self._enrich_parsed_from_mteam(parse_file(local_file)), following)
                elif self._target_storage() in PROVIDERS:
                    prepared = self._mp_ahead.claim(self, local_file, self._enrich_parsed_from_mteam(parse_file(local_file)))
                recovery.PROGRESS[src_path] = "检查原始上传记录"
                prior = recovery.plan(self, local_file, parsed.number) if not replacement_only else None
                if prior:
                    res_out = recovery.resume(self, local_file, parsed, prior, _POST_LOCK, _U115_LOCK, prepared)
                    return res_out
                recovery.PROGRESS[src_path] = "判断是否需要替换"
                result = upgrades.accept(self, parsed, local_file, _POST_LOCK, _U115_LOCK)
                if result is not None or replacement_only:
                    res_out = result or {"success": False, "reason": "replacement_changed"}
                    return res_out
                parsed = self._enrich_parsed_from_mteam(parsed)
                meta = self._scrape_and_translate(parsed)
                if not meta or meta.source == "local":
                    logger.warning(f"[JavOrganizer] 自动接管跳过 ({parsed.number}): 未匹配到在线元数据 (source={getattr(meta, 'source', None)})")
                    res_out = {"success": False, "reason": "no_online_meta", "number": parsed.number}
                    return res_out

                preserve_suffix = bool(self._config.get("preserve_suffix", True))
                folder_abs, file_abs, _ = build_target_paths(
                    parsed=parsed,
                    default_root=self._default_target_root(),
                    raw_rules=self._routing_rules_text(),
                    preserve_suffix=preserve_suffix,
                    meta=meta,
                    **self._naming_kwargs(),
                )
                target_storage = self._target_storage()
                if target_storage == "local":
                    dest_path_obj = Path(file_abs)
                    on_exists_mode = self._dest_on_exists_mode()
                    src_size = self._local_file_size(local_file)
                    dup_in_lib = None
                    if not (dest_path_obj.exists() or dest_path_obj.is_symlink()):
                        dup_in_lib = self._find_local_library_same_num_same_size(parsed.number, src_size, exclude_path=local_file)
                    same_inode = False
                    if dest_path_obj.exists() or dest_path_obj.is_symlink() or dup_in_lib is not None:
                        conflict_target = dest_path_obj if (dest_path_obj.exists() or dest_path_obj.is_symlink()) else dup_in_lib
                        try:
                            same_inode = bool(conflict_target and local_file.resolve() == conflict_target.resolve())
                        except OSError:
                            same_inode = False
                        if not same_inode:
                            if on_exists_mode in ("skip", "verified_replace") or (dup_in_lib is not None and on_exists_mode == "rename_diff_size"):
                                if dup_in_lib is not None and on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                    moved_dup = self._move_local_dup_to_dir(local_file, parsed_number=parsed.number)
                                    res_out = {"success": True, "skipped": True, "reason": "moved_to_dup_dir" if moved_dup else "dest_exists_same_size", "number": parsed.number, "dest": moved_dup or str(conflict_target), "storage": "local"}
                                    return res_out
                                logger.info(f"[JavOrganizer] 库内已存在同番号同体积视频，跳过本地整理 ({parsed.number}): {conflict_target}")
                                res_out = {"success": True, "skipped": True, "reason": "dest_exists_same_size" if dup_in_lib else "dest_exists", "number": parsed.number, "dest": str(conflict_target), "storage": "local"}
                                return res_out
                            if on_exists_mode == "move_dup":
                                moved_dup = self._move_local_dup_to_dir(local_file, parsed_number=parsed.number)
                                res_out = {"success": True, "skipped": True, "reason": "moved_to_dup_dir", "number": parsed.number, "dest": moved_dup or str(conflict_target), "storage": "local"}
                                return res_out
                            if on_exists_mode == "overwrite" and (dest_path_obj.exists() or dest_path_obj.is_symlink()):
                                logger.info(f"[JavOrganizer] 本地整理覆盖删除原目标文件 ({parsed.number}): {file_abs}")
                                dest_path_obj.unlink()
                            elif on_exists_mode in ("rename_diff_size", "rename") and (dest_path_obj.exists() or dest_path_obj.is_symlink()):
                                def _lookup_auto_local(nm: str) -> Tuple[bool, Optional[int]]:
                                    cand = dest_path_obj.parent / nm
                                    if not (cand.exists() or cand.is_symlink()):
                                        return False, None
                                    return True, self._local_file_size(cand)

                                resolved_name, skip_reason, _ = self._resolve_dest_rename_candidate(
                                    dest_path_obj.name,
                                    self._local_file_size(local_file),
                                    on_exists_mode,
                                    _lookup_auto_local,
                                    quality_tag=self._extract_quality_label(local_file.name, parsed),
                                )
                                if not resolved_name:
                                    if on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                        moved_dup = self._move_local_dup_to_dir(local_file, parsed_number=parsed.number)
                                        res_out = {"success": True, "skipped": True, "reason": "moved_to_dup_dir" if moved_dup else "dest_exists_same_size", "number": parsed.number, "dest": moved_dup or file_abs, "storage": "local"}
                                        return res_out
                                    logger.info(f"[JavOrganizer] 目标文件已存在且大小相同，跳过本地整理 ({parsed.number}): {file_abs}")
                                    res_out = {"success": True, "skipped": True, "reason": skip_reason or "dest_exists_same_size", "number": parsed.number, "dest": file_abs, "storage": "local"}
                                    return res_out
                                dest_path_obj = dest_path_obj.parent / resolved_name
                                file_abs = str(dest_path_obj)
                    actual_mode = self._transfer_local_file(
                        local_file, dest_path_obj, mode=self._local_transfer_mode()
                    )
                    if actual_mode == "exists":
                        res_out = {"success": True, "skipped": True, "reason": "dest_exists"}
                        return res_out
                    dest_dir = FileItem(
                        storage="local",
                        type="dir",
                        path=folder_abs,
                        name=Path(folder_abs).name,
                    )
                    size = dest_path_obj.stat().st_size if dest_path_obj.exists() else None
                    target_item = FileItem(
                        storage="local",
                        type="file",
                        path=file_abs,
                        name=dest_path_obj.name,
                        basename=dest_path_obj.stem,
                        extension=dest_path_obj.suffix.lstrip("."),
                        size=size,
                    )
                    logger.info(
                        f"[JavOrganizer] 本地整理接管影片 ({actual_mode}): {local_file.name} -> {file_abs}"
                    )
                    if not self._safe_post_process("本地整理", parsed, local_file, target_item, dest_dir):
                        raise recovery.Pending("本地附件生成失败，已保留原记录")
                    self._reconcile_mp_transfer_history(
                        local_file, parsed, meta, target_item, dest_dir, transfer_mode=actual_mode
                    )
                    res_out = {
                        "success": True,
                        "number": parsed.number,
                        "dest": file_abs,
                        "storage": "local",
                        "mode": actual_mode,
                    }
                    return res_out

                with _U115_LOCK:
                    sc = StorageChain()
                    plus = self._cloud_storage_name() == PLUS
                    op = self._get_cloud_oper(sc) if plus else None
                    if plus and not op:
                        res_out = {"success": False, "reason": "provider_unavailable"}
                        return res_out
                    dest_dir = self._ensure_cloud_folder(sc, folder_abs)
                    if not dest_dir:
                        logger.warning(f"[JavOrganizer] 自动接管失败 ({parsed.number}): 无法创建 115 目录 {folder_abs}")
                        res_out = {"success": False, "reason": "cannot_create_115_dir", "folder": folder_abs}
                        return res_out

                    dest_name = PurePosixPath(file_abs).name
                    if plus:
                        existing = op.get_item_strict(Path(file_abs))
                    else:
                        existing = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=file_abs))
                    if existing:
                        res_out = {"success": False, "reason": "existing_unverified", "dest": file_abs}
                        return res_out
                    else:
                        logger.info(f"[JavOrganizer] 接管上传本地影片到 115: {local_file.name} -> {file_abs}")
                        recovery.PROGRESS[src_path] = "提交视频到 115"
                        prepared = pipeline.during_upload(self, local_file, parsed, meta, dest_name, prepared)
                        uploaded = upload_limit.upload(self, sc.upload_file, dest_dir, local_file, dest_name)
                        if plus:
                            target_item = op.get_item_strict(Path(file_abs))
                            if not (uploaded and target_item and target_item.fileid and
                                    str(uploaded.fileid) == str(target_item.fileid)
                                    and Path(target_item.path) == Path(file_abs)):
                                pipeline.cancel_prepared(prepared)
                                res_out = {"success": False, "reason": "plus_upload_unverified"}
                                return res_out
                        else:
                            target_item = uploaded or sc.get_item(FileItem(storage=self._cloud_storage_name(), path=file_abs))
                    if not target_item or int(getattr(target_item, "size", 0) or 0) != local_file.stat().st_size:
                        pipeline.cancel_prepared(prepared)
                        logger.warning(f"[JavOrganizer] 自动接管失败 ({parsed.number}): 115 上传未返回目标文件 ({file_abs})")
                        res_out = {"success": False, "reason": "upload_failed", "dest": file_abs}
                        return res_out

                prepared = pipeline.collect(prepared)
                if recovery.is_retry(self, local_file):
                    recovery.checkpoint(self, local_file, parsed.number, target_item)
                    proof = recovery.plan(self, local_file, parsed.number)
                    recovery.require(proof, "视频已传，无法保存上传记录")
                    res_out = recovery.resume(self, local_file, parsed, proof, _POST_LOCK, _U115_LOCK, prepared)
                    self._reconcile_mp_transfer_history(local_file, parsed, meta, target_item, dest_dir)
                    return res_out
                recovery.PROGRESS[src_path] = "生成并核验附件"
                if not self._safe_post_process("qB整理", parsed, local_file, target_item, dest_dir,
                                               prepared=prepared, meta=meta):
                    raise recovery.Pending("视频已传，附件或同步未完成，可继续重试")
                self._reconcile_mp_transfer_history(local_file, parsed, meta, target_item, dest_dir)
                res_out = {"success": True, "number": parsed.number, "dest": file_abs, "storage": self._cloud_storage_name()}
                return res_out
        except recovery.Pending as exc:
            res_out = {"success": False, "reason": "resume_pending", "detail": str(exc)}
            return res_out
        except Exception as e:
            logger.error(f"[JavOrganizer] 自动接管整理异常 ({src_path}): {e}", exc_info=True)
            res_out = {"success": False, "error": str(e)}
            return res_out
        finally:
            recovery.PROGRESS.pop(src_path, None)
            if timer and timer.ident is not None:
                timer.cancel()
                timer.join()
            if getattr(self, "_watcher", None):
                try:
                    issue_ops.record_local(self._watcher, local_file, res_out)
                except Exception as exc:
                    logger.warning(f"[JavOrganizer] 本地待处理记录更新失败 ({type(exc).__name__})")
            fail_ts = getattr(self, "_rescue_fail_ts", None)
            if isinstance(fail_ts, dict):
                if res_out.get("success"):
                    fail_ts.pop(src_path, None)
                else:
                    fail_ts[src_path] = time.time()
            with self._rescue_lock:
                self._rescue_inflight.discard(src_path)

    def _reconcile_mp_transfer_history(
        self,
        local_file: Path,
        parsed: ParsedFile,
        meta: JavMetadata,
        target_item: FileItem,
        dest_dir: Optional[FileItem],
        transfer_mode: str = "copy",
    ) -> bool:
        """Replace MP native failed transfer history with the rescued success record."""
        try:
            from app.core.context import MediaInfo
            from app.core.metainfo import MetaInfo
            from app.db.transferhistory_oper import TransferHistoryOper
            from app.schemas import TransferInfo

            oper = TransferHistoryOper()
            existing = oper.get_by_src(str(local_file), storage="local")
            if not existing or bool(getattr(existing, "status", False)):
                return False

            size = local_file.stat().st_size if local_file.exists() else None
            src_item = FileItem(
                storage="local",
                type="file",
                path=str(local_file),
                name=local_file.name,
                basename=local_file.stem,
                extension=local_file.suffix.lstrip("."),
                size=size,
            )
            mp_meta = MetaInfo(title=local_file.name)
            mp_media = MediaInfo()
            mp_media.type = MediaType.MOVIE
            mp_media.media_source = "jav"
            mp_media.media_id = parsed.number
            mp_media.title = f"{parsed.number} {meta.display_title}".strip()
            mp_media.year = meta.year or ""
            mp_media.poster_path = meta.cover_url or ""

            tinfo = TransferInfo(
                success=True,
                fileitem=src_item,
                target_item=target_item,
                target_diritem=dest_dir,
                transfer_type=transfer_mode,
                file_list=[str(local_file)],
                file_list_new=[target_item.path],
            )
            oper.add_success(
                fileitem=src_item,
                mode=transfer_mode,
                meta=mp_meta,
                mediainfo=mp_media,
                transferinfo=tinfo,
                downloader=getattr(existing, "downloader", None),
                download_hash=getattr(existing, "download_hash", None),
            )
            logger.info(f"[JavOrganizer] 已将 MP 原生失败记录同步更新为成功: {parsed.number} -> {target_item.path}")
            return True
        except Exception as e:
            logger.debug(f"[JavOrganizer] 同步更新 MP 原生整理历史失败 ({parsed.number}): {e}")
            return False

    # ------------------------------------------------------------------
    # Post-processing: Subtitles + Artwork/Watermark + NFO + 115 Upload + Local Mirror + Webhook + Emby
    # ------------------------------------------------------------------
    def _safe_post_process(
        self,
        entry_type: str,
        parsed: ParsedFile,
        source_video: Optional[Path],
        target_item: FileItem,
        target_diritem: Optional[FileItem],
        raw_event_data: Optional[Dict[str, Any]] = None,
        *, prepared=None, meta=None,
    ) -> bool:
        if raw_event_data is not None and source_video and entry_type == "qB整理" and not prepared:
            prepared = self._mp_ahead.take(self, source_video, self._enrich_parsed_from_mteam(parsed))
        with _POST_LOCK:
            tracked = entry_type == "qB整理" and source_video and target_item.storage in PROVIDERS
            try:
                if tracked:
                    recovery.checkpoint(self, source_video, parsed.number, target_item)
                completed = self._post_process_item(
                    entry_type=entry_type,
                    parsed=parsed,
                    source_video=source_video,
                    target_item=target_item,
                    target_diritem=target_diritem,
                    raw_event_data=raw_event_data,
                    prepared=prepared,
                    pre_scraped_meta=meta,
                )
                if not completed:
                    raise recovery.Pending("后处理未完成")
                if tracked:
                    recovery.clear(self, source_video)
                    if raw_event_data is not None and getattr(self, "_watcher", None):
                        issue_ops.record_local(self._watcher, source_video, {"success": True})
                return True
            except Exception as e:
                logger.error(f"[JavOrganizer] 后处理异常 ({parsed.number}): {e}", exc_info=True)
                self._add_history(
                    entry_type=entry_type,
                    number=parsed.number,
                    title="",
                    src_path=str(source_video or ""),
                    dest_path=target_item.path,
                    badges=parsed.watermark_badges,
                    subtitle_source="",
                    status="失败",
                    message=str(e),
                    storage=target_item.storage,
                )
                if tracked and raw_event_data is None:
                    if isinstance(e, recovery.Pending):
                        raise
                    if isinstance(e, OSError) and e.errno == 28:
                        raise recovery.Pending("磁盘空间不足，释放空间后可补齐附件") from e
                    raise recovery.Pending("视频已传，后处理失败（" + type(e).__name__ + "）") from e
                if tracked and raw_event_data is not None and getattr(self, "_watcher", None):
                    issue_ops.record_local(self._watcher, source_video, {"reason": "post_failed"})
                return False

    def _apply_sibling_sub_badge(self, parsed: ParsedFile, sibling_subs: Optional[List[Any]]) -> None:
        """Apply Chinese subtitle flag and normalize suffix tokens when sibling subtitle files exist."""
        if any(subtitle_language(x.name) in ("chs", "cht", "dual") for x in sibling_subs or []) and bool(self._config.get("sub_auto_badge", True)) and not parsed.has_chinese_sub:
            parsed.has_chinese_sub = True
            if parsed.suffix_tokens:
                if "U" in parsed.suffix_tokens:
                    parsed.suffix_tokens = ["UC" if t == "U" else t for t in parsed.suffix_tokens]
                elif "C" not in parsed.suffix_tokens and "UC" not in parsed.suffix_tokens:
                    res_idx = next((i for i, t in enumerate(parsed.suffix_tokens) if t in ("4K", "8K")), len(parsed.suffix_tokens))
                    parsed.suffix_tokens.insert(res_idx, "C")

    def _post_process_item(
        self,
        entry_type: str,
        parsed: ParsedFile,
        source_video: Optional[Path],
        target_item: FileItem,
        target_diritem: Optional[FileItem],
        raw_event_data: Optional[Dict[str, Any]] = None,
        cloud_sibling_subs: Optional[List[FileItem]] = None,
        refresh_artwork: bool = True,
        sync_emby: Optional[bool] = None,
        pre_scraped_meta: Optional[JavMetadata] = None,
        replace_existing_115_meta: bool = False,
        src_path_override: str = "",
        pre_sub_res: Optional[SubtitleResult] = None,
        sub_searched: bool = False,
        prepared=None,
        reuse_folder=None,
    ) -> str:
        is_local = target_item.storage == "local"
        storagechain = None if is_local else StorageChain()
        if entry_type != "验证替换":
            parsed = self._enrich_parsed_from_mteam(parsed)
        target_path = PurePosixPath(target_item.path)
        target_folder = str(target_path.parent)
        stem = target_path.stem

        meta = (
            pre_scraped_meta
            if pre_scraped_meta is not None
            else (self._scrape_and_translate(parsed) or JavMetadata(number=parsed.number, title=parsed.number))
        )

        with tempfile.TemporaryDirectory(prefix="javorg_") as tmpdir:
            tmp = Path(tmpdir)
            sub_res: Optional[SubtitleResult] = None

            sub_finder = getattr(self, "_sub_finder", None)
            # 1. Subtitles first (domestic skips online foreign/JAV sub search; reuse prefetched subtitle if ready)
            if prepared and not sub_searched and not cloud_sibling_subs and self._config.get("sub_enabled", True):
                sub_searched, sub_res = pipeline.consume(self, prepared, source_video, parsed, tmp, stem)
            if sub_res:
                if sub_res.language in ("chs", "cht", "dual") and self._config.get("sub_auto_badge", True):
                    parsed.has_chinese_sub = True
            elif pre_sub_res and pre_sub_res.local_path and Path(pre_sub_res.local_path).exists():
                ext = pre_sub_res.ext or Path(pre_sub_res.local_path).suffix.lower() or ".srt"
                lang = pre_sub_res.language or "chs"
                copied_sub = tmp / f"{stem}.{lang}{ext}"
                shutil.copy2(pre_sub_res.local_path, copied_sub)
                sub_res = SubtitleResult(
                    local_path=str(copied_sub),
                    ext=ext,
                    language=lang,
                    source=pre_sub_res.source,
                    translated=pre_sub_res.translated,
                    synced=pre_sub_res.synced,
                )
                if sub_res.language in ("chs", "cht", "dual") and bool(self._config.get("sub_auto_badge", True)):
                    parsed.has_chinese_sub = True
            elif not sub_searched and bool(self._config.get("sub_enabled", True)) and sub_finder and not cloud_sibling_subs:
                expected_duration_sec: Optional[float] = None
                if is_local:
                    probe_target = source_video if (source_video and source_video.exists()) else Path(target_item.path)
                    expected_duration_sec = probe_video_duration_sec(probe_target)
                if not expected_duration_sec and isinstance(raw_event_data, dict):
                    raw_dur = raw_event_data.get("play_long") or raw_event_data.get("duration") or 0
                    try:
                        if float(raw_dur) > 60:
                            expected_duration_sec = float(raw_dur)
                    except Exception:
                        pass
                if not expected_duration_sec and getattr(meta, "runtime", 0):
                    try:
                        if int(meta.runtime) > 0:
                            expected_duration_sec = float(int(meta.runtime) * 60)
                    except Exception:
                        pass

                if parsed.category == "domestic":
                    if source_video:
                        sub_res = sub_finder._from_local_sibling(source_video, tmp, stem, parsed.number)
                else:
                    local_video_for_sub = source_video if (source_video and source_video.exists()) else (Path(target_item.path) if is_local else None)
                    sub_res = sub_finder.find_and_prepare(
                        parsed=parsed,
                        out_dir=tmp,
                        stem=stem,
                        source_video=local_video_for_sub,
                        cid_provider=None if is_local or local_video_for_sub else self._cid_provider(target_item),
                        expected_duration_sec=expected_duration_sec,
                        meta=meta,
                    )
                if sub_res and sub_res.language in ("chs", "cht", "dual") and bool(self._config.get("sub_auto_badge", True)):
                    parsed.has_chinese_sub = True

            # 2. Re-evaluate routing after subtitle discovery; move on local or 115 if needed
            desired_folder, _, _ = build_target_paths(
                parsed=parsed,
                default_root=self._default_target_root(),
                raw_rules=self._routing_rules_text(),
                preserve_suffix=bool(self._config.get("preserve_suffix", True)),
                meta=meta,
                **self._naming_kwargs(),
            )
            if target_folder != desired_folder and entry_type in ("qB整理", "本地整理", "115转存", "手动整理"):
                if is_local and entry_type == "手动整理" and not any(
                    str(self._config.get(k, "") or "").strip()
                    for k in ("routing_rules", "target_115_root", "target_local_root")
                ):
                    desired_folder = target_folder
            if target_folder != desired_folder and entry_type in ("qB整理", "本地整理", "115转存", "手动整理"):
                if is_local:
                    try:
                        old_local_dir = Path(target_folder)
                        new_local_dir = Path(desired_folder)
                        new_local_dir.mkdir(parents=True, exist_ok=True)
                        new_local_file = new_local_dir / target_path.name
                        if new_local_file.exists() or new_local_file.is_symlink():
                            raise FileExistsError(new_local_file)
                        shutil.move(str(Path(target_item.path)), str(new_local_file))
                        target_folder = desired_folder
                        target_item = FileItem(
                            storage="local",
                            type="file",
                            path=str(new_local_file),
                            name=target_path.name,
                            basename=new_local_file.stem,
                            extension=new_local_file.suffix.lstrip("."),
                            size=new_local_file.stat().st_size if new_local_file.exists() else None,
                        )
                        target_diritem = FileItem(
                            storage="local",
                            type="dir",
                            path=desired_folder,
                            name=new_local_dir.name,
                        )
                        logger.info(f"[JavOrganizer] 已跨目录分流到本地: {new_local_file}")
                        if old_local_dir.exists() and str(old_local_dir) != self._default_target_root():
                            try:
                                if not any(old_local_dir.iterdir()):
                                    old_local_dir.rmdir()
                            except Exception:
                                pass
                    except Exception as le:
                        logger.warning(f"[JavOrganizer] 本地跨目录分流失败 ({parsed.number}): {le}")
                elif storagechain is not None:
                    with _U115_LOCK:
                        u115_oper = self._get_cloud_oper(storagechain)
                        old_dir_item = target_diritem
                        new_dir_item = self._ensure_cloud_folder(storagechain, desired_folder)
                        if u115_oper and new_dir_item:
                            if u115_oper.move(target_item, Path(desired_folder), target_path.name):
                                confirmed = storagechain.get_item(FileItem(storage=self._cloud_storage_name(), path=f"{desired_folder}/{target_path.name}"))
                                if not same_cloud_file(target_item, confirmed):
                                    raise RuntimeError("跨目录分流未通过文件 ID 和大小核验")
                                if old_dir_item:
                                    try:
                                        for old_f in (storagechain.list_files(old_dir_item, recursion=False) or []):
                                            if (
                                                old_f.type == "file"
                                                and Path(old_f.name).suffix.lower() in SUB_EXTS
                                                and old_f.name.startswith(stem)
                                            ):
                                                u115_oper.move(old_f, Path(desired_folder), old_f.name)
                                    except Exception:
                                        pass
                                target_folder = desired_folder
                                target_item = confirmed
                                if entry_type == "qB整理":
                                    recovery.checkpoint(self, source_video, parsed.number, target_item)
                                target_diritem = new_dir_item
                                logger.info(f"[JavOrganizer] 已跨目录分流到 115: {desired_folder}/{target_path.name}")
                                if old_dir_item:
                                    try:
                                        if stable_listing(storagechain, old_dir_item) == []:
                                            u115_oper.delete(old_dir_item)
                                    except Exception:
                                        pass

            if not target_diritem and not is_local and storagechain is not None:
                with _U115_LOCK:
                    target_diritem = self._ensure_cloud_folder(storagechain, target_folder)

            # Check if target folder already has scraped metadata from another version of the SAME number
            def _is_same_num_other_meta(fname: str) -> bool:
                other_stem = ""
                if fname.lower().endswith(".nfo") and fname != f"{stem}.nfo":
                    other_stem = fname[:-4]
                else:
                    m_art = re.match(r"^(.+)-(poster|fanart|thumb)\.(jpg|jpeg|png)$", fname, re.I)
                    if m_art and m_art.group(1) != stem:
                        other_stem = m_art.group(1)
                if not other_stem:
                    return False
                p_other = parse_file(other_stem + ".mp4")
                return bool(p_other and p_other.number.upper() == parsed.number.upper())

            dir_files_115: Optional[List[Any]] = None
            has_other_version_meta = False
            if is_local:
                local_target_dir_chk = Path(target_folder)
                if local_target_dir_chk.is_dir():
                    for lf in local_target_dir_chk.iterdir():
                        if lf.is_file() and _is_same_num_other_meta(lf.name):
                            has_other_version_meta = True
                            break
            elif target_diritem and storagechain is not None:
                with _U115_LOCK:
                    dir_files_115 = storagechain.list_files(target_diritem, recursion=False) or []
                for it in dir_files_115:
                    if getattr(it, "type", "") == "file" and _is_same_num_other_meta(str(getattr(it, "name", "") or "")):
                        has_other_version_meta = True
                        break

            use_crack_model = bool(self._config.get("watermark_crack_model", True))
            badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
            generated_files: List[Path] = []
            if has_other_version_meta:
                logger.info(
                    f"[JavOrganizer] 目标目录已存在其他版本的刮削数据，跳过重复生成/上传 NFO 与封面（仅保留当前版本视频与字幕）: {target_folder}"
                )
            else:
                # 3. Artwork + Watermark
                reuse, prior_nfo = replacement_files.reuse(reuse_folder, tmp / "existing", stem, parsed, badges, self)
                have_art = all(stem + ext in reuse for ext in replacement_files.ART)
                art_files = (
                    generate_artwork_files(
                        out_dir=tmp,
                        stem=stem,
                        cover_url=meta.cover_url,
                        poster_url=meta.poster_url,
                        badges=badges,
                        watermark_enabled=bool(self._config.get("watermark_enabled", True)),
                        watermark_style=str(self._config.get("watermark_style", "pill_row") or "pill_row"),
                        watermark_position=str(self._config.get("watermark_position", "top_left") or "top_left"),
                        watermark_thumb=bool(self._config.get("watermark_thumb", True)),
                        watermark_font=str(self._config.get("watermark_font", "pmzd") or "pmzd"),
                        watermark_custom_font=str(self._config.get("watermark_custom_font", "") or "").strip(),
                        proxy=str(self._config.get("proxy", "") or "").strip() or None,
                        use_mp_proxy=bool(self._config.get("use_mp_proxy", True)),
                        sample_urls=list(meta.sample_images or []),
                        download_extrafanart=bool(self._config.get("extrafanart_enabled", False)),
                        extrafanart_max=int(self._config.get("extrafanart_max", 6) or 6),
                    )
                    if refresh_artwork and not have_art
                    else {}
                )
                art_files = {p.name:p for p in art_files.values()}
                art_files.update(reuse)

                # 4. NFO
                nfo_path = (replacement_files.nfo_file(prior_nfo, tmp, stem, meta, parsed)
                            if prior_nfo else write_nfo(tmp, stem=stem, meta=meta, parsed=parsed))

                # Collect all files to upload or copy locally
                generated_files.append(nfo_path)
                generated_files.extend(art_files.values())

            if sub_res and Path(sub_res.local_path).exists():
                generated_files.append(Path(sub_res.local_path))

            if generated_files and is_local:
                local_target_dir = Path(target_folder)
                local_target_dir.mkdir(parents=True, exist_ok=True)
                for gf in generated_files:
                    try:
                        if gf.parent.name == "extrafanart":
                            ef_local = local_target_dir / "extrafanart"
                            ef_local.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(gf, ef_local / gf.name)
                        else:
                            shutil.copy2(gf, local_target_dir / gf.name)
                    except Exception as le:
                        logger.warning(f"[JavOrganizer] 写入本地文件 {gf.name} 失败: {le}")
                logger.info(f"[JavOrganizer] 已写入本地元数据/封面/字幕: {local_target_dir}")
            elif generated_files:
                # 5. Upload to 115 target folder
                upload_failed_files: List[str] = []
                if target_diritem and storagechain is not None:
                    with _U115_LOCK:
                        u115_oper = self._get_cloud_oper(storagechain) if replace_existing_115_meta else None
                        existing_115 = (
                            {
                                it.name: it
                                for it in (
                                    dir_files_115
                                    if dir_files_115 is not None
                                    else (storagechain.list_files(target_diritem, recursion=False) or [])
                                )
                            }
                            if replace_existing_115_meta
                            else {}
                        )
                        raw_up_delay = (self._config or {}).get("cloud115_upload_delay")
                        upload_delay = 0.5 if raw_up_delay is None or raw_up_delay == "" else max(0.0, float(raw_up_delay))
                        ef_diritem = None
                        ef_existing_115: Dict[str, Any] = {}
                        ef_inited = False
                        for idx, gf in enumerate(generated_files):
                            if idx > 0 and upload_delay > 0:
                                if _MANUAL_STOP_EVENT.is_set() and entry_type == "手动整理":
                                    break
                                time.sleep(upload_delay)
                            is_ef = gf.parent.name == "extrafanart"
                            cur_diritem = target_diritem
                            cur_existing = existing_115
                            if is_ef:
                                if not ef_inited:
                                    ef_inited = True
                                    ef_diritem = self._ensure_cloud_folder(storagechain, f"{target_folder.rstrip('/')}/extrafanart")
                                    if ef_diritem and replace_existing_115_meta:
                                        ef_existing_115 = {
                                            it.name: it
                                            for it in (storagechain.list_files(ef_diritem, recursion=False) or [])
                                        }
                                if not ef_diritem:
                                    upload_failed_files.append(gf.name)
                                    continue
                                cur_diritem = ef_diritem
                                cur_existing = ef_existing_115
                            try:
                                if (
                                    replace_existing_115_meta
                                    and gf.name in cur_existing
                                    and cur_existing[gf.name].type == "file"
                                    and not is_video_file(gf.name)
                                    and u115_oper
                                ):
                                    try:
                                        if u115_oper.delete(cur_existing[gf.name]):
                                            time.sleep(1.5)
                                    except Exception:
                                        pass
                                up_res = upload_limit.upload(self, storagechain.upload_file, cur_diritem, gf, gf.name)
                                if not up_res:
                                    upload_failed_files.append(gf.name)
                                    logger.warning(f"[JavOrganizer] 上传 {gf.name} 到 115 失败（返回空，可能受 403 风控拦截），已加入待补传队列: {target_folder}")
                            except Exception as ue:
                                upload_failed_files.append(gf.name)
                                logger.warning(f"[JavOrganizer] 上传 {gf.name} 到 115 失败: {ue}")
                        if upload_failed_files:
                            self._update_pending_115_upload(target_folder, add=True)
                        else:
                            self._update_pending_115_upload(target_folder, add=False)

                if entry_type in ("qB整理", "验证替换") and (not target_diritem or upload_failed_files):
                    raise recovery.Pending("115 附件上传未完成")

                # 6. Local /媒体库 mirror write (for OneSTRM where download_other_files=no)
                if generated_files and bool(self._config.get("mirror_local_media", True)) and is_in_mirror_root(target_folder, self._config):
                    local_mirror_dir = Path(target_folder)
                    try:
                        local_mirror_dir.mkdir(parents=True, exist_ok=True)
                        for gf in generated_files:
                            if gf.parent.name == "extrafanart":
                                ef_mirror = local_mirror_dir / "extrafanart"
                                ef_mirror.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(gf, ef_mirror / gf.name)
                            else:
                                shutil.copy2(gf, local_mirror_dir / gf.name)
                        logger.info(f"[JavOrganizer] 已镜像写入本地元数据/字幕: {local_mirror_dir}")
                    except Exception as me:
                        logger.warning(f"[JavOrganizer] 本地镜像写入失败: {me}")
                        if entry_type == "qB整理":
                            raise recovery.Pending("附件镜像写入失败") from me

        # 7. Re-trigger OneSTRM Webhook (only for 115 items)
        webhook_url = str(self._config.get("webhook_url", "") or "").strip()
        if not is_local and webhook_url:
            self._send_webhook(
                webhook_url,
                target_item,
                target_folder,
                target_diritem=target_diritem,
                source_path=src_path_override or str(source_video or ""),
            )

        # 8. Delayed Emby Refresh + Actor Portrait Sync
        do_emby = bool(self._config.get("emby_refresh_enabled", False)) if sync_emby is None else bool(sync_emby)
        if do_emby:
            raw_delay = self._config.get("emby_refresh_delay", 10)
            delay_sec = max(0, 10 if raw_delay is None or raw_delay == "" else int(raw_delay))
            threading.Timer(delay_sec, self._refresh_emby, args=(target_item, meta.actors, meta)).start()

        sub_src = sub_res.source if sub_res else ("cloud_sibling" if cloud_sibling_subs else "")
        if entry_type == "验证替换":
            return str(target_item.path)  # Record only after STRM and Emby verification.
        self._add_history(
            entry_type=entry_type,
            number=parsed.number,
            title=meta.display_title,
            src_path=src_path_override or str(source_video or ""),
            dest_path=f"{target_folder}/{stem}{parsed.ext}",
            badges=badges,
            subtitle_source=sub_src,
            status="成功",
            storage=target_item.storage,
            message=f"源:{','.join(meta.sources_used or [meta.source])}",
        )
        logger.info(f"[JavOrganizer] 完成整理 [{entry_type}]: {parsed.number} -> {target_folder}/{stem}{parsed.ext}")

        mteam_store = getattr(self, "_mteam_store", None)
        if mteam_store:
            try:
                mteam_store.mark_number_done(parsed.number)
            except Exception:
                pass
            if (
                entry_type in ("qB整理", "本地整理")
                and source_video
                and bool(self._config.get("qb_auto_delete_enabled", True))
                and self._is_in_local_watch(str(source_video))
            ):
                unsafe_symlink = False
                if is_local:
                    dest_p = Path(f"{target_folder}/{stem}{parsed.ext}")
                    try:
                        if dest_p.is_symlink() or str(source_video) == str(dest_p):
                            unsafe_symlink = True
                    except OSError:
                        unsafe_symlink = True
                if not unsafe_symlink:
                    delay_mins = max(1, int(self._config.get("qb_auto_delete_delay", 5) or 5))
                    try:
                        queued = self._queue_verified_source(source_video, parsed.number, target_item, delay_mins)
                    except Exception as exc:
                        queued = False
                        logger.warning(f"[JavOrganizer] 无法核实 qB 来源，已保留文件 ({type(exc).__name__})")

                    if (not queued and entry_type == "qB整理" and not is_local and source_video.is_file()
                            and recovery.expects_cleanup(mteam_store, parsed.number)):
                        raise recovery.Pending("整理完成，qB 来源未核实，保留下载")

        return f"{target_folder}/{stem}{parsed.ext}"

    def _filter_enabled_badges(self, badges: List[str]) -> List[str]:
        allowed_raw = self._config.get("watermark_badges")
        if not allowed_raw:
            return badges
        if isinstance(allowed_raw, str):
            allowed = {x.strip() for x in allowed_raw.split(",") if x.strip()}
        else:
            allowed = set(allowed_raw)
        return [b for b in badges if b in allowed]

    @staticmethod
    def _send_webhook(
        url: str,
        target_item: FileItem,
        target_folder: str,
        target_diritem: Optional[FileItem] = None,
        source_path: str = "",
    ) -> int:
        def _dump_item(item: Optional[FileItem]) -> Dict[str, Any]:
            if item is None:
                return {}
            if hasattr(item, "model_dump"):
                return dict(item.model_dump())
            if hasattr(item, "dict"):
                return dict(item.dict())
            return dict(getattr(item, "__dict__", {}))

        folder_clean = "/" + target_folder.strip("/")
        folder_name = PurePosixPath(folder_clean).name or ""
        dir_id = getattr(target_diritem, "fileid", None) if target_diritem else None

        dir_dict = _dump_item(target_diritem)
        dir_dict.setdefault("storage", target_item.storage)
        dir_dict["storage"] = dir_dict.get("storage") or target_item.storage
        dir_dict["type"] = "dir"
        dir_dict["path"] = folder_clean.rstrip("/") + "/"
        dir_dict["name"] = dir_dict.get("name") or folder_name
        if dir_id is not None:
            dir_dict["fileid"] = dir_id

        item_path_obj = PurePosixPath(target_item.path)
        item_name = target_item.name or item_path_obj.name
        item_stem = item_path_obj.stem
        item_ext = item_path_obj.suffix.lstrip(".")
        item_dict = _dump_item(target_item)
        item_dict["storage"] = item_dict.get("storage") or target_item.storage
        item_dict["type"] = "file"
        item_dict["path"] = target_item.path
        item_dict["name"] = item_name
        item_dict["basename"] = item_dict.get("basename") or item_stem
        item_dict["extension"] = item_dict.get("extension") or item_ext
        item_dict["fileid"] = item_dict.get("fileid") if item_dict.get("fileid") is not None else getattr(target_item, "fileid", None)
        if not item_dict.get("parent_fileid") and dir_id is not None:
            item_dict["parent_fileid"] = dir_id
        item_dict["pickcode"] = item_dict.get("pickcode") if item_dict.get("pickcode") is not None else getattr(target_item, "pickcode", None)
        item_dict["size"] = item_dict.get("size") if item_dict.get("size") is not None else getattr(target_item, "size", None)

        src = source_path or target_item.path
        src_name = PurePosixPath(src).name
        file_size = int(getattr(target_item, "size", 0) or 0)
        fileitem_dict = {
            "storage": "local",
            "type": "file",
            "path": src,
            "name": src_name,
        }

        payload = {
            "type": "transfer.complete",
            "data": {
                "fileitem": fileitem_dict,
                "meta": {
                    "title": item_stem,
                    "org_string": item_name,
                },
                "mediainfo": {
                    "type": "电影",
                    "title": item_stem,
                },
                "transferinfo": {
                    "success": True,
                    "fileitem": fileitem_dict,
                    "target_item": item_dict,
                    "target_diritem": dir_dict,
                    "transfer_type": "copy",
                    "file_count": 1,
                    "file_list": [src],
                    "file_list_new": [target_item.path],
                    "total_size": file_size,
                    "fail_list": [],
                },
            },
        }
        try:
            import urllib.parse as _up
            host = (_up.urlparse(url).hostname or "").lower()
            is_local = host in ("localhost", "127.0.0.1") or host.startswith(("172.", "192.168.", "10."))
            kw = {"proxies": {"http": None, "https": None}} if is_local else {}
            r = requests.post(url, json=payload, timeout=10, **kw)
            resp_snippet = (r.text or "").strip().replace("\n", " ")[:200]
            logger.info(f"[JavOrganizer] 补发 Webhook ({url}) -> HTTP {r.status_code} {resp_snippet}")
            return r.status_code
        except Exception as e:
            logger.warning(f"[JavOrganizer] 补发 Webhook 失败: {e}")
            return 0

    @staticmethod
    def _get_emby_credentials() -> Tuple[str, str]:
        try:
            services = MediaServerHelper().get_services() or {}
            for svc in services.values():
                if not svc:
                    continue
                cfg = getattr(getattr(svc, "config", None), "config", None) or {}
                inst = getattr(svc, "instance", None)
                host = str(cfg.get("host") or getattr(inst, "_host", "") or "").strip().rstrip("/")
                apikey = str(cfg.get("apikey") or getattr(inst, "_apikey", "") or "").strip()
                stype = str(getattr(getattr(svc, "config", None), "type", "") or "").lower()
                if host and apikey and ("emby" in stype or not stype):
                    return host, apikey
        except Exception as e:
            logger.debug(f"[JavOrganizer] 读取 Emby 配置失败: {e}")
        return "", ""

    def _sync_emby_actor_images(self, actors: Optional[List[ActorInfo]]) -> Dict[str, Any]:
        if not actors:
            return {"synced": [], "failed": []}
        host, apikey = self._get_emby_credentials()
        if not host or not apikey:
            return {"synced": [], "failed": [], "reason": "no_emby"}

        import base64 as _b64
        import urllib.parse as _up
        from io import BytesIO

        proxy = str(self._config.get("proxy", "") or "").strip() or None
        use_mp_proxy = bool(self._config.get("use_mp_proxy", True))
        synced: List[str] = []
        failed: List[str] = []

        for actor in actors:
            name = (actor.name or "").strip()
            if not name:
                continue
            url = ""
            if self._scraper and getattr(self._scraper, "gfriends", None):
                url = self._scraper.gfriends.lookup(name)
            url = url or actor.thumb
            if not url:
                continue

            img = download_image(url, proxy=proxy, use_mp_proxy=use_mp_proxy)
            if not img:
                failed.append(name)
                continue
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=92)
            b64_bytes = _b64.b64encode(buf.getvalue())

            person_id = None
            for attempt in range(2):
                try:
                    r = requests.get(
                        f"{host}/emby/Persons/{_up.quote(name)}?api_key={apikey}",
                        timeout=10,
                    )
                    if r.status_code == 200:
                        person_id = r.json().get("Id")
                    if not person_id:
                        r2 = requests.get(
                            f"{host}/emby/Persons?SearchTerm={_up.quote(name)}&api_key={apikey}",
                            timeout=10,
                        )
                        if r2.status_code == 200:
                            for it in (r2.json() or {}).get("Items") or []:
                                if str(it.get("Name") or "").strip() == name:
                                    person_id = it.get("Id")
                                    break
                except Exception:
                    pass
                if person_id:
                    break
                if attempt == 0:
                    time.sleep(3)

            if not person_id:
                failed.append(name)
                continue

            try:
                up_res = requests.post(
                    f"{host}/emby/Items/{person_id}/Images/Primary?api_key={apikey}",
                    headers={"Content-Type": "image/jpeg"},
                    data=b64_bytes,
                    timeout=15,
                )
                if up_res.status_code in (200, 204):
                    synced.append(name)
                    logger.info(f"[JavOrganizer] 已推送高清女优头像到 Emby: {name} (id={person_id})")
                else:
                    failed.append(name)
            except Exception:
                failed.append(name)

        return {"synced": synced, "failed": failed}

    def _refresh_emby(
        self,
        target_item: FileItem,
        actors: Optional[List[ActorInfo]] = None,
        meta: Optional[JavMetadata] = None,
    ) -> None:
        try:
            selected_libs = self._config.get("emby_libraries") or []
            if isinstance(selected_libs, str):
                selected_libs = [x.strip() for x in selected_libs.split(",") if x.strip()]
            services = MediaServerHelper().get_services() or {}
            for name, service in services.items():
                if not service or not service.instance:
                    continue
                inst = service.instance
                if hasattr(inst, "refresh_library_by_items"):
                    items = [
                        RefreshMediaItem(
                            title=target_item.name,
                            year="",
                            type=MediaType.MOVIE,
                            category="",
                            target_path=Path(target_item.path),
                        )
                    ]
                    inst.refresh_library_by_items(items)
                    logger.info(f"[JavOrganizer] 已触发媒体服务器 {name} 局部刷新: {target_item.path}")
                elif hasattr(inst, "refresh_root_library"):
                    inst.refresh_root_library()
                    logger.info(f"[JavOrganizer] 已触发媒体服务器 {name} 根目录刷新")
            if meta:
                self._sync_emby_item_metadata(target_item, meta)
            if actors:
                time.sleep(4)
                self._sync_emby_actor_images(actors)
        except Exception as e:
            logger.warning(f"[JavOrganizer] 刷新 Emby 失败: {e}")

    def _sync_emby_item_metadata(self, target_item: FileItem, meta: JavMetadata) -> None:
        host, apikey = self._get_emby_credentials()
        if not host or not apikey:
            return
        try:
            users = requests.get(f"{host}/emby/Users?api_key={apikey}", timeout=10).json()
            if not users:
                return
            uid = users[0]["Id"]
            import urllib.parse as _up

            search = requests.get(
                f"{host}/emby/Users/{uid}/Items?Recursive=true&SearchTerm={_up.quote(meta.number)}&Fields=Path,Overview&api_key={apikey}",
                timeout=10,
            ).json()
            target_stem = Path(target_item.path).stem
            for it in search.get("Items") or []:
                p = str(it.get("Path") or "")
                if meta.number in p or (target_stem and target_stem in p):
                    item_id = it.get("Id")
                    full = requests.get(f"{host}/emby/Users/{uid}/Items/{item_id}?api_key={apikey}", timeout=10).json()
                    title = meta.display_title
                    full["Name"] = f"{meta.number} {title}" if not title.startswith(meta.number) else title
                    if meta.display_plot:
                        full["Overview"] = meta.display_plot
                    requests.post(f"{host}/emby/Items/{item_id}?api_key={apikey}", json=full, timeout=10)
                    logger.info(f"[JavOrganizer] 已同步 Emby 标题与简介: {meta.number} (id={item_id})")
                    break
        except Exception as e:
            logger.debug(f"[JavOrganizer] 同步 Emby 简介失败: {e}")

    # ------------------------------------------------------------------
    # 115 Transfer Watcher Service
    # ------------------------------------------------------------------
    def _cid_provider(self, item):
        if (not self._config.get("sub_cloud_cid", True)
                or getattr(item, "storage", "") not in PROVIDERS or not getattr(item, "size", None)):
            return None

        def resolve():
            gate = None
            root = Path("/config/embysubrefiner-v2")
            if root.is_dir():
                try:
                    from app.plugins.embysubrefiner.connectors.flow115 import Gate
                except ImportError:
                    if (root / "flow115.json").exists():
                        return ""
                else:
                    gate = Gate(root, {"delay": 2})
            def stream():
                with _U115_LOCK:
                    return stream_url(self, StorageChain(), item, item.storage)
            return stream_cid(item.size, stream, gate)
        return resolve

    def _prepare_cloud115_candidate(
        self,
        video_item: FileItem,
        sibling_subs: List[FileItem],
        parent_dir_item: Optional[FileItem],
    ) -> Tuple[Optional[ParsedFile], Optional[JavMetadata], Optional[Path], Optional[SubtitleResult]]:
        """Read-only per-item prep (parse, scrape/translate, pre-fetch subtitle) safe for worker threads."""
        key = self._watcher.file_key(self._cloud_storage_name(), video_item)
        correction = self._watcher.correction(key)
        parsed = parse_file(correction + Path(video_item.name).suffix) if correction else parse_file(
            video_item.path, extra_context=parent_dir_item.name if parent_dir_item else "")
        if not parsed:
            return None, None, None, None
        replacing = upgrades.enabled(self) and bool(upgrades.library(
            self, parsed.number.upper(), self._cloud_storage_name()))
        if not replacing:
            parsed = self._enrich_parsed_from_mteam(parsed)
        self._apply_sibling_sub_badge(parsed, sibling_subs)

        try:
            meta = self._scrape_and_translate(parsed)
        except SakuraUnavailable:
            parsed.source_error = True
            return parsed, None, None, None
        if not meta or meta.source == "local":
            parsed.source_error = bool(getattr(getattr(self, "_scraper", None), "network_failure", False))
            return parsed, meta, None, None

        pre_tmp: Optional[Path] = None
        pre_sub_res: Optional[SubtitleResult] = None
        sub_finder = getattr(self, "_sub_finder", None)
        if (
            bool(self._config.get("sub_enabled", True))
            and sub_finder
            and not replacing
            and not sibling_subs
            and parsed.category != "domestic"
        ):
            expected_dur: Optional[float] = None
            if getattr(meta, "runtime", 0):
                try:
                    if int(meta.runtime) > 0:
                        expected_dur = float(int(meta.runtime) * 60)
                except Exception:
                    pass
            pre_tmp = Path(tempfile.mkdtemp(prefix="javpre_"))
            try:
                pre_sub_res = sub_finder.find_and_prepare(
                    parsed=parsed,
                    out_dir=pre_tmp,
                    stem=parsed.output_stem,
                    source_video=None,
                    cid_provider=self._cid_provider(video_item),
                    expected_duration_sec=expected_dur,
                    meta=meta,
                )
                if pre_sub_res and pre_sub_res.language in ("chs", "cht", "dual") and bool(self._config.get("sub_auto_badge", True)):
                    parsed.has_chinese_sub = True
            except Exception:
                pass
        return parsed, meta, pre_tmp, pre_sub_res

    def run_cloud115_watch(self, force: bool = False) -> Dict[str, Any]:
        if not self._enabled or not self._watcher:
            return {"skipped": True, "reason": "disabled"}
        scan_lock = getattr(self, "_scan_lock", _GLOBAL_SCAN_LOCK)
        if not scan_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}

        summary: Dict[str, Any] = {"scanned": 0, "processed": 0, "errors": 0, "life_events": 0, "items": [], "cleaned_dirs": []}
        try:
            if self._detect_115_risk_cooldown(None):
                return {**summary, "skipped": True, "reason": "storage_cooldown"}
            cookie = self._resolve_115_cookie()
            if cookie and not force:
                evs = self._watcher.poll_life_events(cookie)
                if getattr(self._watcher, "last_cookie_error", ""):
                    self._notify_115_cookie_expired(self._watcher.last_cookie_error)
                summary["life_events"] = len(evs)
                if (
                    len(evs) == 0
                    and self._watcher.has_life_baseline()
                    and (time.time() - self._last_115_full_scan) < 900
                ):
                    return {**summary, "skipped": True, "reason": "no_life_events"}

            if not _U115_LOCK.acquire(blocking=False):
                return {**summary, "skipped": True, "reason": "u115_busy"}
            try:
                storagechain = StorageChain()
                u115_oper = self._get_cloud_oper(storagechain)
                if not u115_oper:
                    return {**summary, "skipped": True, "reason": "u115_not_configured"}

                min_mb = max(0, int(self._config.get("cloud115_min_size_mb", 50) or 50))
                cloud_storage = self._cloud_storage_name()
                candidates = self._watcher.scan_watch_dirs(
                    storagechain=storagechain,
                    watch_dirs=self._cloud115_watch_dirs(),
                    exclude_dirs=self._cloud115_exclude_dirs(),
                    min_video_size_mb=min_mb,
                    storage_name=cloud_storage,
                )
                cleanable_dirs = list(getattr(self._watcher, "last_cleanable_dirs", []) or [])
                self._last_115_full_scan = time.time()
            finally:
                _U115_LOCK.release()
            summary["scanned"] = len(candidates)
            new_count = self._watcher.count_new(
                self._watcher.file_key(cloud_storage, video) for video, _, _ in candidates
            ) if candidates else 0
            if new_count:
                self._send_plugin_notify(
                    "▶️ JavOrganizer 开始 115 转存任务",
                    f"• 新增待整理影片：{new_count} 部\n• 监控目录：{', '.join(self._cloud115_watch_dirs())}",
                )
            mode = str(self._config.get("cloud115_mode", "move") or "move").lower()
            preserve_suffix = bool(self._config.get("preserve_suffix", True))
            clean_empty = bool(self._config.get("cloud115_clean_empty", True))
            clean_junk = bool(self._config.get("cloud115_clean_junk", True))
            deleted_parent_ids: set[str] = set()

            def _iter_prepared_candidates():
                if len(candidates) <= 1:
                    for c in candidates:
                        try:
                            prep = self._prepare_cloud115_candidate(*c)
                        except Exception:
                            prep = (None, None, None, None)
                        yield c, prep
                    return
                with ThreadPoolExecutor(max_workers=6, thread_name_prefix="javorg_pre") as pool:
                    pending = deque()
                    it = iter(candidates)
                    while len(pending) < 7:
                        try:
                            c = next(it)
                            pending.append((c, pool.submit(self._prepare_cloud115_candidate, *c)))
                        except StopIteration:
                            break
                    while pending:
                        c, fut = pending.popleft()
                        try:
                            nx = next(it)
                            pending.append((nx, pool.submit(self._prepare_cloud115_candidate, *nx)))
                        except StopIteration:
                            pass
                        try:
                            prep = fut.result()
                        except Exception:
                            prep = (None, None, None, None)
                        yield c, prep

            for (video_item, sibling_subs, parent_dir_item), (parsed, meta, pre_tmp, pre_sub_res) in _iter_prepared_candidates():
                try:
                    fkey = self._watcher.file_key(cloud_storage, video_item)
                    if not parsed:
                        self._watcher.report(fkey, video_item.path, "network")
                        summary["errors"] += 1
                        continue
                    if not meta or meta.source == "local":
                        logger.info(f"[JavOrganizer] 115 监控跳过未命中在线源的文件: {video_item.path}")
                        self._watcher.report(fkey, video_item.path, "network" if getattr(parsed, "source_error", False) else "no_meta")
                        continue
                    if self._watcher.is_processed(fkey):
                        continue
                    result = upgrades.accept(self, parsed, Path(video_item.path), _POST_LOCK, _U115_LOCK,
                                             cloud=video_item, key=fkey, meta=meta, siblings=sibling_subs)
                    if result is not None:
                        if not result["success"]:
                            summary["errors"] += 1
                        continue

                    folder_abs, file_abs, _ = build_target_paths(
                        parsed=parsed,
                        default_root=self._default_target_root(),
                        raw_rules=self._routing_rules_text(),
                        preserve_suffix=preserve_suffix,
                        meta=meta,
                        **self._naming_kwargs(),
                    )
                    dest_name = PurePosixPath(file_abs).name
                    dest_stem = PurePosixPath(file_abs).stem
                    moved_file_abs = file_abs

                    with _U115_LOCK:
                        dest_dir_item = self._ensure_cloud_folder(storagechain, folder_abs)
                        if not dest_dir_item:
                            self._watcher.report(fkey, video_item.path, "network")
                            summary["errors"] += 1
                            continue

                        on_exists_115 = self._dest_on_exists_mode()
                        listing = storagechain.list_files(dest_dir_item, recursion=False)
                        if listing is None:
                            self._watcher.report(fkey, video_item.path, "network")
                            summary["errors"] += 1
                            continue
                        dest_existing_115 = {it.name: it for it in listing}
                        conflict_115 = dest_existing_115.get(dest_name) or (
                            dest_existing_115.get(video_item.name) if video_item.name != dest_name else None
                        )
                        if conflict_115 is not None:
                            if on_exists_115 in ("skip", "verified_replace"):
                                logger.info(f"[JavOrganizer] 115 监控目标已存在，跳过 ({parsed.number}): {file_abs}")
                                self._watcher.mark_processed(fkey, video_item.path, conflict_115.path, "skipped_exists")
                                continue
                            if on_exists_115 == "move_dup":
                                moved_dup = self._move_115_dup_to_dir(storagechain, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                if moved_dup:
                                    self._watcher.mark_processed(fkey, video_item.path, moved_dup, "moved_to_dup_dir")
                                else:
                                    self._watcher.report(fkey, video_item.path, "conflict", conflict_115.path)
                                    summary["errors"] += 1
                                continue
                            if on_exists_115 in ("rename_diff_size", "rename"):
                                resolved_115, skip_reason_115, _ = self._resolve_dest_rename_candidate(
                                    dest_name,
                                    self._item_size(video_item),
                                    on_exists_115,
                                    lambda nm, _ex=dest_existing_115: (nm in _ex, self._item_size(_ex.get(nm))),
                                    quality_tag=self._extract_quality_label(video_item.name or video_item.path, parsed),
                                )
                                if not resolved_115:
                                    if on_exists_115 == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                        moved_dup = self._move_115_dup_to_dir(storagechain, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                        if moved_dup:
                                            self._watcher.mark_processed(fkey, video_item.path, moved_dup, "moved_to_dup_dir")
                                        else:
                                            self._watcher.report(fkey, video_item.path, "conflict", conflict_115.path)
                                            summary["errors"] += 1
                                    else:
                                        logger.info(f"[JavOrganizer] 115 监控目标已存在且同体积，跳过 ({parsed.number}): {file_abs}")
                                        self._watcher.mark_processed(fkey, video_item.path, conflict_115.path, skip_reason_115 or "dest_exists_same_size")
                                    continue
                                dest_name = resolved_115
                                dest_stem = PurePosixPath(dest_name).stem
                                moved_file_abs = f"{folder_abs.rstrip('/')}/{dest_name}"
                            elif on_exists_115 == "overwrite":
                                self._watcher.report(fkey, video_item.path, "conflict", conflict_115.path)
                                summary["errors"] += 1
                                continue

                        # Record intent before touching the source, including on crash/reload.
                        self._watcher.report(fkey, video_item.path, "verify", moved_file_abs)
                        move = mode != "copy"
                        transfer = u115_oper.move if move else u115_oper.copy
                        transfer(video_item, Path(folder_abs), dest_name)
                        new_video_item = storagechain.get_item(FileItem(storage=cloud_storage, path=moved_file_abs))
                        if move and not new_video_item and dest_name != video_item.name:
                            fallback = f"{folder_abs}/{video_item.name}"
                            new_video_item = storagechain.get_item(FileItem(storage=cloud_storage, path=fallback))
                            if new_video_item:
                                moved_file_abs = fallback
                                dest_stem = Path(fallback).stem
                        if not same_cloud_file(video_item, new_video_item, move) or new_video_item.path != moved_file_abs:
                            summary["errors"] += 1
                            cd_sec = self._detect_115_risk_cooldown(u115_oper)
                            consecutive_115_err = locals().get("consecutive_115_err", 0) + 1
                            if cd_sec > 0 or consecutive_115_err >= 3:
                                logger.warning(f"[JavOrganizer] 115 转存遇到风控冷却或连续失败 ({cd_sec}s)，本轮监控提前停止")
                                self._notify_115_risk_cooldown("115转存", cd_sec, f"• 停在文件：{video_item.path}")
                                break
                            continue
                        consecutive_115_err = 0

                        # Also move/copy sibling subtitles in 115 folder
                        moved_subs: List[FileItem] = []
                        reserved = set(dest_existing_115)
                        for sub_item in sibling_subs:
                            sub_new_name = subtitle_name(dest_stem, sub_item.name)
                            if sub_new_name in reserved:
                                continue
                            reserved.add(sub_new_name)
                            transfer(sub_item, Path(folder_abs), sub_new_name)
                            sub_dest = storagechain.get_item(FileItem(storage=cloud_storage, path=f"{folder_abs}/{sub_new_name}"))
                            if same_cloud_file(sub_item, sub_dest, move):
                                moved_subs.append(sub_dest)

                    final_file_abs = self._post_process_item(
                        entry_type="115转存",
                        parsed=parsed,
                        source_video=None,
                        target_item=new_video_item,
                        target_diritem=dest_dir_item,
                        cloud_sibling_subs=moved_subs,
                        pre_scraped_meta=meta,
                        pre_sub_res=pre_sub_res,
                        sub_searched=pre_tmp is not None,
                        src_path_override=video_item.path,
                    )
                    if not final_file_abs:
                        summary["errors"] += 1
                        continue
                    self._watcher.mark_processed(fkey, video_item.path, final_file_abs, "done")
                    if len(moved_subs) != len(sibling_subs):
                        self._watcher.report(fkey, video_item.path, "subtitle", final_file_abs)
                        summary["errors"] += 1
                        continue

                    # Retain orphan subtitles and uncertain listings.
                    if mode == "move" and parent_dir_item and (clean_junk or clean_empty):
                        with _U115_LOCK:
                            try:
                                rem = stable_listing(storagechain, parent_dir_item)
                                if clean_empty and is_cleanable_watch_subfolder(
                                    parent_dir_item.name, rem, clean_junk=clean_junk
                                ):
                                    if u115_oper.delete(parent_dir_item):
                                        deleted_parent_ids.add(str(getattr(parent_dir_item, "fileid", "") or parent_dir_item.path))
                                        summary["cleaned_dirs"].append(parent_dir_item.path)
                                        logger.info(
                                            f"[JavOrganizer] 已清理 115 来源目录（空/系统元数据/广告）: {parent_dir_item.path}"
                                        )
                                elif (
                                    clean_junk
                                    and rem
                                    and all(is_disposable_cloud_entry(x, allow_subtitles=False) for x in rem)
                                ):
                                    deleted_names: List[str] = []
                                    for jf in rem:
                                        try:
                                            if u115_oper.delete(jf):
                                                deleted_names.append(jf.name)
                                        except Exception:
                                            pass
                                    if deleted_names:
                                        logger.info(
                                            f"[JavOrganizer] 已清理 115 来源目录垃圾文件 ({len(deleted_names)} 个): "
                                            f"{parent_dir_item.path} -> {', '.join(deleted_names)}"
                                        )
                            except Exception:
                                pass

                    summary["processed"] += 1
                    summary["items"].append({"number": parsed.number, "dest": final_file_abs})
                except Exception as exc:
                    summary["errors"] += 1
                    logger.warning(f"[JavOrganizer] 115 整理未完成，请核实来源及目标 ({type(exc).__name__})")
                finally:
                    if pre_tmp and pre_tmp.exists():
                        shutil.rmtree(pre_tmp, ignore_errors=True)

            # Recheck possible empty and system-only subfolders.
            if mode == "move" and clean_empty and cleanable_dirs:
                for dir_item, _ in cleanable_dirs:
                    dkey = str(getattr(dir_item, "fileid", "") or dir_item.path)
                    if dkey in deleted_parent_ids:
                        continue
                    with _U115_LOCK:
                        try:
                            rem = stable_listing(storagechain, dir_item)
                            if is_cleanable_watch_subfolder(dir_item.name, rem, clean_junk=clean_junk):
                                if u115_oper.delete(dir_item):
                                    deleted_parent_ids.add(dkey)
                                    summary["cleaned_dirs"].append(dir_item.path)
                                    logger.info(
                                        f"[JavOrganizer] 已清理 115 监控残留文件夹 ({len(rem)} 项残留): {dir_item.path}"
                                    )
                                    time.sleep(1.5)
                        except Exception:
                            pass
        finally:
            scan_lock.release()
        if summary.get("processed", 0) > 0 or summary.get("errors", 0) > 0:
            self._send_plugin_notify(
                "✅ JavOrganizer 本轮 115 转存完成",
                f"• 成功入库：{summary.get('processed', 0)} 部\n• 失败：{summary.get('errors', 0)} 部",
            )
        return summary

    # ------------------------------------------------------------------
    # M-Team LTX Batch Downloader & Safe qB Auto-Cleanup
    # ------------------------------------------------------------------
    def _enrich_parsed_from_mteam(self, parsed: ParsedFile) -> ParsedFile:
        mteam_store = getattr(self, "_mteam_store", None)
        if not mteam_store:
            return parsed
        try:
            hint = mteam_store.get_feature_hint_by_number(parsed.number)
        except Exception:
            return parsed
        if not hint:
            return parsed

        changed = False
        hint_model = str(hint.get("crack_model") or ("LTX" if hint.get("is_ltx") else "")).strip()
        if hint_model and not parsed.crack_model:
            parsed.crack_model = hint_model
            parsed.is_ltx = hint_model == "LTX"
            parsed.is_cracked = True
            parsed.is_uncensored = False
            changed = True
        elif hint.get("is_ltx") and not parsed.is_ltx:
            parsed.is_ltx = True
            parsed.crack_model = parsed.crack_model or "LTX"
            parsed.is_cracked = True
            parsed.is_uncensored = False
            changed = True
        elif hint.get("is_cracked") and not parsed.is_cracked:
            parsed.is_cracked = True
            parsed.is_uncensored = False
            changed = True
        if hint.get("has_chinese_sub") and not parsed.has_chinese_sub:
            parsed.has_chinese_sub = True
            changed = True

        if changed and not parsed.is_leak:
            tokens: List[str] = []
            if parsed.is_ltx:
                tokens.append("LTX")
            elif parsed.is_cracked and parsed.has_chinese_sub:
                tokens.append("UC")
            elif parsed.is_cracked:
                tokens.append("U")
            if parsed.has_chinese_sub and "UC" not in tokens:
                tokens.append("C")
            if parsed.is_8k:
                tokens.append("8K")
            elif parsed.is_4k:
                tokens.append("4K")
            parsed.suffix_tokens = tokens
        return parsed

    @staticmethod
    def _get_mteam_site_config() -> Tuple[str, str, bool]:
        try:
            sites = SiteOper().list() or []
            for s in sites:
                dom = str(getattr(s, "domain", "") or "").lower()
                key = str(getattr(s, "apikey", "") or "").strip()
                if "m-team" in dom and key and bool(getattr(s, "is_active", True)):
                    return key, dom, bool(getattr(s, "proxy", False))
        except Exception as e:
            logger.warning(f"[JavOrganizer] 读取站点配置失败: {e}")
        return "", "m-team.cc", False

    @staticmethod
    def _fetch_qb_downloader_options() -> List[Dict[str, str]]:
        """Return enabled qBittorrent downloaders from MoviePilot ordered with default first."""
        try:
            cfgs = DownloaderHelper().get_configs() or {}
            items = [
                (name, cfg)
                for name, cfg in cfgs.items()
                if getattr(cfg, "type", None) == "qbittorrent"
            ]
            items.sort(key=lambda pair: (not bool(getattr(pair[1], "default", False)), pair[0]))
            return [
                {
                    "title": f"{name}（默认）" if bool(getattr(cfg, "default", False)) else name,
                    "value": name,
                }
                for name, cfg in items
            ]
        except Exception as e:
            logger.debug(f"[JavOrganizer] 读取 qBittorrent 下载器列表失败: {e}")
            return []

    def _selected_qb_names(self) -> List[str]:
        """Parse configured qBittorrent downloader names in order without duplicates."""
        raw = (self._config or {}).get("qb_downloaders")
        if not raw:
            return []
        if isinstance(raw, str):
            parts = [p.strip() for p in raw.split(",") if p.strip()]
        elif isinstance(raw, (list, tuple, set)):
            parts = [str(p).strip() for p in raw if str(p).strip()]
        else:
            parts = [str(raw).strip()] if str(raw).strip() else []
        seen: set[str] = set()
        out: List[str] = []
        for p in parts:
            if p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def _get_qb_services(self, *, allow_fallback_all: bool = False) -> List[Tuple[str, Any]]:
        """Resolve active qBittorrent instances respecting explicit selection or MP default flag."""
        try:
            services = DownloaderHelper().get_services(type_filter="qbittorrent") or {}
            valid: Dict[str, Any] = {
                name: svc
                for name, svc in services.items()
                if svc and getattr(svc, "instance", None) is not None
            }
            if not valid:
                return []

            selected = self._selected_qb_names()
            if selected:
                picked = [(name, valid[name].instance) for name in selected if name in valid]
                if not picked:
                    logger.warning(f"[JavOrganizer] 已配置的 qBittorrent 下载器均不可用或未启用: {selected}")
                    return []
                return picked

            defaults = sorted(
                [
                    (name, svc.instance)
                    for name, svc in valid.items()
                    if bool(getattr(getattr(svc, "config", None), "default", False))
                ],
                key=lambda pair: pair[0],
            )
            if defaults:
                primary = defaults
            elif "qb" in valid:
                primary = [("qb", valid["qb"].instance)]
            else:
                first_name = next(iter(valid))
                primary = [(first_name, valid[first_name].instance)]

            if not allow_fallback_all:
                return primary

            seen = {name for name, _ in primary}
            extras = [(name, svc.instance) for name, svc in valid.items() if name not in seen]
            return primary + extras
        except Exception as e:
            logger.warning(f"[JavOrganizer] 获取 qBittorrent 实例失败: {e}")
            return []

    def _get_qb_instance(self):
        svcs = self._get_qb_services()
        return svcs[0][1] if svcs else None

    def check_queue(self):
        upload_limit.recover(self)
        guard.check(self)
        if self._enabled and getattr(self, "_watcher", None) and getattr(self, "_mteam_store", None):
            issue_ops.resume_stream(self)

    def run_ltx(self):
        if not upgrades.enabled(self) or not self._ltx_lock.acquire(False):
            return
        try:
            upgrades.process(self, _U115_LOCK, _POST_LOCK)
        finally:
            self._ltx_lock.release()

    def _done_numbers_from_history(self) -> set[str]:
        try:
            with connect_db(self._history_db) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT number FROM organize_history WHERE status = '成功'"
                ).fetchall()
            return {str(r[0]).upper() for r in rows if r and r[0]}
        except Exception:
            return set()

    def run_mteam_batch(
        self,
        dry_run: bool = False,
        override_limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not self._enabled and not dry_run:
            return {"skipped": True, "reason": "disabled"}
        if not self._mteam_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}

        try:
            if not self._mteam_store:
                if dry_run:
                    return {"success": False, "error": "馒头记录库未就绪"}
                self._mteam_store = MTeamStore(self._data_dir / "mteam.db")

            cooldown = json.loads(self._mteam_store.get_state("cooldown", "{}"))
            if cooldown.get("until", 0) > time.time():
                return {"skipped": True, "rate_limited": True, "next_retry": cooldown["until"],
                        "reason": "馒头请求过于频繁，等待冷却"}
            apikey, domain, site_use_proxy = self._get_mteam_site_config()
            if not apikey:
                return {"success": False, "error": "未在 MoviePilot 站点中配置有效的馒头 (m-team) API Key"}

            qb_services = self._get_qb_services()
            if not qb_services and not dry_run:
                return {"success": False, "error": "未找到可用的 qBittorrent 下载器（请检查插件「qB 入库」中的下载器设置）"}

            cfg = self._config
            keyword = str(cfg.get("mteam_keyword", "LTX") or "LTX").strip()
            only_free = bool(cfg.get("mteam_only_free", True))
            only_chinese = bool(cfg.get("mteam_only_chinese", False))
            max_active = max(1, int(cfg.get("mteam_max_active", 5) or 5))
            batch_limit = (
                max(1, int(override_limit))
                if override_limit is not None
                else max(1, int(cfg.get("mteam_batch_limit", 5) or 5))
            )
            min_seeders = max(0, int(cfg.get("mteam_min_seeders", 2) or 0))
            max_size_gb = float(cfg.get("mteam_max_size_gb", 15) or 0)
            min_free_gb = float(cfg.get("mteam_min_free_gb", 100) or 0)
            max_pages = max(1, min(50, int(cfg.get("mteam_max_pages", 20) or 20)))
            watch_dirs = self._watch_local_dirs()
            download_dir = (watch_dirs[0] if watch_dirs else "/pt/小姐姐") + "/"

            disk_path = download_dir
            while not Path(disk_path).exists() and Path(disk_path).parent != Path(disk_path):
                disk_path = str(Path(disk_path).parent)
            if disk_path == "/" and min_free_gb > 0:
                return {"success": False, "error": "未找到下载卷，暂停推种"}
            du = shutil.disk_usage(disk_path)
            free_gb = round(du.free / (1024 ** 3), 1)

            if not dry_run and min_free_gb > 0 and du.free < min_free_gb * guard.GIB:
                return {
                    "success": True,
                    "skipped": True,
                    "reason": f"磁盘剩余空间 {free_gb}GB 低于保护阈值 {min_free_gb}GB，暂停推种",
                    "disk_free_gb": free_gb,
                }

            previous = {}
            reserved = 0
            queue_ok = bool(qb_services)
            active_qb = 0
            qb_numbers: set[str] = set()
            active_per_qb: Dict[str, int] = {name: 0 for name, _ in qb_services}
            total_per_qb: Dict[str, int] = {name: 0 for name, _ in qb_services}
            for qb_name, qb_inst in qb_services:
                try:
                    all_torrents, failed = qb_inst.get_torrents()
                    if failed or all_torrents is None:
                        queue_ok = False
                        continue
                    torrents_list = list(all_torrents or [])
                    previous[qb_name] = {str(getattr(t, "hash", "")).lower() for t in torrents_list}
                    total_per_qb[qb_name] = len(torrents_list)
                    for t in torrents_list:
                        reserved += guard.remaining(t)
                        t_name = str(getattr(t, "name", "") or "")
                        p_t = parse_file(t_name + ".mp4")
                        if p_t:
                            qb_numbers.add(p_t.number.upper())
                        t_tags = str(getattr(t, "tags", "") or "")
                        if ("LTX破解" in t_tags or "JavOrganizer" in t_tags) and float(getattr(t, "progress", 0) or 0) < 1:
                            active_qb += 1
                            active_per_qb[qb_name] = active_per_qb.get(qb_name, 0) + 1
                except Exception as qe:
                    queue_ok = False
                    logger.warning(f"[JavOrganizer] 读取 qB [{qb_name}] 队列失败: {qe}")

            if not queue_ok:
                return {"success": False, "error": "无法核对完整 qB 队列，暂不推种"}
            available = guard.budget(disk_path, min_free_gb, reserved)
            if not dry_run and available <= 0:
                return {"success": True, "skipped": True, "reason": "预扣 qB 未完成下载后空间不足，暂停推种"}
            allowed_slots = max(0, min(batch_limit, max_active - active_qb))
            if not dry_run and allowed_slots <= 0:
                return {
                    "success": True,
                    "skipped": True,
                    "reason": f"qB 中已有 {active_qb} 个 JavOrganizer 任务下载中（上限 {max_active}），等待完成后再拉取",
                    "disk_free_gb": free_gb,
                    "active_qb": active_qb,
                    "allowed_slots": 0,
                }

            proxies = _resolve_proxy(
                str(cfg.get("proxy", "") or "").strip() or None,
                bool(cfg.get("use_mp_proxy", True)),
            ) if site_use_proxy else None

            replacing = upgrades.enabled(self) or dry_run
            try:
                library = upgrades.library(self) if replacing else {}
                mapping = upgrades.rules(self) if library else {}
            except upgrades.Review as error:
                return {"success": False, "error": str(error)}
            done_numbers = self._done_numbers_from_history()
            ledger = upgrades.ledger(self._mteam_store)
            with connect_db(self._mteam_store.db_path) as conn:
                current = {k[6:] for k, in conn.execute("SELECT key FROM mteam_state WHERE key LIKE 'mt240:%'")}
            seen_hashes = self._mteam_store.seen_hashes().union(*previous.values())
            examples = []
            seen_batch: set[str] = set()
            items_out: List[Dict[str, Any]] = []
            skipped = {"not_free": 0, "no_number": 0, "seeders": 0, "size": 0, "no_sub": 0, "dup": 0, "space": 0, "review": 0, "handled": 0}
            scanned_pages = 0
            target_count = batch_limit if dry_run else allowed_slots

            cursor_key = f"next_page:{keyword.lower()}"
            try:
                saved_page = max(1, int(self._mteam_store.get_state(cursor_key, "1") or "1"))
            except (TypeError, ValueError):
                saved_page = 1
            if saved_page > max_pages:
                saved_page = 1

            pages_to_scan = [1] + (
                list(range(saved_page, max_pages + 1)) if saved_page > 1 else list(range(2, max_pages + 1))
            )
            max_pages_per_run = 3 if dry_run else 5
            if cooldown.get("count") and cooldown.get("page") == saved_page and saved_page > 1:
                pages_to_scan = pages_to_scan[1:]
            pages_to_scan = pages_to_scan[:max_pages_per_run]

            page_delay = max(0.0, float(getattr(self, "_mteam_page_delay", 2.5)))
            rate_limited = False
            rate_limit_msg = ""
            last_page = 1
            last_total_pages = 1

            for idx_p, page in enumerate(pages_to_scan):
                if idx_p > 0 and page_delay > 0:
                    time.sleep(page_delay)
                try:
                    rows, total_pages = MTeamClient.search_adult(
                        apikey=apikey,
                        domain=domain,
                        keyword=keyword,
                        page_number=page,
                        page_size=100,
                        proxies=proxies,
                    )
                except MTeamRateLimitError as rle:
                    rate_limited = True
                    rate_limit_msg = str(rle)
                    count = min(3, int(cooldown.get("count", 0)) + 1)
                    delay = max(900 * 2 ** (count - 1), getattr(rle, "retry_after", 0))
                    if not dry_run:
                        self._mteam_store.set_state("cooldown", json.dumps({"count": count, "page": page,
                                                                         "until": int(time.time()) + delay}))
                    logger.warning(
                        f"[JavOrganizer] 馒头搜索触发限流 (第 {page} 页): {rle}，保留页码断点 ({page if page > 1 else saved_page}) 待下轮继续"
                    )
                    if not dry_run and page > 1:
                        saved_page = page
                        self._mteam_store.set_state(cursor_key, str(page))
                    break

                scanned_pages += 1
                last_page = page
                if total_pages > 0:
                    last_total_pages = total_pages
                if not rows:
                    break

                for item in rows:
                    if len(items_out) >= target_count:
                        break
                    if only_free and not is_torrent_free(item):
                        skipped["not_free"] += 1
                        continue
                    tid = str(item.get("id") or "")
                    name = str(item.get("name") or "")
                    parsed = parse_file(name + ".mp4")
                    if not parsed:
                        skipped["no_number"] += 1
                        continue
                    num = parsed.number.upper()
                    status_obj = item.get("status") or {}
                    seeders = int(status_obj.get("seeders") or 0)
                    if seeders < min_seeders:
                        skipped["seeders"] += 1
                        continue
                    size_bytes = int(item.get("size") or 0)
                    size_gb = round(size_bytes / (1024 ** 3), 2)
                    if max_size_gb > 0 and size_gb > max_size_gb:
                        skipped["size"] += 1
                        continue

                    feat = detect_mteam_features(item)
                    if only_chinese and not feat["has_chinese_sub"]:
                        skipped["no_sub"] += 1
                        continue

                    old = library.get(num, [])
                    upgrade = bool(old)
                    reason = ""
                    advertised = {str(item[k]).lower() for k in ("infoHash", "info_hash", "hash") if item.get(k)}
                    if not tid or num in seen_batch or num in qb_numbers or advertised & seen_hashes:
                        reason = "dup"
                    elif num in ledger or num in current:
                        reason = "handled"
                    elif upgrade:
                        if ((not cfg.get("mteam_enabled") and not dry_run) or parsed.part_suffix
                                or not tid.isascii() or not tid.isdigit() or not upgrades.eligible(old)):
                            reason = "review"
                        elif self._mteam_store.pending(tid, num):
                            reason = "dup"
                    elif num in done_numbers or self._mteam_store.is_already_pushed(tid, num):
                        reason = "dup"
                    if not reason and (size_bytes <= 0 or size_bytes > min(
                            available, guard.budget(disk_path, min_free_gb, reserved))):
                        reason = "space"
                    if reason:
                        skipped[reason] += 1
                        if dry_run and len(examples) < 30:
                            examples.append({"number": num, "reason": reason})
                        continue
                    seen_batch.add(num)
                    available -= size_bytes

                    entry = {
                        "id": tid,
                        "action": "upgrade" if upgrade else "add",
                        "old": [str(x) for x in old] if upgrade else [],
                        "destination": str(mapping[old[0].parent]) if upgrade else "",
                        "number": num,
                        "name": name[:80],
                        "size_gb": size_gb,
                        "seeders": seeders,
                        "is_ltx": feat["is_ltx"],
                        "has_chinese_sub": feat["has_chinese_sub"],
                        "labels": item.get("labelsNew") or [],
                    }
                    if dry_run:
                        items_out.append(entry)
                        continue

                    torrent_bytes = MTeamClient.fetch_torrent_bytes(
                        apikey=apikey,
                        domain=domain,
                        torrent_id=tid,
                        proxies=proxies,
                    )
                    if not torrent_bytes:
                        logger.warning(f"[JavOrganizer] 获取馒头种子文件失败: {num} (id={tid})")
                        continue

                    identities = torrent_hashes(torrent_bytes)
                    if not identities:
                        skipped["review"] += 1
                        continue
                    if identities & seen_hashes or self._mteam_store.pending(tid, num):
                        skipped["dup"] += 1
                        continue
                    target_name, target_qb = min(
                        qb_services,
                        key=lambda pair: (active_per_qb.get(pair[0], 0), total_per_qb.get(pair[0], 0)),
                    )
                    mp_tag = str(getattr(settings, "TORRENT_TAG", "") or "MOVIEPILOT").strip()
                    tags = list(dict.fromkeys([t for t in (mp_tag, "JavOrganizer", "LTX" if feat["is_ltx"] else "") if t]))
                    if not self._enabled or self._config is not cfg:
                        return {"success": False, "error": "设置已变化，停止本轮推种"}
                    if guard.budget(disk_path, min_free_gb, reserved) < size_bytes:
                        skipped["space"] += 1
                        continue
                    target_dir = download_dir
                    if upgrade:
                        target_dir = download_dir + ".jo-ltx/" + tid + "/"
                        tags = ["JavOrganizer"] + (["LTX"] if feat["is_ltx"] else [])
                        with self._ltx_lock:
                            if not upgrades.enabled(self) or num in upgrades.ledger(self._mteam_store):
                                skipped["handled"] += 1
                                continue
                            upgrades.save(self._mteam_store, num, dict(
                                phase="submitted", tid=tid, downloader=target_name, old=entry["old"],
                                token=secrets.token_hex(8), hashes=sorted(identities),
                                origin="馒头", storage=self._target_storage(), is_ltx=feat["is_ltx"],
                                root=target_dir, destination=entry["destination"], number=num, at=time.time()))
                    try:
                        ok, added = target_qb.add_torrent(
                            content=torrent_bytes,
                            is_paused=False,
                            download_dir=target_dir,
                            tag=tags,
                        )
                    except Exception:
                        ok, added = False, None
                    if not ok:
                        if upgrade:
                            with self._ltx_lock, connect_db(self._mteam_store.db_path) as conn:
                                conn.execute("DELETE FROM mteam_state WHERE key=?", ("ltx:" + num,))
                        continue
                    if ok:
                        seen_hashes.update(identities)
                        for identity in identities:
                            self._mteam_store.set_state("infohash:" + identity, tid)
                        reserved += size_bytes
                        if not upgrade and feat["is_ltx"]:
                            self._mteam_store.set_state("mt240:" + num, tid)
                        active_per_qb[target_name] = active_per_qb.get(target_name, 0) + 1
                        total_per_qb[target_name] = total_per_qb.get(target_name, 0) + 1
                        entry["downloader"] = target_name
                        # Only independently acknowledged new hashes may own a cleanup.
                        if isinstance(added, (list, tuple)) and len(added) == 1 and target_name in previous:
                            tid_hash = str(added[0]).lower()
                            if tid_hash in identities and tid_hash not in previous[target_name]:
                                self._mteam_store.set_state(f"owner:{target_name}:{tid_hash}", num)
                        self._mteam_store.record_pushed(
                            torrent_id=tid,
                            number=num,
                            name=name,
                            small_descr=str(item.get("smallDescr") or ""),
                            labels=[str(x) for x in (item.get("labelsNew") or [])],
                            size_bytes=size_bytes,
                            is_ltx=feat["is_ltx"],
                            crack_model=str(feat.get("crack_model") or ""),
                            is_cracked=feat["is_cracked"],
                            has_chinese_sub=feat["has_chinese_sub"],
                            status="pushed",
                        )
                        items_out.append(entry)
                        logger.info(
                            f"[JavOrganizer] 已推送馒头种子到 qB [{target_name}]: {num} ({size_gb}GB, seeders={seeders}, LTX={feat['is_ltx']}, 中字={feat['has_chinese_sub']})"
                        )
                        time.sleep(1.5)

                if len(items_out) >= target_count or page >= last_total_pages:
                    break

            next_page = saved_page
            if not dry_run and not rate_limited and scanned_pages > 0:
                self._mteam_store.set_state("cooldown", "{}")
                if last_page >= last_total_pages or last_page >= max_pages:
                    next_page = 1
                elif len(items_out) >= target_count:
                    next_page = last_page if last_page > 1 else saved_page
                else:
                    next_page = last_page + 1 if last_page < min(max_pages, last_total_pages) else 1
                self._mteam_store.set_state(cursor_key, str(next_page))

            out_res: Dict[str, Any] = {
                "success": True,
                "dry_run": dry_run,
                "disk_free_gb": free_gb,
                "reserved_gb": round(reserved / guard.GIB, 1),
                "minimum_gb": min_free_gb,
                "active_qb": active_qb,
                "allowed_slots": allowed_slots,
                "scanned_pages": scanned_pages,
                "next_page": next_page,
                "rate_limited": rate_limited,
                "pushed": len(items_out) if not dry_run else 0,
                "candidates": len(items_out),
                "skipped": skipped,
                "items": items_out,
                "examples": examples,
                "replacement_enabled": upgrades.enabled(self),
                "add": sum(i["action"] == "add" for i in items_out),
                "upgrade": sum(i["action"] == "upgrade" for i in items_out),
            }
            if rate_limit_msg:
                out_res["rate_limit_message"] = rate_limit_msg
            return out_res
        finally:
            self._mteam_lock.release()

    @staticmethod
    def _source_stat(path):
        st = path.stat()
        return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"

    def _queue_verified_source(self, source, number, dest, delay, *, retry=False):
        source = Path(source)
        if not source.is_file() or source.is_symlink():
            return
        candidates = []
        for name, qb in self._get_qb_services(allow_fallback_all=not bool(self._selected_qb_names())):
            torrents, failed = qb.get_torrents()
            if failed or torrents is None:
                return False if retry else None
            for t in torrents:
                if "JavOrganizer" not in str(getattr(t, "tags", "")):
                    continue
                h = str(t.hash).lower()
                owner = self._mteam_store.get_state(f"owner:{name}:{h}")
                if not owner:
                    continue
                if source in qb_manifest(qb, t, self._watch_local_dirs()):
                    if retry and owner.upper() != number.upper():
                        return False
                    candidates.append((name, h))
        if len(candidates) != 1:
            logger.info("[JavOrganizer] qB 来源无法唯一核实，保留种子和文件")
            return False if candidates else None
        name, h = candidates[0]
        self._mteam_store.enqueue_cleanup(number, str(source), delay, h, name, str(dest.path),
                                           dest.storage, str(dest.fileid or ""), self._source_stat(source))
        return True

    def _receipt_valid(self, row, size):
        source, dest = Path(row["source_path"]), Path(row["target"])
        if self._source_stat(source) != row["source_stat"] or not dest.is_absolute():
            return False
        if row["storage"] == "local":
            return (dest.is_file() and dest.resolve() == dest and not self._is_in_local_watch(str(dest))
                    and dest.stat().st_size == size)
        with _U115_LOCK:
            item = StorageChain().get_item(FileItem(storage=row["storage"], path=str(dest)))
        return bool(item and row["target_id"] and str(item.fileid) == row["target_id"]
                    and item.type == "file" and int(item.size or 0) == size)

    def run_qb_cleanup(self) -> Dict[str, Any]:
        if not self._enabled or not self._mteam_store or not self._config.get("qb_auto_delete_enabled", True):
            return {"skipped": True, "reason": "disabled"}
        if not self._cleanup_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}
        try:
            store = self._mteam_store
            groups = {}
            rows = store.list_due_cleanups()
            deleted = held = 0
            for row in rows:
                key = (row["downloader"], row["torrent_hash"])
                if not all(key) or not store.get_state(f"owner:{key[0]}:{key[1]}"):
                    store.mark_cleanup(row["id"], "review")
                    held += 1
                    continue
                groups.setdefault(key, []).append(row)
            services = dict(self._get_qb_services(allow_fallback_all=not bool(self._selected_qb_names()))) if groups else {}
            for (name, h), receipts in groups.items():
                try:
                    qb = services[name]
                    torrents, failed = qb.get_torrents(ids=[h])
                    if failed:
                        held += 1
                        continue
                    matches = [t for t in torrents or [] if str(t.hash).lower() == h]
                    files = qb_manifest(qb, matches[0], self._watch_local_dirs()) if len(matches) == 1 else {}
                    original = files
                    if files:
                        files = cleanup_files(files, matches[0])
                    by_path = {Path(r["source_path"]): r for r in receipts}
                    targets = {(r["storage"], r["target"]) for r in receipts}
                    if not files or len(targets) != len(files) or set(files) != set(by_path) or not all(
                        self._receipt_valid(by_path[path], size) for path, size in files.items()
                    ):
                        held += 1
                        if time.time() - max(r["delete_after"] for r in receipts) > 86400:
                            for row in receipts:
                                store.mark_cleanup(row["id"], "review")
                        continue
                    if any(".jo-ltx" in path.parts for path in files) and not (
                            self._config.get("mteam_enabled") and upgrades.enabled(self)):
                        held += 1
                        continue
                    # Re-read the manifest after cloud checks, which may take several minutes.
                    current = qb_manifest(qb, matches[0], self._watch_local_dirs())
                    if cleanup_files(current, matches[0]) != files or current != original:
                        held += 1
                        continue
                    if self._enabled and self._config.get("qb_auto_delete_enabled", True) and qb.delete_torrents(delete_file=True, ids=[h]):
                        store.set_state(f"owner:{name}:{h}", "")
                        for row in receipts:
                            store.mark_cleanup(row["id"], "deleted")
                        deleted += 1
                except Exception as exc:
                    logger.warning(f"[JavOrganizer] qB 核实失败，已保留 ({type(exc).__name__})")
                    held += 1
            return {"success": True, "checked": len(rows), "deleted": deleted, "held": held}
        finally:
            self._cleanup_lock.release()

    # ------------------------------------------------------------------
    # REST API endpoints
    # ------------------------------------------------------------------
    def api_test_scrape(self, number: str = "START-663", translate: bool = True):
        parsed = parse_file(f"{number}.mp4")
        if not parsed:
            return {"success": False, "message": f"未识别到合法番号: {number}"}
        if not self._scraper:
            self.init_plugin(self._config)
        meta = self._scrape_and_translate(parsed, force_refresh=False)
        folder_abs, file_abs, _ = build_target_paths(
            parsed=parsed,
            default_root=self._default_target_root(),
            raw_rules=self._routing_rules_text(),
            preserve_suffix=bool(self._config.get("preserve_suffix", True)),
            meta=meta,
            **self._naming_kwargs(),
        )
        return {
            "success": True,
            "parsed": parsed.to_dict(),
            "target_folder": folder_abs,
            "target_file": file_abs,
            "metadata": meta.to_dict() if meta else None,
        }

    def run_local_watch(self) -> Dict[str, Any]:
        """Scan local watch directories and organize unsettled/undone JAV videos to local or 115 storage."""
        if not self._enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)
        if not self._local_scan_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}

        summary: Dict[str, Any] = {"success": True, "scanned": 0, "processed": 0, "failed": 0, "items": []}
        try:
            done_nums = self._auto_skip_numbers()
            candidates: List[Path] = []
            for wdir in self._watch_local_dirs():
                root = Path(wdir)
                if not root.exists():
                    continue
                for f in sorted(root.rglob("*")):
                    if ".jo-ltx" in f.parts or not f.is_file() or not is_video_file(f) or bonus_main(f) or not self._is_file_settled(f):
                        continue
                    parsed = parse_file(f)
                    if not parsed or parsed.number.upper() in done_nums:
                        continue
                    candidates.append(f)

            summary["scanned"] = len(candidates)
            if candidates:
                self._send_plugin_notify(
                    "▶️ JavOrganizer 开始本地监控整理任务",
                    f"• 扫描到待整理影片：{len(candidates)} 部\n• 本地监控目录：{', '.join(self._watch_local_dirs())}",
                )
            item_delay = max(0.0, float((self._config or {}).get("local_watch_item_delay", 0) or 0))
            for idx, fp in enumerate(candidates):
                if not self._enabled:
                    break
                if idx > 0 and item_delay > 0:
                    time.sleep(item_delay)
                sp = str(fp)
                with self._rescue_lock:
                    if sp in self._rescue_inflight:
                        continue
                    self._rescue_inflight.add(sp)
                res = self._direct_transfer_local_file(fp)
                if res.get("success"):
                    summary["processed"] += 1
                    summary["items"].append({"number": res.get("number"), "dest": res.get("dest"), "mode": res.get("mode")})
                else:
                    summary["failed"] += 1
            return summary
        finally:
            self._local_scan_lock.release()

    def run_stranded_rescue(
        self,
        min_age_sec: float = 600.0,
        retry_cooldown_sec: float = 1800.0,
        max_per_run: int = 5,
    ) -> Dict[str, Any]:
        """Periodically rescue aged, unorganized finished videos in qB/local watch directories."""
        if not self._enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)
        lock = getattr(self, "_stranded_rescue_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._stranded_rescue_lock = lock
        if not lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}

        summary: Dict[str, Any] = {"success": True, "scanned": 0, "processed": 0, "failed": 0, "items": []}
        try:
            done_nums = self._auto_skip_numbers()
            fail_ts = getattr(self, "_rescue_fail_ts", None)
            if not isinstance(fail_ts, dict):
                fail_ts = {}
                self._rescue_fail_ts = fail_ts

            now = time.time()
            candidates: List[Path] = []
            for wdir in self._watch_local_dirs():
                root = Path(wdir)
                if not root.exists():
                    continue
                for f in sorted(root.rglob("*")):
                    if ".jo-ltx" in f.parts or not f.is_file() or not is_video_file(f) or bonus_main(f) or not self._is_file_settled(f, min_age_sec=min_age_sec):
                        continue
                    parsed = parse_file(f)
                    if not parsed or parsed.number.upper() in done_nums:
                        continue
                    sp = str(f)
                    if now - float(fail_ts.get(sp, 0.0)) < retry_cooldown_sec:
                        continue
                    candidates.append(f)

            summary["scanned"] = len(candidates)
            if candidates:
                self._send_plugin_notify(
                    "▶️ JavOrganizer 开始滞留影片定时补救",
                    f"• 扫描到滞留未入库影片：{len(candidates)} 部\n• 本地扫描目录：{', '.join(self._watch_local_dirs())}",
                )
            for fp in candidates[:max(1, int(max_per_run))]:
                if not self._enabled:
                    break
                sp = str(fp)
                with self._rescue_lock:
                    if sp in self._rescue_inflight:
                        continue
                    self._rescue_inflight.add(sp)
                res = self._direct_transfer_local_file(fp)
                if res.get("success"):
                    summary["processed"] += 1
                    summary["items"].append({"number": res.get("number"), "dest": res.get("dest")})
                else:
                    summary["failed"] += 1
            if summary["processed"] or summary["failed"]:
                logger.info(
                    f"[JavOrganizer] 滞留影片定时补救完成: 发现 {summary['scanned']} 个, 成功 {summary['processed']} 个, 跳过/失败 {summary['failed']} 个"
                )
            return summary
        finally:
            lock.release()

    def api_scan_115(self, force: bool = False):
        return {"success": True, "data": self.run_cloud115_watch(force=force)}

    def api_scan_local(self):
        return {"success": True, "data": self.run_local_watch()}

    def api_list_115_dirs(self, path: str = "/"):
        sc = StorageChain()
        clean = "/" + path.strip().strip("/") if path.strip() != "/" else "/"
        item = FileItem(storage=self._cloud_storage_name(), path=clean if clean == "/" else clean + "/", type="dir")
        dirs = [f.path.rstrip("/") for f in (sc.list_files(item, recursion=False) or []) if f.type == "dir"]
        return {"success": True, "data": dirs}

    def api_history(self, limit: int = 30):
        return {"success": True, "data": self._get_history(limit=limit)}

    def api_mteam_preview(self, limit: int = 10):
        return self.run_mteam_batch(dry_run=True, override_limit=limit)

    def api_mteam_run(self, limit: Optional[int] = None):
        return self.run_mteam_batch(dry_run=False, override_limit=limit)

    def api_qb_cleanup(self, run: bool = False):
        if not self._mteam_store:
            self._mteam_store = MTeamStore(self._data_dir / "mteam.db")
        res = self.run_qb_cleanup() if run else {}
        return {
            "success": True,
            "run_result": res,
            "stats": self._mteam_store.stats(),
            "pending": self._mteam_store.list_pending_cleanups(),
        }

    def api_clean_junk(self, dir_path: str = "", dry_run: bool = True, max_depth: int = 2):
        raw_dir = str(dir_path or "").strip()
        if not raw_dir:
            return {"success": False, "message": "请提供 dir_path 参数"}
        clean_path = "/" + raw_dir.strip("/")
        depth = max(1, min(3, int(max_depth or 2)))
        found: List[Dict[str, Any]] = []
        deleted: List[Dict[str, Any]] = []
        scanned_dirs = 0

        use_local = self._target_storage() == "local"
        if not use_local and Path(clean_path).exists():
            # Explicit non-library local path only exists on local disk; check u115 first otherwise
            pass

        if not use_local:
            sc = StorageChain()
            with _U115_LOCK:
                u115_oper = self._get_cloud_oper(sc)
                root_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=clean_path + "/")) or sc.get_item(
                    FileItem(storage=self._cloud_storage_name(), path=clean_path)
                )
                if not root_item or not u115_oper:
                    if not Path(clean_path).exists():
                        return {"success": False, "message": f"115 路径不存在或未挂载: {clean_path}"}
                    use_local = True
                else:
                    queue: List[Tuple[FileItem, int]] = [(root_item, 1)]
                    while queue:
                        cur_dir, cur_d = queue.pop(0)
                        scanned_dirs += 1
                        entries = sc.list_files(cur_dir, recursion=False) or []
                        for it in entries:
                            if it.type == "dir":
                                if cur_d < depth:
                                    queue.append((it, cur_d + 1))
                            elif it.type == "file":
                                sz = getattr(it, "size", None)
                                if is_junk_ad_file(it.name, sz):
                                    rec = {"path": it.path, "name": it.name, "size": sz, "storage": self._cloud_storage_name()}
                                    found.append(rec)
                                    if not dry_run:
                                        try:
                                            if u115_oper.delete(it):
                                                deleted.append(rec)
                                                mirror_p = Path(it.path)
                                                if it.path.startswith("/媒体库") and mirror_p.is_file():
                                                    mirror_p.unlink(missing_ok=True)
                                        except Exception:
                                            pass
                        if queue:
                            time.sleep(0.2)

        if use_local:
            lp = Path(clean_path)
            if not lp.exists() or not lp.is_dir():
                return {"success": False, "message": f"本地目录不存在: {clean_path}"}
            queue_local: List[Tuple[Path, int]] = [(lp, 1)]
            while queue_local:
                cur_lp, cur_d = queue_local.pop(0)
                scanned_dirs += 1
                try:
                    entries_local = sorted(cur_lp.iterdir())
                except OSError:
                    continue
                for p in entries_local:
                    if p.is_dir():
                        if cur_d < depth:
                            queue_local.append((p, cur_d + 1))
                    elif p.is_file():
                        try:
                            sz = p.stat().st_size
                        except OSError:
                            sz = None
                        if is_junk_ad_file(p.name, sz):
                            rec = {"path": str(p), "name": p.name, "size": sz, "storage": "local"}
                            found.append(rec)
                            if not dry_run:
                                try:
                                    p.unlink()
                                    deleted.append(rec)
                                except Exception:
                                    pass

        return {
            "success": True,
            "storage": "local" if use_local else self._cloud_storage_name(),
            "dry_run": bool(dry_run),
            "dir": clean_path,
            "max_depth": depth,
            "scanned_dirs": scanned_dirs,
            "found_count": len(found),
            "deleted_count": len(deleted),
            "found": found,
            "deleted": deleted,
        }

    @staticmethod
    def api_watermark_preview(
        style: str = "pill_row",
        position: str = "top_left",
        font: str = "pmzd",
        custom_font: str = "",
        crack_model: bool = True,
    ):
        from io import BytesIO
        from fastapi.responses import StreamingResponse  # type: ignore

        valid_styles = {s["id"] for s in WATERMARK_STYLES}
        valid_positions = {"top_left", "top_right", "bottom_left", "bottom_right"}
        safe_style = style if style in valid_styles else "pill_row"
        safe_pos = position if position in valid_positions else "top_left"

        raw = render_style_preview_bytes(
            style=safe_style,
            position=safe_pos,
            font_id=font or "pmzd",
            custom_font=custom_font or "",
            use_crack_model=bool(crack_model),
        )
        return StreamingResponse(
            BytesIO(raw),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-cache"},
        )

    def api_move_115(self, src_folder: str, dest_folder: str, only_ext: str = ""):
        sc = StorageChain()
        u115_oper = self._get_cloud_oper(sc)
        if not u115_oper:
            return {"success": False, "message": "所选 115 存储未初始化"}
        src_clean = "/" + src_folder.strip().strip("/")
        dest_clean = "/" + dest_folder.strip().strip("/")
        src_dir = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=src_clean + "/")) or sc.get_item(FileItem(storage=self._cloud_storage_name(), path=src_clean))
        if not src_dir:
            return {"success": False, "message": f"源目录不存在: {src_clean}"}
        dest_dir = self._ensure_cloud_folder(sc, dest_clean)
        if not dest_dir:
            return {"success": False, "message": f"无法创建目标目录: {dest_clean}"}
        items = sc.list_files(src_dir, recursion=False) or []
        moved = []
        for it in items:
            if only_ext and not it.name.lower().endswith(only_ext.lower()):
                continue
            if u115_oper.move(it, Path(dest_clean), it.name):
                moved.append(it.name)
        rem = sc.list_files(src_dir, recursion=False)
        if rem is None:
            return {"success": False, "moved": moved, "message": "目录查询失败，保留来源"}
        if moved and not rem and stable_listing(sc, src_dir) == []:
            try:
                u115_oper.delete(src_dir)
            except Exception:
                pass
        return {"success": True, "moved": moved, "remaining": [r.name for r in rem]}

    def api_sync_emby_actors(self, number: str):
        if not self._scraper:
            self.init_plugin(self._config)
        parsed = parse_file(f"{number}.mp4")
        if not parsed:
            return {"success": False, "message": f"无法解析番号: {number}"}
        meta = self._scraper.scrape(parsed, force_refresh=False)
        if not meta or not meta.actors:
            return {"success": False, "message": f"未找到演员信息: {number}"}
        res = self._sync_emby_actor_images(meta.actors)
        return {"success": True, "number": parsed.number, **res}

    def api_trigger_onestrm(self, root_dir: str = "/媒体库/小姐姐/岛国AV/无码破解"):
        webhook_url = str(self._config.get("webhook_url", "") or "").strip()
        if not webhook_url:
            return {"success": False, "message": "未配置 OneSTRM Webhook 地址"}
        base = Path("/" + root_dir.strip().strip("/"))
        if not base.exists():
            return {"success": False, "message": f"本地目录不存在: {base}"}

        sc = StorageChain()
        triggered: List[Dict[str, Any]] = []
        for sub in sorted(base.iterdir()):
            if not sub.is_dir():
                continue
            has_strm = any(f.suffix.lower() == ".strm" for f in sub.iterdir() if f.is_file())
            if has_strm:
                continue
            folder_115 = str(sub)
            dir_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=folder_115 + "/")) or sc.get_item(
                FileItem(storage=self._cloud_storage_name(), path=folder_115)
            )
            if not dir_item:
                triggered.append({"folder": folder_115, "status": "not_found_on_115"})
                continue
            files = sc.list_files(dir_item, recursion=False) or []
            vid = next((f for f in files if f.type == "file" and is_video_file(f.name)), None)
            if not vid:
                triggered.append({"folder": folder_115, "status": "no_video_on_115"})
                continue
            code = self._send_webhook(webhook_url, vid, folder_115, target_diritem=dir_item)
            triggered.append({"folder": folder_115, "file": vid.name, "http": code})
        return {"success": True, "count": len(triggered), "items": triggered}

    def api_notify_strm(self, path: str = ""):
        webhook_url = str(self._config.get("webhook_url", "") or "").strip()
        if not webhook_url:
            return {"success": False, "message": "未配置 OneSTRM Webhook 地址"}
        clean = "/" + (path or "").strip().strip("/")
        if clean == "/":
            return {"success": False, "message": "请提供 115 视频文件或目录路径"}

        with _U115_LOCK:
            sc = StorageChain()
            item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=clean))
            if not item:
                item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=clean + "/"))
            if not item:
                return {"success": False, "message": f"115 上未找到路径: {clean}"}

            if item.type == "dir":
                target_diritem = item
                target_folder = "/" + item.path.strip("/")
                files = sc.list_files(target_diritem, recursion=False) or []
                vid = next((f for f in files if f.type == "file" and is_video_file(f.name)), None)
                if not vid:
                    return {"success": False, "message": f"115 目录中未找到视频文件: {target_folder}"}
                target_item = vid
            else:
                target_item = item
                target_folder = str(PurePosixPath(item.path).parent)
                target_diritem = (
                    sc.get_item(FileItem(storage=self._cloud_storage_name(), path=target_folder.rstrip("/") + "/"))
                    or sc.get_item(FileItem(storage=self._cloud_storage_name(), path=target_folder))
                )

        code = self._send_webhook(
            webhook_url,
            target_item,
            target_folder,
            target_diritem=target_diritem,
        )
        return {
            "success": code == 200,
            "status_code": code,
            "folder": target_folder,
            "folder_id": getattr(target_diritem, "fileid", None) if target_diritem else None,
            "file_path": target_item.path,
        }

    def api_rescue_local(self, number: str = "", next_number: str = ""):
        done = self._auto_skip_numbers()
        target_num = number.strip().upper()
        following_num = next_number.strip().upper() if target_num else ""
        following = set()
        candidates: List[Path] = []
        for wdir in self._watch_local_dirs():
            root = Path(wdir)
            if not root.exists():
                continue
            for f in sorted(root.rglob("*")):
                if not f.is_file() or not is_video_file(f):
                    continue
                p = parse_file(f)
                if not p:
                    continue
                if ".jo-ltx" in f.parts or p.number.upper() in done:
                    continue
                if target_num and p.number.upper() != target_num:
                    if following_num == p.number.upper() and str(f) not in self._rescue_inflight:
                        following.add(f)
                    continue
                candidates.append(f)

        launched: List[Dict[str, str]] = []
        to_run: List[Path] = []
        for f in candidates:
            sp = str(f)
            with self._rescue_lock:
                if sp in self._rescue_inflight:
                    continue
                self._rescue_inflight.add(sp)
            p = parse_file(f)
            launched.append({"number": p.number if p else f.stem, "path": sp})
            to_run.append(f)

        def _worker(files: List[Path]):
            hint = next(iter(following)) if len(following) == 1 else None
            for i, fp in enumerate(files):
                nxt = files[i + 1] if i + 1 < len(files) else hint
                self._direct_transfer_local_file(fp, backlog=True, following=nxt)

        if to_run:
            threading.Thread(target=_worker, args=(to_run,), daemon=True).start()
        return {"success": True, "count": len(launched), "items": launched}

    def _prepare_retranslate_context(
        self,
        parsed: ParsedFile,
        meta: JavMetadata,
        src_title: str,
    ) -> Tuple[str, List[Tuple[str, str, str]]]:
        """Recover Japanese title/plot for pure-English caches and extract full actress glossary."""
        cat = meta.category or parsed.category
        actors_for_glossary: List[Any] = list(meta.actors or [])
        if cat in ("censored", "amateur") and _is_pure_english_text(src_title):
            jp_meta = self._scraper.fetch_japanese_metadata(parsed)
            if jp_meta:
                jp_title = (jp_meta.original_title or jp_meta.title or "").strip()
                if jp_title and not _is_pure_english_text(jp_title):
                    meta.original_title = jp_title
                    meta.title = jp_title
                    src_title = jp_title
                jp_plot = (jp_meta.plot or "").strip()
                if jp_plot and not _is_pure_english_text(jp_plot) and (not meta.plot or _is_pure_english_text(meta.plot)):
                    meta.plot = jp_plot
                if jp_meta.actors:
                    actors_for_glossary = list(jp_meta.actors) + actors_for_glossary
        actress_glossary = (
            self._translator._extract_actress_glossary(
                actors_for_glossary,
                source_texts=[src_title, meta.plot or ""],
            )
            if cat != "domestic"
            else []
        )
        return src_title, actress_glossary

    def api_retranslate(
        self,
        number: str,
        folder_115: str,
        stem: str = "",
        force_scrape: bool = False,
        refresh_artwork: bool = False,
    ):
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)
        parsed = parse_file(f"{stem or number}.mp4")
        if not parsed:
            return {"success": False, "message": f"无法解析番号: {number}"}
        meta = self._scraper.scrape(parsed, force_refresh=force_scrape)
        if not meta:
            return {"success": False, "message": f"未找到元数据: {number}"}

        old_title = meta.display_title
        src_title = meta.original_title or meta.title
        if parsed.category != "domestic":
            src_title, actress_glossary = self._prepare_retranslate_context(parsed, meta, src_title)
            dp = getattr(self, "_dict_pack", None)
            if dp and dp.enabled:
                dp.apply_to_metadata(meta)
            self._translator.apply_builtin_actress_names(meta)
            if src_title:
                meta.title_zh = self._translator.translate_text(src_title, kind="title", extra_glossary=actress_glossary) or meta.title_zh
            if getattr(self._translator, "plot_translate_mode", "follow_ai") == "off":
                meta.plot_zh = ""
            elif meta.plot:
                meta.plot_zh = self._translator.translate_plot(meta.plot, extra_glossary=actress_glossary) or meta.plot_zh
        self._scraper.save_cache(meta)

        use_stem = stem or parsed.output_stem
        folder_clean = "/" + folder_115.strip().strip("/")
        sc = StorageChain()
        u115_oper = self._get_cloud_oper(sc)
        dir_item = self._ensure_cloud_folder(sc, folder_clean)

        with tempfile.TemporaryDirectory(prefix="javorg_re_") as td:
            tmp = Path(td)
            nfo_path = write_nfo(tmp, stem=use_stem, meta=meta, parsed=parsed)
            files_to_upload = [nfo_path]

            if refresh_artwork:
                use_crack_model = bool(self._config.get("watermark_crack_model", True))
                badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
                art_files = generate_artwork_files(
                    out_dir=tmp,
                    stem=use_stem,
                    cover_url=meta.cover_url,
                    poster_url=meta.poster_url,
                    badges=badges,
                    watermark_enabled=bool(self._config.get("watermark_enabled", True)),
                    watermark_style=str(self._config.get("watermark_style", "pill_row") or "pill_row"),
                    watermark_position=str(self._config.get("watermark_position", "top_left") or "top_left"),
                    watermark_thumb=bool(self._config.get("watermark_thumb", True)),
                    watermark_font=str(self._config.get("watermark_font", "pmzd") or "pmzd"),
                    watermark_custom_font=str(self._config.get("watermark_custom_font", "") or "").strip(),
                    proxy=str(self._config.get("proxy", "") or "").strip() or None,
                    use_mp_proxy=bool(self._config.get("use_mp_proxy", True)),
                    sample_urls=list(meta.sample_images or []),
                    download_extrafanart=bool(self._config.get("extrafanart_enabled", False)),
                    extrafanart_max=int(self._config.get("extrafanart_max", 6) or 6),
                )
                files_to_upload.extend(art_files.values())

            with _U115_LOCK:
                if dir_item:
                    existing = {it.name: it for it in (sc.list_files(dir_item, recursion=False) or [])}
                    ef_dir_item = None
                    ef_existing: Dict[str, Any] = {}
                    ef_ready = False
                    for gf in files_to_upload:
                        if gf.parent.name == "extrafanart":
                            if not ef_ready:
                                ef_ready = True
                                ef_dir_item = self._ensure_cloud_folder(sc, f"{folder_clean}/extrafanart")
                                if ef_dir_item:
                                    ef_existing = {it.name: it for it in (sc.list_files(ef_dir_item, recursion=False) or [])}
                            if not ef_dir_item:
                                continue
                            if gf.name in ef_existing and u115_oper:
                                try:
                                    u115_oper.delete(ef_existing[gf.name])
                                except Exception:
                                    pass
                            upload_limit.upload(self, sc.upload_file, ef_dir_item, gf, gf.name)
                        else:
                            if gf.name in existing and u115_oper:
                                try:
                                    u115_oper.delete(existing[gf.name])
                                except Exception:
                                    pass
                            upload_limit.upload(self, sc.upload_file, dir_item, gf, gf.name)

            if bool(self._config.get("mirror_local_media", True)) and folder_clean.startswith("/媒体库"):
                local_dir = Path(folder_clean)
                local_dir.mkdir(parents=True, exist_ok=True)
                for gf in files_to_upload:
                    if gf.parent.name == "extrafanart":
                        ef_local = local_dir / "extrafanart"
                        ef_local.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(gf, ef_local / gf.name)
                    else:
                        shutil.copy2(gf, local_dir / gf.name)

        # Update latest history row title
        try:
            with connect_db(self._history_db) as conn:
                conn.execute(
                    "UPDATE organize_history SET title = ? WHERE id = (SELECT id FROM organize_history WHERE number = ? ORDER BY id DESC LIMIT 1)",
                    (meta.display_title, parsed.number),
                )
                conn.commit()
        except Exception:
            pass

        # Refresh Emby & sync actress portraits
        actors_sync: Dict[str, Any] = {}
        if bool(self._config.get("emby_refresh_enabled", False)):
            self._refresh_emby(
                FileItem(storage=self._cloud_storage_name(), path=f"{folder_clean}/{use_stem}.mp4", name=f"{use_stem}.mp4", type="file"),
                actors=meta.actors,
                meta=meta,
            )
            actors_sync = {"actors": [a.name for a in meta.actors]}

        return {
            "success": True,
            "number": parsed.number,
            "cover_url": meta.cover_url,
            "sources_used": meta.sources_used,
            "old_title_zh": old_title,
            "new_title_zh": meta.display_title,
            "plot_zh": meta.display_plot[:120],
            **actors_sync,
        }

    def _is_protected_manual_dir(self, folder_path: str) -> bool:
        """Protect library roots, watch roots, and routing rule root directories from deletion."""
        clean = "/" + str(folder_path or "").strip().strip("/")
        if clean == "/":
            return True
        protected: set[str] = {
            "/",
            "/云下载",
            "/媒体库",
            "/媒体库/小姐姐",
            "/媒体库/小姐姐/岛国AV",
            "/媒体库/小姐姐/国产传媒",
            "/媒体库/小姐姐/岛国AV/有码",
            "/媒体库/小姐姐/岛国AV/无码",
            "/媒体库/小姐姐/岛国AV/有码中字",
            "/媒体库/小姐姐/岛国AV/无码破解",
            "/媒体库/小姐姐/岛国AV/无码流出",
        }
        for p in (
            self._cloud115_watch_dirs()
            + self._watch_local_dirs()
            + [self._default_target_root(), str(self._config.get("target_local_root", "") or "")]
        ):
            cp = "/" + str(p or "").strip().strip("/")
            if cp != "/":
                protected.add(cp)
        for rule in parse_routing_rules(self._routing_rules_text()):
            tdir = rule.target_dir
            if "{" in tdir:
                prefix = "/" + tdir.split("{", 1)[0].strip().strip("/")
                if prefix != "/":
                    protected.add(prefix)
            elif tdir != "/":
                protected.add("/" + tdir.strip("/"))
        return clean in protected

    @staticmethod
    def _match_manual_sibling_subs(
        video_name: str,
        number: str,
        subs: List[Any],
        is_single_video_dir: bool,
    ) -> List[Any]:
        """Select non-junk subtitle files associated with a video file."""
        valid = [s for s in subs if not is_junk_ad_file(getattr(s, "name", ""), getattr(s, "size", None))]
        return match_subs(video_name, number, valid, is_single_video_dir)

    @staticmethod
    def _cleanup_local_old_prefix(local_dir: Path, old_stem: str, remove_strm: bool = True) -> None:
        """Delete old metadata/artwork/strm files matching old_stem in a local directory; never delete videos."""
        if not old_stem or not local_dir.is_dir():
            return
        meta_exts = {".nfo", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
        if remove_strm:
            meta_exts.add(".strm")
        try:
            for fp in list(local_dir.iterdir()):
                if not fp.is_file() or is_video_file(fp):
                    continue
                if fp.suffix.lower() in meta_exts and fp.name.startswith(old_stem):
                    try:
                        fp.unlink()
                    except OSError:
                        pass
        except OSError:
            pass

    @staticmethod
    def _cleanup_115_old_entries(
        u115_oper: Any,
        dir_entries: List[FileItem],
        old_stem: str,
        clean_junk: bool = True,
    ) -> None:
        """Delete old-stem non-video metadata or disposable ad junk on 115; never delete video files."""
        meta_exts = {".nfo", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
        for it in dir_entries:
            if getattr(it, "type", "") != "file":
                continue
            name = str(getattr(it, "name", "") or "")
            if is_video_file(name):
                continue
            ext = Path(name.lower()).suffix
            should_del = (old_stem and name.startswith(old_stem) and ext in meta_exts) or (
                clean_junk and is_disposable_cloud_entry(it, allow_subtitles=False)
            )
            if should_del:
                try:
                    if u115_oper.delete(it):
                        time.sleep(1.5)
                except Exception:
                    pass

    @staticmethod
    def _scan_local_manual_targets(
        lp: Path,
        min_bytes: int,
    ) -> List[Tuple[str, FileItem, FileItem, List[FileItem], bool]]:
        """Collect (source_folder, dir_item, video_item, sibling_subs, is_single_video_dir) from local disk."""
        results: List[Tuple[str, FileItem, FileItem, List[FileItem], bool]] = []
        if lp.is_file():
            if is_video_file(lp) and not is_junk_ad_file(lp.name, lp.stat().st_size):
                pdir = str(lp.parent)
                dir_fi = FileItem(storage="local", type="dir", path=pdir, name=lp.parent.name)
                subs = [
                    FileItem(storage="local", type="file", path=str(f), name=f.name, size=f.stat().st_size)
                    for f in sorted(lp.parent.iterdir())
                    if f.is_file() and f.suffix.lower() in SUB_EXTS and not is_junk_ad_file(f.name, f.stat().st_size)
                ]
                vid_fi = FileItem(storage="local", type="file", path=str(lp), name=lp.name, size=lp.stat().st_size)
                peers = [f for f in lp.parent.iterdir() if f.is_file() and is_video_file(f)]
                results.append((pdir, dir_fi, vid_fi, assign_subs(peers, subs)[lp.name], len(peers) == 1))
            return results

        if not lp.is_dir():
            return results

        queue: List[Tuple[Path, int]] = [(lp, 0)]
        while queue:
            cur, depth = queue.pop(0)
            try:
                children = sorted(cur.iterdir())
            except OSError:
                continue
            subs: List[FileItem] = []
            videos: List[Path] = []
            subdirs: List[Path] = []
            for ch in children:
                if ch.name.startswith("."):
                    continue
                if ch.is_dir():
                    if ch.name.lower() not in SYSTEM_JUNK_DIRS:
                        subdirs.append(ch)
                elif ch.is_file():
                    if ch.suffix.lower() in SUB_EXTS and not is_junk_ad_file(ch.name):
                        subs.append(FileItem(storage="local", type="file", path=str(ch), name=ch.name, size=ch.stat().st_size))
                    elif is_video_file(ch):
                        sz = ch.stat().st_size
                        if is_junk_ad_file(ch.name, sz):
                            continue
                        if min_bytes > 0 and 0 < sz < min_bytes:
                            continue
                        videos.append(ch)
            if videos:
                cpath = str(cur)
                cdir_fi = FileItem(storage="local", type="dir", path=cpath, name=cur.name)
                is_single = len(videos) == 1
                matched = assign_subs(videos, subs)
                for v in videos:
                    results.append(
                        (
                            cpath,
                            cdir_fi,
                            FileItem(storage="local", type="file", path=str(v), name=v.name, size=v.stat().st_size),
                            matched[v.name],
                            is_single,
                        )
                    )
            if depth < 3:
                for sd in subdirs:
                    queue.append((sd, depth + 1))
        return results

    @staticmethod
    def _scan_u115_manual_targets(
        sc: StorageChain,
        item: FileItem,
        clean_path: str,
        min_bytes: int,
    ) -> List[Tuple[str, FileItem, FileItem, List[FileItem], bool]]:
        """Collect (source_folder, dir_item, video_item, sibling_subs, is_single_video_dir) from 115."""
        results: List[Tuple[str, FileItem, FileItem, List[FileItem], bool]] = []
        if item.type != "dir":
            if is_video_file(item.name) and not is_junk_ad_file(item.name, getattr(item, "size", None)):
                parent_path = "/" + str(PurePosixPath(item.path).parent).strip("/")
                parent_item = sc.get_item(FileItem(storage=item.storage, path=parent_path.rstrip("/") + "/")) or sc.get_item(
                    FileItem(storage=item.storage, path=parent_path)
                )
                if parent_item:
                    entries = sc.list_files(parent_item, recursion=False) or []
                    subs = [
                        f for f in entries
                        if f.type == "file" and Path(f.name).suffix.lower() in SUB_EXTS and not is_junk_ad_file(f.name, getattr(f, "size", None))
                    ]
                    peers = [v for v in entries if v.type == "file" and is_video_file(v.name)]
                    results.append((parent_path, parent_item, item, assign_subs(peers, subs).get(item.name, []), len(peers) == 1))
            return results

        queue: List[Tuple[FileItem, str, int]] = [(item, clean_path, 0)]
        while queue:
            cur_item, cur_path, depth = queue.pop(0)
            if depth > 0:
                time.sleep(0.2)
            entries = sc.list_files(cur_item, recursion=False) or []
            subs: List[FileItem] = []
            videos: List[FileItem] = []
            subdirs: List[FileItem] = []
            for ent in entries:
                ename = str(getattr(ent, "name", "") or "")
                if not ename or ename.startswith("."):
                    continue
                if ent.type == "dir":
                    if ename.lower() not in SYSTEM_JUNK_DIRS:
                        subdirs.append(ent)
                elif ent.type == "file":
                    sz = getattr(ent, "size", None)
                    sz_int = int(sz) if isinstance(sz, (int, float)) and sz is not None else None
                    if Path(ename).suffix.lower() in SUB_EXTS and not is_junk_ad_file(ename, sz_int):
                        subs.append(ent)
                    elif is_video_file(ename):
                        if is_junk_ad_file(ename, sz_int):
                            continue
                        if min_bytes > 0 and sz_int is not None and 0 < sz_int < min_bytes:
                            continue
                        videos.append(ent)
            is_single = len(videos) == 1
            matched = assign_subs(videos, subs)
            for v in videos:
                results.append((cur_path, cur_item, v, matched[v.name], is_single))
            if depth < 3:
                for sd in subdirs:
                    sd_path = "/" + str(getattr(sd, "path", "") or "").strip("/")
                    if sd_path != "/":
                        queue.append((sd, sd_path, depth + 1))
        return results

    def _is_cleanable_local_dir(self, local_dir: Path, keep_names: Optional[set[str]] = None) -> bool:
        """Return True if a local directory has no remaining real videos, real subdirs, or unrelated .strm files."""
        if not local_dir.is_dir() or self._is_protected_manual_dir(str(local_dir)):
            return False
        try:
            for entry in local_dir.iterdir():
                low = entry.name.lower()
                if entry.is_dir():
                    if low not in SYSTEM_JUNK_DIRS:
                        return False
                elif entry.is_file():
                    if entry.is_symlink() or is_video_file(entry) or entry.suffix.lower() in SUB_EXTS:
                        return False
                    if entry.name not in (keep_names or set()) and entry.suffix.lower() not in {
                        ".nfo", ".jpg", ".jpeg", ".png", ".webp"
                    } and not is_junk_ad_file(entry.name, entry.stat().st_size):
                        return False
            return True
        except OSError:
            return False

    def _record_manual_outcome(
        self,
        results: List[Dict[str, Any]],
        status: str,
        number: str,
        title: str,
        src_path: str,
        dest_path: str,
        src_folder: str,
        reason: str,
        message: str,
    ) -> None:
        """Log, persist history, and append item result for a skipped or failed manual organize item."""
        if status == "跳过":
            logger.warning(f"[JavOrganizer] 手动整理跳过 ({number}): {message} (源: {src_path})")
        else:
            logger.warning(f"[JavOrganizer] 手动整理失败 ({number}): {message} (源: {src_path})")
        self._add_history("手动整理", number, title, src_path, dest_path, [], "", status, message)
        entry: Dict[str, Any] = {
            "dir": src_folder,
            "src": src_path,
            "dest": dest_path,
            "number": number,
            "success": False,
            "reason": reason,
            "message": message,
        }
        if status == "跳过":
            entry["skipped"] = True
        results.append(entry)

    @staticmethod
    def _item_size(item: Any) -> Optional[int]:
        sz = getattr(item, "size", None)
        if isinstance(sz, (int, float)) and sz is not None and int(sz) >= 0:
            return int(sz)
        return None

    @staticmethod
    def _local_file_size(path: Path) -> Optional[int]:
        try:
            return int(path.stat().st_size)
        except OSError:
            return None

    @staticmethod
    def _extract_quality_label(filename: str, parsed: Any = None) -> str:
        s = str(filename or "").upper()
        if getattr(parsed, "is_4k", False) or re.search(r"(?<![0-9])(4K|2160P)(?![0-9A-Z])", s):
            return "4K"
        if re.search(r"(?<![0-9])60FPS(?![0-9A-Z])", s):
            return "60FPS"
        if re.search(r"(?<![0-9A-Z])REMUX(?![0-9A-Z])", s):
            return "REMUX"
        if re.search(r"(?<![0-9])(1080P|FHD)(?![0-9A-Z])", s):
            return "1080P"
        if re.search(r"(?<![0-9])(720P)(?![0-9A-Z])", s):
            return "720P"
        if re.search(r"(?<![0-9A-Z])BDRIP(?![0-9A-Z])", s):
            return "BDRip"
        return ""

    @staticmethod
    def _resolve_dest_rename_candidate(
        dest_name: str,
        src_size: Optional[int],
        on_exists_mode: str,
        lookup_fn: Callable[[str], Tuple[bool, Optional[int]]],
        quality_tag: str = "",
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        p = PurePosixPath(dest_name)
        base_stem = p.stem
        ext = p.suffix
        q = str(quality_tag or "").strip()

        def _check(cand_name: str) -> Tuple[bool, bool]:
            exists, existing_size = lookup_fn(cand_name)
            if not exists:
                return True, False
            if (
                on_exists_mode == "rename_diff_size"
                and src_size is not None
                and existing_size is not None
                and int(src_size) == int(existing_size)
            ):
                return False, True
            return False, False

        ok, same_sz = _check(dest_name)
        if ok:
            return dest_name, None, None
        if same_sz:
            return None, "dest_exists_same_size", dest_name

        if q:
            q_cand = f"{base_stem} - {q}{ext}"
            ok, same_sz = _check(q_cand)
            if ok:
                return q_cand, None, None
            if same_sz:
                return None, "dest_exists_same_size", q_cand

        prefix = f"{base_stem} - {q}" if q else base_stem
        for idx in range(2, 1000):
            cand_name = f"{prefix} - 版本{idx}{ext}"
            ok, same_sz = _check(cand_name)
            if ok:
                return cand_name, None, None
            if same_sz:
                return None, "dest_exists_same_size", cand_name
        return None, "dest_exists", dest_name

    def _local_library_roots(self) -> List[Path]:
        roots: List[Path] = []
        seen = set()
        candidates = [self._default_target_root()]
        for ln in (self._routing_rules_text() or "").splitlines():
            if "=>" in ln:
                rhs = ln.split("=>", 1)[1].strip()
                base = rhs.split("{", 1)[0].rstrip("/")
                if base:
                    candidates.append(base)
        for c in candidates:
            p = Path(c)
            key = str(p)
            if key not in seen and p.exists() and p.is_dir():
                seen.add(key)
                roots.append(p)
        return roots

    def _find_local_library_same_num_same_size(
        self, parsed_number: str, src_size: Optional[int], exclude_path: Optional[Path] = None
    ) -> Optional[Path]:
        """Search local library roots for a video file with the same parsed number and exact same byte size."""
        if not parsed_number or src_size is None:
            return None
        target_num = parsed_number.strip().upper()
        ex_resolved = None
        if exclude_path is not None:
            try:
                ex_resolved = exclude_path.resolve()
            except OSError:
                ex_resolved = exclude_path
        for root in self._local_library_roots():
            try:
                for fp in root.rglob("*"):
                    if not fp.is_file() or not is_video_file(fp):
                        continue
                    try:
                        if ex_resolved is not None and fp.resolve() == ex_resolved:
                            continue
                        if fp.stat().st_size != int(src_size):
                            continue
                    except OSError:
                        continue
                    p = parse_file(fp)
                    if p and p.number.upper() == target_num:
                        return fp
            except Exception:
                continue
        return None

    def run_local_dedup_and_clean_empty(
        self,
        scan_dirs_text: str,
        clean_empty: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Deduplicate local videos sharing same parsed number & exact byte size, then remove folders without videos."""
        raw_dirs = [d.strip() for d in str(scan_dirs_text or "").replace("\n", ",").split(",") if d.strip()]
        if not raw_dirs:
            raw_dirs = [self._default_target_root()]

        logger.info(f"[JavOrganizer] 收到去重与空目录清理任务: dirs={raw_dirs}, clean_empty={clean_empty}, dry_run={dry_run}")

        cache_file = self._data_dir / "dedup_preview_cache.json"
        req_delay_cfg = max(0.0, float((self._config or {}).get("dedup_115_delay", 0.5) or 0.5))

        def _fi_to_dict(fi: Any, storage_name: str) -> Dict[str, Any]:
            return {
                "storage": str(getattr(fi, "storage", "") or storage_name),
                "path": str(getattr(fi, "path", "") or ""),
                "fileid": str(getattr(fi, "fileid", "") or ""),
                "type": str(getattr(fi, "type", "") or "file"),
                "name": str(getattr(fi, "name", "") or ""),
                "size": int(getattr(fi, "size", 0) or 0),
            }

        def _find_redundant_meta_names(file_names: List[str], active_video_stems: set[str]) -> Tuple[Optional[str], List[str]]:
            """Find redundant multi-version .nfo / artwork filenames in a single movie folder, keeping one main set."""
            meta_by_stem: Dict[str, List[str]] = {}
            nfo_stems: set[str] = set()
            art_re = re.compile(r"^(.+)-(poster|fanart|thumb|backdrop)\.(jpg|jpeg|png)$", re.I)
            for fn in file_names:
                low = fn.lower()
                if low.endswith(".nfo") and low not in ("tvshow.nfo", "movie.nfo"):
                    st = fn[:-4]
                    nfo_stems.add(st)
                    meta_by_stem.setdefault(st, []).append(fn)
                else:
                    m = art_re.match(fn)
                    if m:
                        st = m.group(1)
                        meta_by_stem.setdefault(st, []).append(fn)
            if len(meta_by_stem) <= 1:
                return None, []
            # Safety guard: only clean if all stems with parseable JAV numbers belong to the same number
            nums = set()
            for st in meta_by_stem:
                p_st = parse_file(st + ".mp4")
                if p_st:
                    nums.add(p_st.number.upper())
            if len(nums) > 1:
                return None, []
            keep_stem = min(
                meta_by_stem.keys(),
                key=lambda st: (
                    0 if st in nfo_stems else 1,
                    0 if st in active_video_stems else 1,
                    1 if re.search(r"(?: - 版本\d+|\s*[\(（]\d+[\)）])$", st) else 0,
                    1 if re.search(r" - (?:4K|8K|2160P|1080P|720P|60FPS|REMUX|HEVC|H265)$", st, re.I) else 0,
                    len(st),
                    st,
                ),
            )
            redundant: List[str] = []
            for st, fns in meta_by_stem.items():
                if st != keep_stem:
                    redundant.extend(fns)
            return keep_stem, redundant

        # Fast-path: if dry_run=False and a recent (<2h) preview cache matches the exact same scan_dirs, execute directly without re-scanning
        if not dry_run and cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if (
                    cached.get("scan_dirs") == raw_dirs
                    and (time.time() - float(cached.get("ts") or 0)) <= 7200
                ):
                    dup_plan = list(cached.get("dup_plan") or [])
                    empty_plan = list(cached.get("empty_plan") or []) if clean_empty else []
                    extra_meta_plan = list(cached.get("extra_meta_plan") or [])
                    logger.info(
                        f"[JavOrganizer] 命中试运行预览缓存（重复视频={len(dup_plan)}, 空目录={len(empty_plan)}, 多余刮削={len(extra_meta_plan)}），跳过重新扫描直接执行清理..."
                    )
                    dup_deleted = 0
                    empty_deleted = 0
                    extra_meta_deleted = 0
                    dup_items_out: List[dict] = []
                    empty_dirs_out: List[str] = []
                    sc_cached = None
                    oper_cache: Dict[str, Any] = {}

                    def _get_oper(sname: str) -> Any:
                        nonlocal sc_cached
                        if sname in oper_cache:
                            return oper_cache[sname]
                        if sc_cached is None:
                            sc_cached = StorageChain()
                        op = self._get_cloud_oper(sc_cached, sname)
                        oper_cache[sname] = op
                        return op

                    with _U115_LOCK:
                        for entry in dup_plan:
                            if entry.get("is_115"):
                                sname = str(entry.get("storage_name") or self._cloud_storage_name())
                                op = _get_oper(sname)
                                if not op:
                                    continue
                                if req_delay_cfg > 0:
                                    time.sleep(req_delay_cfg)
                                d_item = FileItem(**entry["dup_item"])
                                try:
                                    if not op.delete(d_item):
                                        logger.warning(f"[JavOrganizer] 删除 115 重复视频失败: {d_item.path}")
                                        continue
                                    for sf_d in (entry.get("sibling_items") or []):
                                        try:
                                            op.delete(FileItem(**sf_d))
                                        except Exception:
                                            pass
                                except Exception as e:
                                    logger.warning(f"[JavOrganizer] 删除 115 重复视频异常 ({d_item.path}): {e}")
                                    continue
                            else:
                                dup_fp = Path(str(entry.get("dup_path") or ""))
                                try:
                                    if dup_fp.exists():
                                        dup_fp.unlink()
                                    for sf_p in (entry.get("sibling_paths") or []):
                                        try:
                                            Path(sf_p).unlink(missing_ok=True)
                                        except Exception:
                                            pass
                                except Exception as e:
                                    logger.warning(f"[JavOrganizer] 删除重复视频失败 ({dup_fp}): {e}")
                                    continue
                            dup_deleted += 1
                            dup_items_out.append({
                                "number": entry.get("number", ""),
                                "size": entry.get("size", 0),
                                "deleted": entry.get("dup_path", ""),
                                "kept": entry.get("keep_path", ""),
                            })
                            logger.info(
                                f"[JavOrganizer] 删除同番号同体积重复视频 ({entry.get('number')}, {entry.get('size')}B): "
                                f"{entry.get('dup_path')} (保留: {entry.get('keep_path')})"
                            )

                        for entry in empty_plan:
                            if entry.get("is_115"):
                                sname = str(entry.get("storage_name") or self._cloud_storage_name())
                                op = _get_oper(sname)
                                if not op:
                                    continue
                                if req_delay_cfg > 0:
                                    time.sleep(req_delay_cfg)
                                try:
                                    op.delete(FileItem(**entry["dir_item"]))
                                except Exception as e:
                                    logger.warning(f"[JavOrganizer] 清理 115 空目录失败 ({entry.get('dir_path')}): {e}")
                                    continue
                            else:
                                dp = Path(str(entry.get("dir_path") or ""))
                                if dp.exists():
                                    shutil.rmtree(dp, ignore_errors=True)
                            empty_deleted += 1
                            empty_dirs_out.append(str(entry.get("dir_path") or ""))
                            logger.info(f"[JavOrganizer] 清理无视频空目录: {entry.get('dir_path')}")

                        for entry in extra_meta_plan:
                            if entry.get("is_115"):
                                sname = str(entry.get("storage_name") or self._cloud_storage_name())
                                op = _get_oper(sname)
                                if not op:
                                    continue
                                if req_delay_cfg > 0:
                                    time.sleep(req_delay_cfg)
                                try:
                                    op.delete(FileItem(**entry["meta_item"]))
                                except Exception as e:
                                    logger.warning(f"[JavOrganizer] 清理 115 多余刮削文件失败 ({entry.get('meta_path')}): {e}")
                                    continue
                            else:
                                mp_fp = Path(str(entry.get("meta_path") or ""))
                                try:
                                    mp_fp.unlink(missing_ok=True)
                                except Exception as e:
                                    logger.warning(f"[JavOrganizer] 清理多余刮削文件失败 ({mp_fp}): {e}")
                                    continue
                            extra_meta_deleted += 1
                            logger.info(f"[JavOrganizer] 清理多余多版本刮削文件: {entry.get('meta_path')} (保留: {entry.get('keep_stem')})")

                    try:
                        cache_file.unlink(missing_ok=True)
                    except Exception:
                        pass
                    logger.info(
                        f"[JavOrganizer] 库内去重与空目录清理完成 (缓存直清): 清理重复={dup_deleted}, 清理空目录={empty_deleted}, 清理多余刮削={extra_meta_deleted}"
                    )
                    self._send_plugin_notify(
                        "🧹 JavOrganizer 去重与空目录清理完成",
                        f"📁 目录：{', '.join(raw_dirs)}\n"
                        f"⚡ 模式：命中预览缓存直清\n"
                        f"🗑 清理重复视频：{dup_deleted} 个\n"
                        f"📂 清理无视频空目录：{empty_deleted} 个\n"
                        f"🖼 清理多余刮削文件：{extra_meta_deleted} 个",
                    )
                    return {
                        "success": True,
                        "dry_run": False,
                        "from_cache": True,
                        "total_videos": int(cached.get("total_videos") or 0),
                        "dup_deleted": dup_deleted,
                        "empty_deleted": empty_deleted,
                        "extra_meta_deleted": extra_meta_deleted,
                        "dup_items": dup_items_out[:100],
                        "empty_dirs": empty_dirs_out[:100],
                    }
            except Exception as ce:
                logger.debug(f"[JavOrganizer] 读取去重预览缓存失败，回退正常扫描: {ce}")

        total_videos = 0
        dup_deleted = 0
        empty_deleted = 0
        extra_meta_deleted = 0
        renamed_count = 0
        dup_items: List[dict] = []
        empty_dirs: List[str] = []
        dup_plan_save: List[dict] = []
        empty_plan_save: List[dict] = []
        extra_meta_plan_save: List[dict] = []

        for d_str in raw_dirs:
            root = Path(d_str)
            if not root.exists() or not root.is_dir():
                # Fallback: try resolving as 115 cloud directory via StorageChain
                handled_115 = False
                storage_name = self._cloud_storage_name()
                if storage_name and storage_name != "local":
                    try:
                        sc = StorageChain()
                        clean_115 = "/" + d_str.strip().strip("/")
                        root_115 = sc.get_item(FileItem(storage=storage_name, path=clean_115 + "/")) or sc.get_item(
                            FileItem(storage=storage_name, path=clean_115)
                        )
                        if root_115 and getattr(root_115, "type", "") == "dir":
                            handled_115 = True
                            logger.info(f"[JavOrganizer] 开始扫描 115 去重目录 (dry_run={dry_run}): {clean_115}")
                            with _U115_LOCK:
                                u115_oper = self._get_cloud_oper(sc, storage_name)
                                if not u115_oper:
                                    logger.warning(f"[JavOrganizer] 115 存储操作器未就绪，跳过: {clean_115}")
                                    continue

                                # Walk 115 directory tree collecting files & dirs in bottom-up order
                                req_delay = max(0.0, float((self._config or {}).get("dedup_115_delay", 0.5) or 0.5))
                                max_dirs = max(0, int((self._config or {}).get("dedup_max_dirs", 200) or 0))
                                scanned_dirs = 0
                                cap_reached = False
                                dir_children: Dict[str, List[Any]] = {}
                                dir_items: Dict[str, Any] = {}
                                dir_order: List[str] = []
                                video_by_dir: Dict[str, List[Any]] = {}
                                groups_115: Dict[Tuple[str, int], List[Tuple[Any, str]]] = {}

                                def _walk_115(cur_item: Any, cur_p: str) -> None:
                                    nonlocal total_videos, scanned_dirs, cap_reached
                                    if max_dirs > 0 and scanned_dirs >= max_dirs:
                                        if not cap_reached:
                                            cap_reached = True
                                            logger.info(f"[JavOrganizer] 已达单次 115 最多扫描目录数上限 ({max_dirs})，停止继续递归以防风控")
                                        return
                                    if scanned_dirs > 0 and req_delay > 0:
                                        time.sleep(req_delay)
                                    scanned_dirs += 1
                                    entries = sc.list_files(cur_item, recursion=False) or []
                                    dir_items[cur_p] = cur_item
                                    dir_children[cur_p] = entries
                                    for ent in entries:
                                        ep = "/" + str(getattr(ent, "path", "") or "").strip("/")
                                        if getattr(ent, "type", "") == "dir":
                                            _walk_115(ent, ep)
                                        elif getattr(ent, "type", "") == "file" and is_video_file(getattr(ent, "name", "") or ""):
                                            sz = int(getattr(ent, "size", 0) or 0)
                                            total_videos += 1
                                            video_by_dir.setdefault(cur_p, []).append(ent)
                                            if sz > 0:
                                                p = parse_file(getattr(ent, "name", "") or "")
                                                if p:
                                                    groups_115.setdefault((p.number.upper(), sz), []).append((ent, cur_p))
                                    dir_order.append(cur_p)

                                _walk_115(root_115, clean_115)
                                deleted_115_paths: set[str] = set()

                                for (num, sz), pairs in groups_115.items():
                                    if len(pairs) <= 1:
                                        continue
                                    pairs_sorted = sorted(
                                        pairs,
                                        key=lambda x: (
                                            1 if re.search(r"\(\d+\)", str(getattr(x[0], "path", "") or "")) else 0,
                                            len(str(getattr(x[0], "path", "") or "")),
                                            str(getattr(x[0], "name", "") or ""),
                                        ),
                                    )
                                    keep_item, _ = pairs_sorted[0]
                                    for dup_item, parent_p in pairs_sorted[1:]:
                                        dup_path = str(getattr(dup_item, "path", "") or "")
                                        if not dry_run:
                                            try:
                                                if not u115_oper.delete(dup_item):
                                                    logger.warning(f"[JavOrganizer] 删除 115 重复视频失败: {dup_path}")
                                                    continue
                                                deleted_115_paths.add("/" + dup_path.strip("/"))
                                                dup_stem = PurePosixPath(dup_path).stem
                                                siblings = dir_children.get(parent_p) or []
                                                other_same_stem = any(
                                                    getattr(v, "type", "") == "file"
                                                    and is_video_file(getattr(v, "name", "") or "")
                                                    and ("/" + str(getattr(v, "path", "") or "").strip("/")) not in deleted_115_paths
                                                    and PurePosixPath(getattr(v, "name", "") or "").stem == dup_stem
                                                    for v in siblings
                                                )
                                                if not other_same_stem:
                                                    for sf in siblings:
                                                        sf_name = str(getattr(sf, "name", "") or "")
                                                        if (
                                                            getattr(sf, "type", "") == "file"
                                                            and not is_video_file(sf_name)
                                                            and PurePosixPath(sf_name).stem.startswith(dup_stem)
                                                        ):
                                                            try:
                                                                u115_oper.delete(sf)
                                                            except Exception:
                                                                pass
                                            except Exception as e:
                                                logger.warning(f"[JavOrganizer] 删除 115 重复视频异常 ({dup_path}): {e}")
                                                continue
                                        else:
                                            deleted_115_paths.add("/" + dup_path.strip("/"))
                                            dup_stem = PurePosixPath(dup_path).stem
                                            siblings = dir_children.get(parent_p) or []
                                            other_same_stem = any(
                                                getattr(v, "type", "") == "file"
                                                and is_video_file(getattr(v, "name", "") or "")
                                                and ("/" + str(getattr(v, "path", "") or "").strip("/")) not in deleted_115_paths
                                                and PurePosixPath(getattr(v, "name", "") or "").stem == dup_stem
                                                for v in siblings
                                            )
                                            sib_dicts = []
                                            if not other_same_stem:
                                                for sf in siblings:
                                                    sf_name = str(getattr(sf, "name", "") or "")
                                                    if (
                                                        getattr(sf, "type", "") == "file"
                                                        and not is_video_file(sf_name)
                                                        and PurePosixPath(sf_name).stem.startswith(dup_stem)
                                                    ):
                                                        sib_dicts.append(_fi_to_dict(sf, storage_name))
                                            dup_plan_save.append({
                                                "is_115": True,
                                                "storage_name": storage_name,
                                                "number": num,
                                                "size": sz,
                                                "dup_path": dup_path,
                                                "keep_path": str(getattr(keep_item, "path", "") or ""),
                                                "dup_item": _fi_to_dict(dup_item, storage_name),
                                                "sibling_items": sib_dicts,
                                            })
                                        dup_deleted += 1
                                        dup_items.append({"number": num, "size": sz, "deleted": dup_path, "kept": str(getattr(keep_item, "path", "") or "")})
                                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}删除 115 同番号同体积重复视频 ({num}, {sz}B): {dup_path} (保留: {getattr(keep_item, 'path', '')})")

                                if clean_empty:
                                    # Bottom-up check whether each subfolder subtree still contains any remaining video
                                    subtree_has_video: Dict[str, bool] = {}
                                    for dp in dir_order:
                                        has_own_vid = any(
                                            ("/" + str(getattr(v, "path", "") or "").strip("/")) not in deleted_115_paths
                                            for v in (video_by_dir.get(dp) or [])
                                        )
                                        has_child_vid = any(
                                            subtree_has_video.get("/" + str(getattr(ch, "path", "") or "").strip("/"), True)
                                            for ch in (dir_children.get(dp) or [])
                                            if getattr(ch, "type", "") == "dir"
                                        )
                                        has_v = has_own_vid or has_child_vid
                                        subtree_has_video[dp] = has_v
                                        if not has_v and dp != clean_115:
                                            if not dry_run:
                                                try:
                                                    u115_oper.delete(dir_items[dp])
                                                except Exception as e:
                                                    logger.warning(f"[JavOrganizer] 清理 115 空目录失败 ({dp}): {e}")
                                                    continue
                                            else:
                                                empty_plan_save.append({
                                                    "is_115": True,
                                                    "storage_name": storage_name,
                                                    "dir_path": dp,
                                                    "dir_item": _fi_to_dict(dir_items[dp], storage_name),
                                                })
                                            empty_deleted += 1
                                            empty_dirs.append(dp)
                                            deleted_115_paths.add(dp)
                                            logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}清理 115 无视频空目录: {dp}")

                                # Clean redundant multi-version .nfo / artwork in each 115 folder (keep one main set)
                                for dp in dir_order:
                                    if dp in deleted_115_paths:
                                        continue
                                    siblings = [
                                        s for s in (dir_children.get(dp) or [])
                                        if getattr(s, "type", "") == "file"
                                        and ("/" + str(getattr(s, "path", "") or "").strip("/")) not in deleted_115_paths
                                    ]
                                    if not siblings:
                                        continue
                                    active_v_stems = {
                                        PurePosixPath(str(getattr(s, "name", "") or "")).stem
                                        for s in siblings
                                        if is_video_file(str(getattr(s, "name", "") or ""))
                                    }
                                    file_by_name = {str(getattr(s, "name", "") or ""): s for s in siblings}
                                    keep_st, red_names = _find_redundant_meta_names(list(file_by_name.keys()), active_v_stems)
                                    for rname in red_names:
                                        ent = file_by_name.get(rname)
                                        if not ent:
                                            continue
                                        ep = "/" + str(getattr(ent, "path", "") or "").strip("/")
                                        if not dry_run:
                                            if req_delay > 0:
                                                time.sleep(req_delay)
                                            try:
                                                if not u115_oper.delete(ent):
                                                    logger.warning(f"[JavOrganizer] 清理 115 多余刮削文件失败: {ep}")
                                                    continue
                                            except Exception as me:
                                                logger.warning(f"[JavOrganizer] 清理 115 多余刮削文件异常 ({ep}): {me}")
                                                continue
                                        else:
                                            extra_meta_plan_save.append({
                                                "is_115": True,
                                                "storage_name": storage_name,
                                                "meta_path": ep,
                                                "keep_stem": keep_st or "",
                                                "meta_item": _fi_to_dict(ent, storage_name),
                                            })
                                        deleted_115_paths.add(ep)
                                        extra_meta_deleted += 1
                                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}清理 115 多余刮削文件: {ep} (保留: {keep_st})")

                                # Strip trailing (1)/(2) suffix on remaining 115 files & folders when clean name does not exist
                                for dp in dir_order:
                                    if dp in deleted_115_paths:
                                        continue
                                    siblings = dir_children.get(dp) or []
                                    active_names = {
                                        str(getattr(s, "name", "") or "")
                                        for s in siblings
                                        if ("/" + str(getattr(s, "path", "") or "").strip("/")) not in deleted_115_paths
                                    }
                                    for ent in siblings:
                                        ep = "/" + str(getattr(ent, "path", "") or "").strip("/")
                                        if ep in deleted_115_paths:
                                            continue
                                        old_name = str(getattr(ent, "name", "") or "")
                                        if not old_name:
                                            continue
                                        if getattr(ent, "type", "") == "dir":
                                            clean_name = re.sub(r"\s*[\(（]\d+[\)）]$", "", old_name).strip()
                                        else:
                                            p_ent = PurePosixPath(old_name)
                                            clean_stem = re.sub(r"\s*[\(（]\d+[\)）]$", "", p_ent.stem).strip()
                                            clean_name = f"{clean_stem}{p_ent.suffix}" if clean_stem else old_name
                                        if not clean_name or clean_name == old_name or clean_name in active_names:
                                            continue
                                        if not dry_run:
                                            if req_delay > 0:
                                                time.sleep(req_delay)
                                            try:
                                                if not u115_oper.rename(ent, clean_name):
                                                    logger.warning(f"[JavOrganizer] 115 重命名去除 (1) 失败: {ep} -> {clean_name}")
                                                    continue
                                            except Exception as re_err:
                                                logger.warning(f"[JavOrganizer] 115 重命名去除 (1) 异常 ({ep}): {re_err}")
                                                continue
                                        active_names.discard(old_name)
                                        active_names.add(clean_name)
                                        renamed_count += 1
                                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}115 重命名去除 (1) 后缀: {ep} -> {clean_name}")
                    except Exception as e:
                        logger.warning(f"[JavOrganizer] 扫描 115 去重目录异常 ({d_str}): {e}")
                if not handled_115:
                    logger.warning(f"[JavOrganizer] 去重目录不存在（本地与 115 均未找到），跳过: {d_str}")
                continue

            groups: Dict[Tuple[str, int], List[Path]] = {}
            for fp in root.rglob("*"):
                if not fp.is_file() or not is_video_file(fp):
                    continue
                sz = self._local_file_size(fp)
                if sz is None:
                    continue
                total_videos += 1
                p = parse_file(fp)
                if not p:
                    continue
                groups.setdefault((p.number.upper(), sz), []).append(fp)

            def _keep_score(fp: Path) -> Tuple[int, int, float]:
                has_nfo = 1 if any(fp.parent.glob("*.nfo")) else 0
                has_poster = 1 if any(fp.parent.glob("*poster*.jpg")) else 0
                try:
                    mtime = fp.stat().st_mtime
                except OSError:
                    mtime = 0.0
                return (-(has_nfo + has_poster), len(str(fp)), mtime)

            for (num, sz), files in groups.items():
                if len(files) <= 1:
                    continue
                files_sorted = sorted(files, key=_keep_score)
                keep_fp = files_sorted[0]
                for dup_fp in files_sorted[1:]:
                    if not dry_run:
                        try:
                            stem = dup_fp.stem
                            dup_fp.unlink()
                            if not self._has_other_local_video_with_stem(dup_fp.parent, stem):
                                for sf in list(dup_fp.parent.iterdir()):
                                    if sf.is_file() and not is_video_file(sf) and sf.stem.startswith(stem):
                                        try:
                                            sf.unlink()
                                        except OSError:
                                            pass
                        except Exception as e:
                            logger.warning(f"[JavOrganizer] 删除重复视频失败 ({dup_fp}): {e}")
                            continue
                    else:
                        sib_paths = []
                        stem = dup_fp.stem
                        if not self._has_other_local_video_with_stem(dup_fp.parent, stem):
                            for sf in list(dup_fp.parent.iterdir()):
                                if sf.is_file() and not is_video_file(sf) and sf.stem.startswith(stem):
                                    sib_paths.append(str(sf))
                        dup_plan_save.append({
                            "is_115": False,
                            "number": num,
                            "size": sz,
                            "dup_path": str(dup_fp),
                            "keep_path": str(keep_fp),
                            "sibling_paths": sib_paths,
                        })
                    dup_deleted += 1
                    dup_items.append({"number": num, "size": sz, "deleted": str(dup_fp), "kept": str(keep_fp)})
                    logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}删除同番号同体积重复视频 ({num}, {sz}B): {dup_fp} (保留: {keep_fp})")

            if clean_empty:
                for dirpath, _, _ in os.walk(root, topdown=False):
                    dp = Path(dirpath)
                    try:
                        if dp.resolve() == root.resolve():
                            continue
                    except OSError:
                        continue
                    try:
                        has_video = any(x.is_file() and is_video_file(x) for x in dp.rglob("*"))
                    except OSError:
                        has_video = True
                    if not has_video:
                        if not dry_run:
                            shutil.rmtree(dp, ignore_errors=True)
                        else:
                            empty_plan_save.append({"is_115": False, "dir_path": str(dp)})
                        empty_deleted += 1
                        empty_dirs.append(str(dp))
                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}清理无视频空目录: {dp}")

            # Clean redundant multi-version .nfo / artwork in each local folder (keep one main set)
            for dirpath, _, filenames in os.walk(root, topdown=False):
                dp = Path(dirpath)
                if not dp.exists():
                    continue
                active_files = [fn for fn in filenames if (dp / fn).is_file()]
                if not active_files:
                    continue
                active_v_stems = {Path(fn).stem for fn in active_files if is_video_file(fn)}
                keep_st, red_names = _find_redundant_meta_names(active_files, active_v_stems)
                for rname in red_names:
                    rfp = dp / rname
                    if not dry_run:
                        try:
                            rfp.unlink(missing_ok=True)
                        except OSError as e:
                            logger.warning(f"[JavOrganizer] 清理本地多余刮削文件失败 ({rfp}): {e}")
                            continue
                    else:
                        extra_meta_plan_save.append({
                            "is_115": False,
                            "meta_path": str(rfp),
                            "keep_stem": keep_st or "",
                        })
                    extra_meta_deleted += 1
                    logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}清理本地多余刮削文件: {rfp} (保留: {keep_st})")

            # Strip trailing (1)/(2) suffix on remaining local files & folders when clean name does not exist
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                dp = Path(dirpath)
                if not dp.exists():
                    continue
                for fname in filenames:
                    fp = dp / fname
                    if not fp.exists():
                        continue
                    clean_stem = re.sub(r"\s*[\(（]\d+[\)）]$", "", fp.stem).strip()
                    clean_name = f"{clean_stem}{fp.suffix}" if clean_stem else fname
                    if clean_name and clean_name != fname and not (dp / clean_name).exists():
                        if not dry_run:
                            try:
                                fp.rename(dp / clean_name)
                            except OSError as e:
                                logger.warning(f"[JavOrganizer] 重命名去除 (1) 失败 ({fp}): {e}")
                                continue
                        renamed_count += 1
                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}重命名去除 (1) 后缀: {fp} -> {clean_name}")
                for dname in dirnames:
                    sub_dp = dp / dname
                    if not sub_dp.exists():
                        continue
                    clean_dname = re.sub(r"\s*[\(（]\d+[\)）]$", "", dname).strip()
                    if clean_dname and clean_dname != dname and not (dp / clean_dname).exists():
                        if not dry_run:
                            try:
                                sub_dp.rename(dp / clean_dname)
                            except OSError as e:
                                logger.warning(f"[JavOrganizer] 重命名去除 (1) 失败 ({sub_dp}): {e}")
                                continue
                        renamed_count += 1
                        logger.info(f"[JavOrganizer] {'[试运行] ' if dry_run else ''}重命名去除 (1) 后缀: {sub_dp} -> {clean_dname}")

        if dry_run:
            try:
                cache_payload = {
                    "ts": time.time(),
                    "scan_dirs": raw_dirs,
                    "clean_empty": clean_empty,
                    "total_videos": total_videos,
                    "dup_plan": dup_plan_save,
                    "empty_plan": empty_plan_save,
                    "extra_meta_plan": extra_meta_plan_save,
                }
                cache_file.write_text(json.dumps(cache_payload, ensure_ascii=False), encoding="utf-8")
            except Exception as ce:
                logger.debug(f"[JavOrganizer] 保存去重预览缓存失败: {ce}")

        logger.info(
            f"[JavOrganizer] 库内去重与空目录清理完成 (dry_run={dry_run}): 扫描视频={total_videos}, 清理重复={dup_deleted}, 清理空目录={empty_deleted}, 清理多余刮削={extra_meta_deleted}, 重命名去(1)={renamed_count}"
        )
        self._send_plugin_notify(
            "🧹 JavOrganizer 去重预览完成（试运行）" if dry_run else "🧹 JavOrganizer 去重与空目录清理完成",
            f"📁 目录：{', '.join(raw_dirs)}\n"
            f"🎬 扫描视频：{total_videos} 部\n"
            f"🗑 {'预计清理重复' if dry_run else '清理重复视频'}：{dup_deleted} 个\n"
            f"📂 {'预计清理空目录' if dry_run else '清理无视频空目录'}：{empty_deleted} 个\n"
            f"🖼 {'预计清理多余刮削' if dry_run else '清理多余刮削文件'}：{extra_meta_deleted} 个\n"
            f"✏️ {'预计重命名去(1)' if dry_run else '重命名去(1)后缀'}：{renamed_count} 个",
        )
        return {
            "success": True,
            "dry_run": dry_run,
            "total_videos": total_videos,
            "dup_deleted": dup_deleted,
            "empty_deleted": empty_deleted,
            "extra_meta_deleted": extra_meta_deleted,
            "renamed_count": renamed_count,
            "dup_items": dup_items[:100],
            "empty_dirs": empty_dirs[:100],
        }

    def _move_local_dup_to_dir(self, src_local: Path, parsed_number: str = "", sibling_subs: Optional[List[Any]] = None) -> Optional[str]:
        """Move a duplicate local source video (and sibling subtitles) to the configured duplicate directory."""
        dup_dir_raw = str((getattr(self, "_config", None) or {}).get("dup_move_dir", "") or "").strip()
        if not dup_dir_raw:
            logger.warning(f"[JavOrganizer] 未配置「重复文件移至目录」，无法移动重复文件 ({parsed_number}): {src_local}")
            return None
        dup_dir = Path(dup_dir_raw)
        try:
            dup_dir.mkdir(parents=True, exist_ok=True)
            cand = dup_dir / src_local.name
            if cand.exists() or cand.is_symlink():
                for idx in range(1, 1000):
                    cand = dup_dir / f"{src_local.stem} ({idx}){src_local.suffix}"
                    if not (cand.exists() or cand.is_symlink()):
                        break
            shutil.move(str(src_local), str(cand))
            for sub_item in (sibling_subs or []):
                sp = Path(getattr(sub_item, "path", sub_item))
                if sp.exists():
                    s_cand = dup_dir / sp.name
                    if s_cand.exists():
                        s_cand = dup_dir / f"{cand.stem}{sp.suffix}"
                    shutil.move(str(sp), str(s_cand))
            if self._is_cleanable_local_dir(src_local.parent):
                shutil.rmtree(src_local.parent, ignore_errors=True)
            logger.info(f"[JavOrganizer] 目标库已存在，已将重复源文件移至指定目录 ({parsed_number}): {src_local} -> {cand}")
            return str(cand)
        except Exception as e:
            logger.warning(f"[JavOrganizer] 移动重复源文件失败 ({src_local}): {e}")
            return None

    def _move_115_dup_to_dir(
        self,
        sc: Any,
        u115_oper: Any,
        video_item: FileItem,
        parsed_number: str = "",
        sibling_subs: Optional[List[Any]] = None,
    ) -> Optional[str]:
        """Move a duplicate 115 source video (and sibling subtitles) to the configured 115 duplicate directory."""
        dup_dir_raw = str((getattr(self, "_config", None) or {}).get("dup_move_dir", "") or "").strip()
        if not dup_dir_raw:
            logger.warning(f"[JavOrganizer] 未配置「重复文件移至目录」，无法移动 115 重复文件 ({parsed_number}): {video_item.path}")
            return None
        clean_dup = "/" + dup_dir_raw.strip("/")
        storage_name = self._cloud_storage_name()
        try:
            dup_dir_item = self._ensure_cloud_folder(sc, clean_dup, storage_name)
            if not dup_dir_item:
                logger.warning(f"[JavOrganizer] 无法创建 115 重复文件目录: {clean_dup}")
                return None
            listing = sc.list_files(dup_dir_item, recursion=False)
            if listing is None:
                return None
            existing_names = {it.name for it in listing}
            p_src = PurePosixPath(video_item.name or video_item.path)
            target_name = p_src.name
            if target_name in existing_names:
                for idx in range(1, 1000):
                    cand = f"{p_src.stem} ({idx}){p_src.suffix}"
                    if cand not in existing_names:
                        target_name = cand
                        break
            if target_name in existing_names:
                return None
            u115_oper.move(video_item, Path(clean_dup), target_name)
            verified = sc.get_item(FileItem(storage=storage_name, path=f"{clean_dup}/{target_name}"))
            if same_cloud_file(video_item, verified):
                for sub_it in (sibling_subs or []):
                    try:
                        sub_p = PurePosixPath(sub_it.name or sub_it.path)
                        sub_name = sub_p.name if sub_p.name not in existing_names else f"{PurePosixPath(target_name).stem}{sub_p.suffix}"
                        if sub_name not in existing_names:
                            existing_names.add(sub_name)
                            u115_oper.move(sub_it, Path(clean_dup), sub_name)
                    except Exception:
                        pass
                dest_show = f"{clean_dup}/{target_name}"
                logger.info(f"[JavOrganizer] 目标库已存在同体积文件，已将 115 重复源文件移至指定目录 ({parsed_number}): {video_item.path} -> {dest_show}")
                return dest_show
            logger.warning(f"[JavOrganizer] 移动 115 重复源文件返回失败 ({parsed_number}): {video_item.path} -> {clean_dup}/{target_name}")
        except Exception as e:
            logger.warning(f"[JavOrganizer] 移动 115 重复源文件失败 ({video_item.path}): {e}")
        return None

    def _get_pending_115_uploads(self) -> List[str]:
        if not hasattr(self, "_data_dir"):
            return []
        pf = self._data_dir / "pending_115_uploads.json"
        if not pf.exists():
            return []
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x).strip() for x in data if str(x).strip()]
        except Exception:
            pass
        return []

    def _update_pending_115_upload(self, folder_path: str, add: bool = True) -> None:
        fp_clean = "/" + str(folder_path or "").strip().strip("/")
        if fp_clean == "/" or not hasattr(self, "_data_dir"):
            return
        pf = self._data_dir / "pending_115_uploads.json"
        cur = self._get_pending_115_uploads()
        if add:
            if fp_clean not in cur:
                cur.append(fp_clean)
                try:
                    pf.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
        else:
            if fp_clean in cur:
                cur = [x for x in cur if x != fp_clean]
                try:
                    pf.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass

    def run_retry_pending_115_uploads(self) -> Dict[str, Any]:
        """Retry uploading metadata/artwork/subtitles for 115 directories that previously failed upload."""
        pending = self._get_pending_115_uploads()
        if not pending:
            logger.info("[JavOrganizer] 当前没有待补传的 115 上传失败目录")
            return {"success": True, "total": 0, "message": "暂无待补传目录"}
        logger.info(f"[JavOrganizer] 开始一键补传 115 失败元数据/封面: 共 {len(pending)} 个目录")
        refresh_art = bool((self._config or {}).get("manual_rescrape_refresh_artwork", True))
        sync_emby = bool((self._config or {}).get("manual_rescrape_sync_emby", True))
        res = self.run_manual_rescrape_dirs(
            "\n".join(pending),
            refresh_artwork=refresh_art,
            sync_emby=sync_emby,
            force_scrape=False,
            in_place=True,
            fill_missing=False,
        )
        rem = len(self._get_pending_115_uploads())
        logger.info(f"[JavOrganizer] 115 失败补传任务结束: 剩余待补传目录 {rem} 个")
        return {"success": True, "remaining": rem, "detail": res}

    def _dest_on_exists_mode(self) -> str:
        raw = str(self._config.get("dest_on_exists", "rename_diff_size") or "rename_diff_size").strip().lower()
        return raw if raw in ("skip", "rename_diff_size", "rename", "move_dup", "overwrite", "verified_replace") else "skip"

    def _save_manual_status(self, **fields: Any) -> None:
        st = dict(getattr(self, "_manual_rescrape_status", {}) or {})
        st.update(fields)
        st["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._manual_rescrape_status = st
        try:
            p = getattr(self, "_data_dir", None)
            if p:
                (p / "manual_rescrape_status.json").write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def run_manual_rescrape_dirs(
        self,
        dirs_text: str,
        override_number: str = "",
        refresh_artwork: bool = True,
        sync_emby: bool = True,
        force_scrape: bool = True,
        forced_tag: str = "",
        on_exists: str = "skip",
        in_place: bool = False,
        in_place_mkdir: bool = False,
        sub_only: bool = False,
        fill_missing: bool = False,
        force_redownload_sub: bool = False,
    ) -> Dict[str, Any]:
        """Scan specified local or 115 directories and organize/route videos into target library with metadata, artwork & cleanup."""
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)

        raw_lines = [ln.strip() for ln in str(dirs_text or "").splitlines() if ln.strip()]
        if not raw_lines:
            return {"success": False, "message": "请输入至少一个待整理的目录或文件路径"}

        raw_oe = str(on_exists or "rename_diff_size").strip().lower()
        on_exists_mode = raw_oe if raw_oe in ("skip", "rename_diff_size", "rename", "move_dup", "refresh", "overwrite") else "skip"

        raw_min = self._config.get("cloud115_min_size_mb")
        min_mb = 50 if raw_min is None or raw_min == "" else max(0, int(raw_min))
        cloud_min_bytes = min_mb * 1024 * 1024
        local_min_bytes = 0 if (raw_min is None or raw_min == "") else min_mb * 1024 * 1024
        has_explicit_local_dest = any(
            str(self._config.get(k, "") or "").strip()
            for k in ("routing_rules", "target_115_root", "target_local_root")
        )
        default_local_mode = self._target_storage() == "local"
        preserve_suffix = bool(self._config.get("preserve_suffix", True))
        clean_empty = bool(self._config.get("cloud115_clean_empty", True))
        clean_junk = bool(self._config.get("cloud115_clean_junk", True))
        mirror_local = bool(self._config.get("mirror_local_media", True))

        results: List[Dict[str, Any]] = []
        with self._manual_rescrape_lock:
            sc: Optional[StorageChain] = None
            targets: List[Tuple[str, Optional[FileItem], FileItem, List[FileItem], bool, bool]] = []

            for raw_dir in raw_lines:
                clean_path = "/" + raw_dir.strip().strip("/")
                lp = Path(clean_path)
                local_found = self._scan_local_manual_targets(lp, min_bytes=local_min_bytes)
                if local_found:
                    for folder_clean, dir_fi, vid_fi, subs, is_single in local_found:
                        targets.append((folder_clean, dir_fi, vid_fi, subs, True, is_single))
                    continue

                if default_local_mode and lp.exists():
                    self._record_manual_outcome(
                        results,
                        "失败",
                        override_number.strip().upper() or PurePosixPath(clean_path).name,
                        "",
                        clean_path,
                        clean_path,
                        clean_path,
                        "no_video",
                        f"目录内未发现可整理的视频文件: {clean_path}",
                    )
                    continue

                if sc is None:
                    sc = StorageChain()
                item = None
                u115_found: List[Tuple[str, FileItem, FileItem, List[FileItem], bool]] = []
                with _U115_LOCK:
                    item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=clean_path + "/")) or sc.get_item(
                        FileItem(storage=self._cloud_storage_name(), path=clean_path)
                    )
                    if item:
                        u115_found = self._scan_u115_manual_targets(sc, item, clean_path, min_bytes=cloud_min_bytes)

                if u115_found:
                    for folder_clean, dir_fi, vid_fi, subs, is_single in u115_found:
                        targets.append((folder_clean, dir_fi, vid_fi, subs, False, is_single))
                    continue

                if lp.exists() or item:
                    self._record_manual_outcome(
                        results,
                        "失败",
                        override_number.strip().upper() or PurePosixPath(clean_path).name,
                        "",
                        clean_path,
                        clean_path,
                        clean_path,
                        "no_video",
                        f"目录内未发现可整理的视频文件: {clean_path}",
                    )
                else:
                    self._record_manual_outcome(
                        results,
                        "失败",
                        override_number.strip().upper() or PurePosixPath(clean_path).name,
                        "",
                        clean_path,
                        clean_path,
                        clean_path,
                        "not_found",
                        f"本地与 115 均未找到路径: {clean_path}",
                    )

            use_pipeline = (not sub_only) and not (override_number.strip() and len(targets) == 1) and (not fill_missing) and len(targets) > 1
            logger.info(
                f"[JavOrganizer] 启动手动整理入库: 共 {len(targets)} 个待处理视频 (forced_tag={forced_tag or 'auto'}, on_exists={on_exists_mode}, pipeline={'on' if use_pipeline else 'off'})"
            )
            self._save_manual_status(
                running=True,
                total=len(targets),
                done=0,
                ok=0,
                skipped=0,
                failed=0,
                current="",
                stop_reason="",
                target_dirs=str(dirs_text or "")[:120],
            )
            task_label = "仅下字幕" if sub_only else ("原地重刮(仅补缺)" if (in_place and fill_missing) else ("原地重刮" if in_place else "手动整理"))
            if targets:
                dirs_preview = raw_lines[0][:80] + (f" 等 {len(raw_lines)} 项" if len(raw_lines) > 1 else "")
                self._send_plugin_notify(
                    f"▶️ JavOrganizer 开始{task_label}任务",
                    f"• 待处理：{len(targets)} 部\n• 目标：{dirs_preview}",
                )

            override_clean = override_number.strip().upper()
            apply_override = bool(override_clean and len(targets) == 1)

            manual_delay = max(0.0, float((self._config or {}).get("manual_rescrape_delay", 0) or 0))
            if (fill_missing or in_place_mkdir) and not sub_only:
                in_place = True
            dir_files_cache: Dict[str, Tuple[List[str], List[str]]] = {}
            _MANUAL_STOP_EVENT.clear()
            old_t = _RT.pop("manual_resume_timer", None)
            if old_t is not None:
                try:
                    old_t.cancel()
                except Exception:
                    pass
            stop_reason = ""
            consecutive_115_fail = 0
            saved_resume_on_stop = False
            prefetch_pool: Optional[ThreadPoolExecutor] = (
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="javorg_prefetch") if use_pipeline else None
            )
            next_prefetched: Optional[Tuple[int, Any]] = None

            def _prefetch_one(t_idx: int) -> Tuple[Optional[ParsedFile], List[FileItem], Optional[JavMetadata], Optional[Exception]]:
                pf_src_folder, _, pf_video_item, pf_all_subs, _, pf_is_single = targets[t_idx]
                pf_folder_name = PurePosixPath(pf_src_folder).name
                try:
                    pf_parsed = parse_file(pf_video_item.path, extra_context=pf_folder_name)
                    if not pf_parsed:
                        pf_parsed = parse_file(f"{pf_folder_name}{PurePosixPath(pf_video_item.name).suffix or '.mp4'}")
                    if not pf_parsed:
                        return None, [], None, None
                    pf_subs = self._match_manual_sibling_subs(pf_video_item.name, pf_parsed.number, pf_all_subs, pf_is_single)
                    pf_parsed = self._enrich_parsed_from_mteam(pf_parsed)
                    self._apply_sibling_sub_badge(pf_parsed, pf_subs)
                    if forced_tag:
                        apply_forced_feature_tag(pf_parsed, forced_tag)
                    pf_meta = self._scrape_and_translate(pf_parsed, force_refresh=force_scrape)
                    return pf_parsed, pf_subs, pf_meta, None
                except Exception as pf_ex:
                    return None, [], None, pf_ex

            try:
                for idx, (src_folder, src_diritem, video_item, all_subs, is_local_source, is_single_video_dir) in enumerate(targets):
                    if _MANUAL_STOP_EVENT.is_set():
                        stop_reason = "用户手动取消/停止"
                        logger.info("[JavOrganizer] 收到手动停止信号，手动刮削任务已安全退出")
                        break
                    if not self._enabled:
                        stop_reason = "插件停用或配置保存重载，安全退出"
                        logger.info("[JavOrganizer] 插件已停用或重载，手动整理任务提前退出")
                        break
                    _ok_now = sum(1 for r in results if r.get("success"))
                    _sk_now = sum(1 for r in results if r.get("skipped"))
                    _fl_now = len(results) - _ok_now - _sk_now
                    _cur_name = PurePosixPath(video_item.path).name[:60]
                    self._save_manual_status(
                        running=True,
                        total=len(targets),
                        done=idx,
                        ok=_ok_now,
                        skipped=_sk_now,
                        failed=_fl_now,
                        current=_cur_name,
                    )
                    logger.info(f"[JavOrganizer] 手动整理进度 ({idx + 1}/{len(targets)}): {_cur_name}")

                    if fill_missing and not sub_only:
                        cached_dir = dir_files_cache.get(src_folder)
                        if cached_dir is None:
                            dir_fnames: List[str] = []
                            dir_subdirs: List[str] = []
                            if is_local_source:
                                lp_dir = Path(src_folder)
                                if lp_dir.is_dir():
                                    for lf in lp_dir.iterdir():
                                        if lf.is_file():
                                            dir_fnames.append(lf.name)
                                        elif lf.is_dir():
                                            dir_subdirs.append(lf.name.lower())
                            elif src_diritem and sc is not None:
                                with _U115_LOCK:
                                    for cf in (sc.list_files(src_diritem, recursion=False) or []):
                                        ctype = getattr(cf, "type", "")
                                        cname = str(getattr(cf, "name", "") or "")
                                        if ctype == "file":
                                            dir_fnames.append(cname)
                                        elif ctype == "dir":
                                            dir_subdirs.append(cname.lower())
                            cached_dir = (dir_fnames, dir_subdirs)
                            dir_files_cache[src_folder] = cached_dir
                        dir_fnames, dir_subdirs = cached_dir
                        cur_stem = PurePosixPath(video_item.path).stem
                        p_cur = parse_file(video_item.path, extra_context=PurePosixPath(src_folder).name)
                        cur_num = p_cur.number.upper() if p_cur else ""
                        has_nfo_f = False
                        has_poster_f = False
                        for fn in dir_fnames:
                            if fn.lower().endswith(".nfo"):
                                st_fn = fn[:-4]
                                if st_fn == cur_stem:
                                    has_nfo_f = True
                                elif cur_num:
                                    pf_n = parse_file(st_fn + ".mp4")
                                    if pf_n and pf_n.number.upper() == cur_num:
                                        has_nfo_f = True
                            else:
                                m_pf = re.match(r"^(.+)-poster\.(jpg|jpeg|png)$", fn, re.I)
                                if m_pf:
                                    st_fn = m_pf.group(1)
                                    if st_fn == cur_stem:
                                        has_poster_f = True
                                    elif cur_num:
                                        pf_p = parse_file(st_fn + ".mp4")
                                        if pf_p and pf_p.number.upper() == cur_num:
                                            has_poster_f = True
                        if has_nfo_f and has_poster_f:
                            need_ef_fill = False
                            if bool((self._config or {}).get("extrafanart_enabled", False)):
                                need_ef_fill = "extrafanart" not in dir_subdirs
                            if not need_ef_fill:
                                self._record_manual_outcome(
                                    results, "跳过", cur_num or cur_stem, "", video_item.path, video_item.path, src_folder, "fill_missing_skip", "已有 NFO 与封面，补缺跳过"
                                )
                                continue

                    if idx > 0:
                        wait_s = manual_delay if manual_delay > 0 else (0.5 if not is_local_source else 0.0)
                        if wait_s > 0:
                            if _MANUAL_STOP_EVENT.wait(wait_s):
                                stop_reason = "用户手动取消/停止"
                                logger.info("[JavOrganizer] 收到手动停止信号，手动刮削任务已安全退出")
                                break

                    src_folder_name = PurePosixPath(src_folder).name
                    prefetched_meta: Optional[JavMetadata] = None
                    used_prefetch = False
                    if prefetch_pool is not None and next_prefetched is not None and next_prefetched[0] == idx:
                        _, pf_fut = next_prefetched
                        next_prefetched = None
                        pf_parsed, pf_subs, pf_meta, pf_err = pf_fut.result()
                        if pf_err is not None:
                            logger.warning(f"[JavOrganizer] 预取刮削异常 ({src_folder_name})，回退主线程: {pf_err}")
                        else:
                            parsed = pf_parsed
                            sibling_subs = pf_subs
                            prefetched_meta = pf_meta
                            used_prefetch = True

                    if not used_prefetch:
                        parsed = parse_file(video_item.path, extra_context=src_folder_name)
                        if not parsed:
                            parsed = parse_file(f"{src_folder_name}{PurePosixPath(video_item.name).suffix or '.mp4'}")
                        if apply_override:
                            ov = parse_file(f"{override_clean}.mp4")
                            if parsed:
                                parsed.number = ov.number if ov else override_clean
                                if ov:
                                    parsed.category = ov.category
                            else:
                                parsed = ov or ParsedFile(
                                    raw_name=video_item.name,
                                    number=override_clean,
                                    category="censored",
                                    ext=PurePosixPath(video_item.name).suffix or ".mp4",
                                )

                    if not parsed:
                        msg = f"无法识别番号，请在“强制指定番号”中填写后重试: {video_item.name}"
                        self._record_manual_outcome(
                            results, "失败", src_folder_name, "", video_item.path, video_item.path, src_folder, "unrecognized", msg
                        )
                        continue

                    if not used_prefetch:
                        sibling_subs = self._match_manual_sibling_subs(video_item.name, parsed.number, all_subs, is_single_video_dir)
                        parsed = self._enrich_parsed_from_mteam(parsed)
                        self._apply_sibling_sub_badge(parsed, sibling_subs)
                        if forced_tag:
                            apply_forced_feature_tag(parsed, forced_tag)

                    old_stem = PurePosixPath(video_item.name).stem
                    use_crack_model = bool(self._config.get("watermark_crack_model", True))

                    # Branch 0A: 仅下载字幕（不重刮封面与 NFO，不移动改名）
                    if sub_only:
                        if sibling_subs and not force_redownload_sub:
                            self._record_manual_outcome(
                                results,
                                "跳过",
                                parsed.number,
                                "",
                                video_item.path,
                                video_item.path,
                                src_folder,
                                "fill_missing_sub_skip",
                                "已有同级字幕，跳过（如需重刷请开启「强制重下覆盖已有字幕」）",
                            )
                            continue
                        sub_finder = getattr(self, "_sub_finder", None)
                        if not sub_finder:
                            self._record_manual_outcome(
                                results, "失败", parsed.number, "", video_item.path, video_item.path, src_folder, "no_sub_finder", "字幕模块未初始化"
                            )
                            continue
                        local_video_p = Path(video_item.path) if is_local_source else None
                        exp_dur = probe_video_duration_sec(local_video_p) if (local_video_p and local_video_p.exists()) else None
                        cached_meta = self._scraper.get_cached(parsed.number)
                        if not exp_dur:
                            if cached_meta and getattr(cached_meta, "runtime", 0):
                                try:
                                    if int(cached_meta.runtime) > 0:
                                        exp_dur = float(int(cached_meta.runtime) * 60)
                                except Exception:
                                    pass
                        with tempfile.TemporaryDirectory(prefix="javsub_") as sub_tmp:
                            sub_res = sub_finder.find_and_prepare(
                                parsed=parsed,
                                out_dir=Path(sub_tmp),
                                stem=old_stem,
                                source_video=None if force_redownload_sub else local_video_p,
                                cid_provider=None if is_local_source else self._cid_provider(video_item),
                                expected_duration_sec=exp_dur,
                                skip_online_if_subbed=False if force_redownload_sub else None,
                                meta=cached_meta,
                            )
                            if not sub_res or not sub_res.local_path or not Path(sub_res.local_path).exists():
                                self._record_manual_outcome(
                                    results, "跳过", parsed.number, parsed.number, video_item.path, video_item.path, src_folder, "sub_not_found", f"未找到匹配中文字幕 ({parsed.number})"
                                )
                                continue
                            sub_file_p = Path(sub_res.local_path)
                            dest_sub_abs = f"{src_folder.rstrip('/')}/{sub_file_p.name}"
                            if is_local_source:
                                if force_redownload_sub:
                                    for old_s in sibling_subs or []:
                                        try:
                                            old_sp = Path(old_s.path if hasattr(old_s, "path") else str(old_s))
                                            if old_sp.is_file() and old_sp.suffix.lower() in {".srt", ".ass", ".ssa", ".vtt"}:
                                                old_sp.unlink()
                                        except Exception:
                                            pass
                                shutil.copy2(sub_file_p, Path(src_folder) / sub_file_p.name)
                            else:
                                if sc is None:
                                    sc = StorageChain()
                                with _U115_LOCK:
                                    u115_oper = self._get_cloud_oper(sc)
                                    target_dir = src_diritem or self._ensure_cloud_folder(sc, src_folder)
                                    if not u115_oper or not target_dir:
                                        self._record_manual_outcome(
                                            results, "失败", parsed.number, "", video_item.path, dest_sub_abs, src_folder, "upload_sub_failed", "115 未配置或无法定位目录"
                                        )
                                        continue
                                    if force_redownload_sub and sibling_subs:
                                        for old_s in sibling_subs:
                                            try:
                                                if hasattr(old_s, "fileid") or hasattr(old_s, "path"):
                                                    u115_oper.delete(old_s)
                                            except Exception as de:
                                                logger.warning(f"[JavOrganizer] 删除 115 旧字幕失败 ({getattr(old_s, 'name', '')}): {de}")
                                    upload_limit.upload(self, u115_oper.upload, target_dir, sub_file_p, sub_file_p.name)
                                if bool(self._config.get("mirror_local_media", True)) and src_folder.startswith("/媒体库"):
                                    try:
                                        mirror_p = Path(src_folder)
                                        if mirror_p.is_dir():
                                            if force_redownload_sub:
                                                for mf in list(mirror_p.iterdir()):
                                                    if mf.is_file() and mf.suffix.lower() in {".srt", ".ass", ".ssa", ".vtt"} and mf.name.startswith(old_stem):
                                                        mf.unlink()
                                            shutil.copy2(sub_file_p, mirror_p / sub_file_p.name)
                                    except Exception as me:
                                        logger.warning(f"[JavOrganizer] 本地镜像写入字幕失败 ({src_folder}): {me}")
                            action_tag = "重下覆盖" if (force_redownload_sub and sibling_subs) else "下载"
                            logger.info(f"[JavOrganizer] 仅{action_tag}字幕完成 ({parsed.number}): {dest_sub_abs} (source={sub_res.source})")
                            results.append({
                                "dir": src_folder,
                                "src": video_item.path,
                                "dest": dest_sub_abs,
                                "number": parsed.number,
                                "badges": [b for b in [sub_res.source] if b],
                                "success": True,
                                "refreshed": True,
                                "title_zh": f"字幕({sub_res.source})",
                                "plot_zh": "",
                                "cover_url": "",
                                "sources_used": [sub_res.source],
                            })
                        continue

                    try:
                        meta = prefetched_meta if used_prefetch else self._scrape_and_translate(parsed, force_refresh=force_scrape)
                    except SakuraUnavailable as exc:
                        self._record_manual_outcome(results, "失败", parsed.number, "", video_item.path,
                                                    video_item.path, src_folder, "network", str(exc))
                        continue
                    if not meta or meta.source == "local":
                        msg = f"未匹配到在线元数据 ({parsed.number})"
                        self._record_manual_outcome(
                            results, "失败", parsed.number, "", video_item.path, video_item.path, src_folder, "no_online_meta", msg
                        )
                        continue

                    # Overlap next item's scrape + Sakura translation with current item's 115 upload/move
                    if (
                        prefetch_pool is not None
                        and idx + 1 < len(targets)
                        and (next_prefetched is None or next_prefetched[0] != idx + 1)
                        and not _MANUAL_STOP_EVENT.is_set()
                        and self._enabled
                    ):
                        next_prefetched = (idx + 1, prefetch_pool.submit(_prefetch_one, idx + 1))

                    # Branch 0B: 原地重刮（更新封面、NFO 与字幕，不移动或改名视频）
                    if in_place:
                        orig_video_src = video_item.path
                        video_stem_folder = PurePosixPath(video_item.name).stem
                        if (
                            in_place_mkdir
                            and not is_single_video_dir
                            and video_stem_folder
                            and PurePosixPath(src_folder).name != video_stem_folder
                            and PurePosixPath(src_folder).name.upper() != parsed.number.upper()
                        ):
                            if not is_local_source:
                                if sc is None:
                                    sc = StorageChain()
                                sub_folder = f"{src_folder.rstrip('/')}/{video_stem_folder}"
                                with _U115_LOCK:
                                    u115_oper = self._get_cloud_oper(sc)
                                    sub_diritem = self._ensure_cloud_folder(sc, sub_folder)
                                    if u115_oper and sub_diritem:
                                        mv_ok = bool(u115_oper.move(video_item, Path(sub_folder), video_item.name))
                                        if not mv_ok:
                                            chk_dst = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=f"{sub_folder}/{video_item.name}"))
                                            if chk_dst:
                                                mv_ok = True
                                        if mv_ok:
                                            for sub_it in (sibling_subs or []):
                                                try:
                                                    u115_oper.move(sub_it, Path(sub_folder), sub_it.name)
                                                except Exception:
                                                    pass
                                            src_folder = sub_folder
                                            src_diritem = sub_diritem
                                            video_item = sc.get_item(
                                                FileItem(storage=self._cloud_storage_name(), path=f"{sub_folder}/{video_item.name}")
                                            ) or FileItem(
                                                storage=self._cloud_storage_name(),
                                                path=f"{sub_folder}/{video_item.name}",
                                                name=video_item.name,
                                                type="file",
                                                fileid=getattr(video_item, "fileid", None),
                                                pickcode=getattr(video_item, "pickcode", None),
                                                size=getattr(video_item, "size", None),
                                            )
                                            logger.info(f"[JavOrganizer] 原地重刮就地建子目录 ({parsed.number}): {video_item.path}")
                            else:
                                sub_dir = Path(src_folder) / video_stem_folder
                                try:
                                    sub_dir.mkdir(parents=True, exist_ok=True)
                                    src_lp = Path(video_item.path)
                                    dst_lp = sub_dir / src_lp.name
                                    if src_lp.exists() and not dst_lp.exists():
                                        shutil.move(str(src_lp), str(dst_lp))
                                    for sub_p in (sibling_subs or []):
                                        sp = Path(getattr(sub_p, "path", str(sub_p)))
                                        if sp.exists() and not (sub_dir / sp.name).exists():
                                            shutil.move(str(sp), str(sub_dir / sp.name))
                                    src_folder = str(sub_dir)
                                    video_item = FileItem(
                                        storage="local",
                                        type="file",
                                        path=str(dst_lp),
                                        name=dst_lp.name,
                                        basename=dst_lp.stem,
                                        extension=dst_lp.suffix.lstrip("."),
                                        size=dst_lp.stat().st_size if dst_lp.exists() else None,
                                    )
                                    logger.info(f"[JavOrganizer] 原地重刮就地建子目录 ({parsed.number}): {dst_lp}")
                                except Exception as mke:
                                    logger.warning(f"[JavOrganizer] 原地建子目录失败 ({parsed.number}): {mke}")

                        if not is_local_source:
                            if sc is None:
                                sc = StorageChain()
                            final_file_abs = self._post_process_item(
                                entry_type="手动重刮",
                                parsed=parsed,
                                source_video=None,
                                target_item=video_item,
                                target_diritem=src_diritem,
                                cloud_sibling_subs=sibling_subs,
                                refresh_artwork=refresh_artwork,
                                sync_emby=sync_emby,
                                pre_scraped_meta=meta,
                                replace_existing_115_meta=refresh_artwork,
                                src_path_override=orig_video_src,
                            ) or video_item.path
                        else:
                            local_dir_item = FileItem(storage="local", type="dir", path=src_folder, name=PurePosixPath(src_folder).name)
                            final_file_abs = self._post_process_item(
                                entry_type="手动重刮",
                                parsed=parsed,
                                source_video=Path(video_item.path),
                                target_item=video_item,
                                target_diritem=local_dir_item,
                                cloud_sibling_subs=[],
                                refresh_artwork=refresh_artwork,
                                sync_emby=sync_emby,
                                pre_scraped_meta=meta,
                                replace_existing_115_meta=refresh_artwork,
                                src_path_override=orig_video_src,
                            ) or video_item.path
                        badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
                        results.append({
                            "dir": src_folder,
                            "src": video_item.path,
                            "dest": final_file_abs,
                            "number": parsed.number,
                            "badges": badges,
                            "success": True,
                            "refreshed": True,
                            "title_zh": meta.display_title,
                            "plot_zh": meta.display_plot[:120],
                            "cover_url": meta.cover_url,
                            "sources_used": meta.sources_used,
                        })
                        continue

                    default_root = (
                        str(self._config.get("target_local_root") or self._default_target_root())
                        if (is_local_source and self._target_storage() == "local")
                        else self._default_target_root()
                    )
                    dest_folder, dest_file_abs, _ = build_target_paths(
                        parsed=parsed,
                        default_root=default_root,
                        raw_rules=self._routing_rules_text(),
                        preserve_suffix=preserve_suffix,
                        meta=meta,
                        **self._naming_kwargs(),
                    )
                    if is_local_source and self._target_storage() == "local" and not has_explicit_local_dest:
                        dest_folder = src_folder
                        dest_file_abs = str(Path(src_folder) / PurePosixPath(dest_file_abs).name)
                    dest_name = PurePosixPath(dest_file_abs).name
                    dest_stem = PurePosixPath(dest_file_abs).stem

                    # Branch A: 115 source -> 115 target library
                    if not is_local_source:
                        if sc is None:
                            sc = StorageChain()
                        same_dir = src_folder.rstrip("/") == dest_folder.rstrip("/")
                        target_video_item: Optional[FileItem] = None
                        dest_dir_item: Optional[FileItem] = None
                        moved_subs: List[FileItem] = []
                        conflict_err = ""
                        refreshed_only = False

                        with _U115_LOCK:
                            u115_oper = self._get_cloud_oper(sc)
                            if not u115_oper:
                                conflict_err = "u115_not_configured"
                            elif same_dir:
                                dest_dir_item = src_diritem or self._ensure_cloud_folder(sc, dest_folder)
                                src_entries = sc.list_files(dest_dir_item, recursion=False)
                                if src_entries is None:
                                    raise RuntimeError("来源目录查询失败")
                                conflict_item = (
                                    next(
                                        (
                                            it for it in src_entries
                                            if it.name == dest_name and getattr(it, "fileid", None) != getattr(video_item, "fileid", None)
                                        ),
                                        None,
                                    )
                                    if video_item.name != dest_name
                                    else None
                                )
                                same_dir_rename_skip = ""
                                if conflict_item is not None and on_exists_mode in ("rename_diff_size", "rename"):
                                    same_existing = {
                                        it.name: it
                                        for it in src_entries
                                        if getattr(it, "fileid", None) != getattr(video_item, "fileid", None)
                                    }
                                    resolved_same, skip_same, _ = self._resolve_dest_rename_candidate(
                                        dest_name,
                                        self._item_size(video_item),
                                        on_exists_mode,
                                        lambda nm, _ex=same_existing: (nm in _ex, self._item_size(_ex.get(nm))),
                                        quality_tag=self._extract_quality_label(video_item.name or video_item.path, parsed),
                                    )
                                    if resolved_same:
                                        dest_name = resolved_same
                                        dest_stem = PurePosixPath(dest_name).stem
                                        dest_file_abs = f"{dest_folder.rstrip('/')}/{dest_name}"
                                        conflict_item = None
                                    else:
                                        same_dir_rename_skip = skip_same or "dest_exists_same_size"

                                if conflict_item is not None and on_exists_mode == "skip":
                                    conflict_err = "dest_exists"
                                elif conflict_item is not None and on_exists_mode == "move_dup":
                                    moved_115 = self._move_115_dup_to_dir(sc, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                    conflict_err = "moved_to_dup_dir" if moved_115 else "dest_exists"
                                elif conflict_item is not None and same_dir_rename_skip:
                                    if on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                        moved_115 = self._move_115_dup_to_dir(sc, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                        conflict_err = "moved_to_dup_dir" if moved_115 else same_dir_rename_skip
                                    else:
                                        conflict_err = same_dir_rename_skip
                                elif conflict_item is not None and on_exists_mode == "refresh":
                                    target_video_item = conflict_item
                                    refreshed_only = True
                                    logger.info(f"[JavOrganizer] 手动整理目标已存在，仅刷新 115 元数据与角标 ({parsed.number}): {dest_file_abs}")
                                elif video_item.name != dest_name:
                                    if conflict_item is not None and on_exists_mode == "overwrite":
                                        logger.info(f"[JavOrganizer] 手动整理覆盖删除 115 原文件 ({parsed.number}): {dest_file_abs}")
                                        if u115_oper.delete(conflict_item):
                                            time.sleep(1.5)
                                    u115_oper.rename(video_item, dest_name)
                                    verified = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=dest_file_abs))
                                    if not same_cloud_file(video_item, verified):
                                        conflict_err = "rename_failed"
                                    else:
                                        used_sub_names: set[str] = set()
                                        for sub_item in sibling_subs:
                                            sub_ext = Path(sub_item.name).suffix.lower()
                                            sub_new_name = subtitle_name(dest_stem, sub_item.name)
                                            if sub_new_name in used_sub_names or any(
                                                it.name == sub_new_name and getattr(it, "fileid", None) != getattr(sub_item, "fileid", None)
                                                for it in src_entries
                                            ):
                                                continue
                                            if sub_item.name != sub_new_name:
                                                if u115_oper.rename(sub_item, sub_new_name):
                                                    used_sub_names.add(sub_new_name)
                                                    moved_subs.append(
                                                        FileItem(
                                                            storage=self._cloud_storage_name(),
                                                            type="file",
                                                            path=f"{dest_folder}/{sub_new_name}",
                                                            name=sub_new_name,
                                                            fileid=getattr(sub_item, "fileid", None),
                                                        )
                                                    )
                                            else:
                                                used_sub_names.add(sub_new_name)
                                                moved_subs.append(sub_item)
                                        if old_stem != dest_stem:
                                            refreshed_entries = sc.list_files(dest_dir_item, recursion=False) or []
                                            self._cleanup_115_old_entries(u115_oper, refreshed_entries, old_stem=old_stem, clean_junk=clean_junk)
                                        target_video_item = verified
                                else:
                                    target_video_item = video_item
                                    moved_subs = list(sibling_subs)
                            else:
                                dest_dir_item = self._ensure_cloud_folder(sc, dest_folder)
                                if not dest_dir_item:
                                    conflict_err = "cannot_create_115_dir"
                                else:
                                    listing = sc.list_files(dest_dir_item, recursion=False)
                                    if listing is None:
                                        raise RuntimeError("目标目录查询失败")
                                    dest_existing = {it.name: it for it in listing}
                                    conflict_dest = dest_existing.get(dest_name) or (
                                        dest_existing.get(video_item.name) if video_item.name != dest_name else None
                                    )
                                    rename_skip_reason = ""
                                    if conflict_dest is not None and on_exists_mode in ("rename_diff_size", "rename"):
                                        resolved_115, skip_reason_115, _ = self._resolve_dest_rename_candidate(
                                            dest_name,
                                            self._item_size(video_item),
                                            on_exists_mode,
                                            lambda nm, _ex=dest_existing: (nm in _ex, self._item_size(_ex.get(nm))),
                                            quality_tag=self._extract_quality_label(video_item.name or video_item.path, parsed),
                                        )
                                        if resolved_115:
                                            dest_name = resolved_115
                                            dest_stem = PurePosixPath(dest_name).stem
                                            dest_file_abs = f"{dest_folder.rstrip('/')}/{dest_name}"
                                        else:
                                            rename_skip_reason = skip_reason_115 or "dest_exists_same_size"

                                    if conflict_dest is not None and on_exists_mode == "skip":
                                        conflict_err = "dest_exists"
                                    elif conflict_dest is not None and on_exists_mode == "move_dup":
                                        moved_115 = self._move_115_dup_to_dir(sc, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                        conflict_err = "moved_to_dup_dir" if moved_115 else "dest_exists"
                                    elif conflict_dest is not None and rename_skip_reason:
                                        if on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                            moved_115 = self._move_115_dup_to_dir(sc, u115_oper, video_item, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                            conflict_err = "moved_to_dup_dir" if moved_115 else rename_skip_reason
                                        else:
                                            conflict_err = rename_skip_reason
                                    elif conflict_dest is not None and on_exists_mode == "refresh":
                                        target_video_item = conflict_dest
                                        refreshed_only = True
                                        logger.info(f"[JavOrganizer] 手动整理目标已存在，仅刷新 115 元数据与角标 ({parsed.number}): {conflict_dest.path}")
                                    else:
                                        if conflict_dest is not None and on_exists_mode == "overwrite":
                                            for c_name in list(dict.fromkeys([dest_name, video_item.name])):
                                                c_it = dest_existing.get(c_name)
                                                if c_it is not None:
                                                    logger.info(f"[JavOrganizer] 手动整理覆盖删除 115 目标文件 ({parsed.number}): {c_it.path}")
                                                    if u115_oper.delete(c_it):
                                                        time.sleep(1.5)
                                                    dest_existing.pop(c_name, None)
                                        src_gone = False
                                        sname_now = self._cloud_storage_name()
                                        if sc.get_item(FileItem(storage=sname_now, path=video_item.path)) is None:
                                            p_it = sc.get_item(FileItem(storage=sname_now, path=src_folder))
                                            if p_it is None:
                                                src_gone = True
                                            else:
                                                try:
                                                    p_names = {getattr(x, "name", "") for x in (sc.list_files(p_it, recursion=False) or [])}
                                                    src_gone = video_item.name not in p_names
                                                except Exception:
                                                    src_gone = False
                                        if src_gone:
                                            conflict_err = "already_moved"
                                        else:
                                            moved_file_abs = dest_file_abs
                                            u115_oper.move(video_item, Path(dest_folder), dest_name)
                                            verified = sc.get_item(FileItem(storage=sname_now, path=dest_file_abs))
                                            if not verified and dest_name != video_item.name:
                                                moved_file_abs = f"{dest_folder}/{video_item.name}"
                                                verified = sc.get_item(FileItem(storage=sname_now, path=moved_file_abs))
                                            if not same_cloud_file(video_item, verified):
                                                conflict_err = "unverified_move"
                                            else:
                                                dest_stem = Path(moved_file_abs).stem
                                        if not conflict_err:
                                            if mirror_local and is_in_mirror_root(dest_folder, self._config) and is_in_mirror_root(src_folder, self._config):
                                                local_src = Path(src_folder)
                                                if local_src.is_dir():
                                                    for lsub in sorted(local_src.iterdir()):
                                                        if lsub.is_file() and lsub.name in {x.name for x in sibling_subs}:
                                                            target_sub = Path(dest_folder) / subtitle_name(dest_stem, lsub.name)
                                                            if not target_sub.exists():
                                                                Path(dest_folder).mkdir(parents=True, exist_ok=True)
                                                                shutil.copy2(lsub, target_sub)
                                            used_sub_names = set()
                                            for sub_item in sibling_subs:
                                                sub_ext = Path(sub_item.name).suffix.lower()
                                                sub_new_name = subtitle_name(dest_stem, sub_item.name)
                                                if sub_new_name in used_sub_names or sub_new_name in dest_existing:
                                                    continue
                                                sub_ok = u115_oper.move(sub_item, Path(dest_folder), sub_new_name)
                                                if sub_ok:
                                                    used_sub_names.add(sub_new_name)
                                                    moved_sub = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=f"{dest_folder}/{sub_new_name}")) or FileItem(
                                                        storage=self._cloud_storage_name(), type="file", path=f"{dest_folder}/{sub_new_name}", name=sub_new_name
                                                    )
                                                    moved_subs.append(moved_sub)
                                                    if mirror_local and is_in_mirror_root(dest_folder, self._config):
                                                        local_sub = Path(dest_folder) / sub_new_name
                                                        if not local_sub.exists():
                                                            try:
                                                                Path(dest_folder).mkdir(parents=True, exist_ok=True)
                                                                dl = sc.download_file(moved_sub, Path(dest_folder))
                                                                if dl and Path(dl).exists() and Path(dl) != local_sub:
                                                                    shutil.move(str(dl), str(local_sub))
                                                            except Exception:
                                                                pass
                                            target_video_item = verified

                        if conflict_err or not target_video_item or not dest_dir_item:
                            reason = conflict_err or "move_failed"
                            is_skip = reason in ("dest_exists", "dest_exists_same_size", "moved_to_dup_dir", "already_moved")
                            if reason == "moved_to_dup_dir":
                                msg = f"目标已存在同体积文件，已移至指定目录: {self._config.get('dup_move_dir', '')}"
                            elif reason == "already_moved":
                                msg = f"源文件已被其他任务整理移走，跳过: {video_item.path}"
                            elif is_skip:
                                msg = f"目标文件已存在，跳过防止覆盖: {dest_file_abs}"
                            else:
                                msg = f"115 文件迁移失败 ({reason}): {video_item.path} -> {dest_file_abs}"
                            self._record_manual_outcome(
                                results,
                                "跳过" if is_skip else "失败",
                                parsed.number,
                                meta.display_title,
                                video_item.path,
                                dest_file_abs,
                                src_folder,
                                reason,
                                msg,
                            )
                            if not is_skip and reason in ("cannot_create_115_dir", "move_failed", "upload_failed"):
                                consecutive_115_fail += 1
                                cd_sec = self._detect_115_risk_cooldown()
                                if cd_sec > 0 or consecutive_115_fail >= 3:
                                    stop_reason = (
                                        f"触发 115 风控冷却（剩余约 {cd_sec} 秒），已自动停止"
                                        if cd_sec > 0
                                        else f"连续 {consecutive_115_fail} 部 115 操作失败（{reason}），已自动停止保护"
                                    )
                                    logger.warning(f"[JavOrganizer] {stop_reason}")
                                    ok_now = sum(1 for r in results if r.get("success"))
                                    sk_now = sum(1 for r in results if r.get("skipped"))
                                    fl_now = len(results) - ok_now - sk_now
                                    start_rem_idx = max(0, idx - max(0, consecutive_115_fail - 1))
                                    rem_paths = [t[2].path for t in targets[start_rem_idx:]]
                                    auto_note = ""
                                    if rem_paths and hasattr(self, "_data_dir"):
                                        try:
                                            resume_payload = {
                                                "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                                "remaining_paths": rem_paths,
                                                "kwargs": {
                                                    "override_number": override_number,
                                                    "refresh_artwork": refresh_artwork,
                                                    "sync_emby": sync_emby,
                                                    "force_scrape": force_scrape,
                                                    "forced_tag": forced_tag,
                                                    "on_exists": on_exists,
                                                    "in_place": in_place,
                                                    "in_place_mkdir": in_place_mkdir,
                                                    "sub_only": sub_only,
                                                    "fill_missing": fill_missing,
                                                    "force_redownload_sub": force_redownload_sub,
                                                },
                                            }
                                            (self._data_dir / "manual_rescrape_resume.json").write_text(
                                                json.dumps(resume_payload, ensure_ascii=False), encoding="utf-8"
                                            )
                                            saved_resume_on_stop = True
                                        except Exception:
                                            pass
                                    if cd_sec > 0 and rem_paths:
                                        wait_resume = cd_sec + 1800
                                        eta_resume = (datetime.now() + timedelta(seconds=wait_resume)).strftime("%H:%M")
                                        t_res = threading.Timer(wait_resume, self.run_resume_manual_rescrape, kwargs={"auto_triggered": True})
                                        t_res.daemon = True
                                        t_res.start()
                                        _RT["manual_resume_timer"] = t_res
                                        auto_note = f"\n• 自动续跑：已预约于 {eta_resume}（冷却结束再等 30 分钟）自动接着跑剩余 {len(rem_paths)} 部（发 /stopmanual 可取消）"
                                    elif rem_paths:
                                        auto_note = f"\n• 续跑提示：剩余 {len(rem_paths)} 部已保存断点，冷却后发 /resumemanual 即可一键接着跑"
                                    self._notify_115_risk_cooldown(
                                        "手动整理",
                                        cd_sec,
                                        f"• 当前进度：{len(results)} / {len(targets)}（成功 {ok_now} · 跳过 {sk_now} · 失败 {fl_now}）\n• 停在影片：{PurePosixPath(video_item.path).name}{auto_note}",
                                    )
                                    break
                            elif is_skip:
                                consecutive_115_fail = 0
                            continue
                        consecutive_115_fail = 0

                        if not refreshed_only and same_dir and old_stem != dest_stem and mirror_local and is_in_mirror_root(src_folder, self._config):
                            local_dir = Path(src_folder)
                            if local_dir.is_dir():
                                for lsub in list(local_dir.iterdir()):
                                    if lsub.is_file() and lsub.suffix.lower() in SUB_EXTS and lsub.name.startswith(old_stem):
                                        t_sub = local_dir / subtitle_name(dest_stem, lsub.name)
                                        if not t_sub.exists():
                                            lsub.rename(t_sub)
                                self._cleanup_local_old_prefix(local_dir, old_stem=old_stem, remove_strm=True)

                        final_file_abs = self._post_process_item(
                            entry_type="手动整理",
                            parsed=parsed,
                            source_video=None,
                            target_item=target_video_item,
                            target_diritem=dest_dir_item,
                            cloud_sibling_subs=moved_subs,
                            refresh_artwork=refresh_artwork,
                            sync_emby=sync_emby,
                            pre_scraped_meta=meta,
                            replace_existing_115_meta=True,
                            src_path_override=video_item.path,
                        )
                        final_folder = "/" + str(PurePosixPath(final_file_abs).parent).strip("/")

                        if not refreshed_only and src_folder.rstrip("/") != final_folder.rstrip("/"):
                            with _U115_LOCK:
                                u115_oper = self._get_cloud_oper(sc)
                                if u115_oper and src_diritem:
                                    try:
                                        rem = stable_listing(sc, src_diritem)
                                        if (
                                            clean_empty
                                            and not self._is_protected_manual_dir(src_folder)
                                            and is_cleanable_manual_source_dir(src_diritem.name, rem)
                                        ):
                                            if u115_oper.delete(src_diritem):
                                                time.sleep(1.5)
                                                logger.info(f"[JavOrganizer] 手动整理已清理 115 旧源目录: {src_folder}")
                                        else:
                                            self._cleanup_115_old_entries(u115_oper, rem or [], old_stem=old_stem, clean_junk=clean_junk)
                                    except Exception:
                                        pass
                            if mirror_local and is_in_mirror_root(src_folder, self._config):
                                local_src = Path(src_folder)
                                if local_src.is_dir():
                                    if self._is_cleanable_local_dir(local_src, keep_names={f"{old_stem}.strm"}):
                                        shutil.rmtree(local_src, ignore_errors=True)
                                        logger.info(f"[JavOrganizer] 手动整理已清理旧本地镜像目录: {src_folder}")
                                    else:
                                        self._cleanup_local_old_prefix(local_src, old_stem=old_stem, remove_strm=True)

                        badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
                        results.append(
                            {
                                "dir": final_folder,
                                "src": video_item.path,
                                "dest": final_file_abs,
                                "number": parsed.number,
                                "badges": badges,
                                "success": True,
                                "refreshed": refreshed_only,
                                "title_zh": meta.display_title,
                                "plot_zh": meta.display_plot[:120],
                                "cover_url": meta.cover_url,
                                "sources_used": meta.sources_used,
                            }
                        )
                        continue

                    # Branch B: Local source -> 115 target library (keep local source safe for seeding)
                    src_local_path = Path(video_item.path)
                    if self._target_storage() != "local":
                        if sc is None:
                            sc = StorageChain()
                        prepared = None
                        uploaded_item: Optional[FileItem] = None
                        dest_dir_item = None
                        err_reason = ""
                        refreshed_only = False
                        with _U115_LOCK:
                            existing_115 = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=dest_file_abs))
                            if existing_115 and on_exists_mode == "skip":
                                err_reason = "dest_exists"
                            elif existing_115 and on_exists_mode == "move_dup":
                                moved_dup = self._move_local_dup_to_dir(src_local_path, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                err_reason = "moved_to_dup_dir" if moved_dup else "dest_exists"
                            elif existing_115 and on_exists_mode == "refresh":
                                dest_dir_item = self._ensure_cloud_folder(sc, dest_folder)
                                if not dest_dir_item:
                                    err_reason = "cannot_create_115_dir"
                                else:
                                    uploaded_item = existing_115
                                    refreshed_only = True
                                    logger.info(f"[JavOrganizer] 手动整理 115 目标已存在，仅刷新元数据与角标 ({parsed.number}): {dest_file_abs}")
                            else:
                                if existing_115 and on_exists_mode == "overwrite":
                                    u115_oper = self._get_cloud_oper(sc)
                                    if u115_oper:
                                        logger.info(f"[JavOrganizer] 手动整理覆盖删除 115 原文件 ({parsed.number}): {dest_file_abs}")
                                        if u115_oper.delete(existing_115):
                                            time.sleep(1.5)
                                dest_dir_item = self._ensure_cloud_folder(sc, dest_folder)
                                if not dest_dir_item:
                                    err_reason = "cannot_create_115_dir"
                                elif existing_115 and on_exists_mode in ("rename_diff_size", "rename"):
                                    dest_existing = {it.name: it for it in (sc.list_files(dest_dir_item, recursion=False) or [])}
                                    if dest_name not in dest_existing:
                                        dest_existing[dest_name] = existing_115
                                    resolved_name, skip_reason, _ = self._resolve_dest_rename_candidate(
                                        dest_name,
                                        self._local_file_size(src_local_path),
                                        on_exists_mode,
                                        lambda nm, _ex=dest_existing: (nm in _ex, self._item_size(_ex.get(nm))),
                                        quality_tag=self._extract_quality_label(src_local_path.name, parsed),
                                    )
                                    if not resolved_name:
                                        if on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                            moved_dup = self._move_local_dup_to_dir(src_local_path, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                            err_reason = "moved_to_dup_dir" if moved_dup else (skip_reason or "dest_exists")
                                        else:
                                            err_reason = skip_reason or "dest_exists"
                                    else:
                                        dest_name = resolved_name
                                        dest_stem = PurePosixPath(dest_name).stem
                                        dest_file_abs = f"{dest_folder.rstrip('/')}/{dest_name}"
                                        logger.info(f"[JavOrganizer] 手动整理上传本地影片到 115: {src_local_path.name} -> {dest_file_abs}")
                                        prepared = pipeline.during_upload(self, src_local_path, parsed, meta, dest_name)
                                        uploaded_item = upload_limit.upload(self, sc.upload_file, dest_dir_item, src_local_path, dest_name) or sc.get_item(
                                            FileItem(storage=self._cloud_storage_name(), path=dest_file_abs)
                                        )
                                        if not uploaded_item:
                                            pipeline.cancel_prepared(prepared)
                                            err_reason = "upload_failed"
                                else:
                                    prepared = pipeline.during_upload(self, src_local_path, parsed, meta, dest_name)
                                    logger.info(f"[JavOrganizer] 手动整理上传本地影片到 115: {src_local_path.name} -> {dest_file_abs}")
                                    uploaded_item = upload_limit.upload(self, sc.upload_file, dest_dir_item, src_local_path, dest_name) or sc.get_item(
                                        FileItem(storage=self._cloud_storage_name(), path=dest_file_abs)
                                    )
                                    if not uploaded_item:
                                        pipeline.cancel_prepared(prepared)
                                        err_reason = "upload_failed"
                        if err_reason or not uploaded_item or not dest_dir_item:
                            reason = err_reason or "upload_failed"
                            is_skip = reason in ("dest_exists", "dest_exists_same_size", "moved_to_dup_dir", "already_moved")
                            msg = (
                                f"目标文件已存在，跳过防止覆盖: {dest_file_abs}"
                                if is_skip
                                else f"上传 115 失败 ({reason}): {dest_file_abs}"
                            )
                            self._record_manual_outcome(
                                results,
                                "跳过" if is_skip else "失败",
                                parsed.number,
                                meta.display_title,
                                str(src_local_path),
                                dest_file_abs,
                                src_folder,
                                reason,
                                msg,
                            )
                            continue

                        final_file_abs = self._post_process_item(
                            entry_type="手动整理",
                            parsed=parsed,
                            source_video=src_local_path,
                            target_item=uploaded_item,
                            target_diritem=dest_dir_item,
                            prepared=pipeline.collect(prepared),
                            refresh_artwork=refresh_artwork,
                            sync_emby=sync_emby,
                            pre_scraped_meta=meta,
                            replace_existing_115_meta=True,
                            src_path_override=str(src_local_path),
                        )
                        final_folder = "/" + str(PurePosixPath(final_file_abs).parent).strip("/")
                        badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
                        results.append(
                            {
                                "dir": final_folder,
                                "src": str(src_local_path),
                                "dest": final_file_abs,
                                "number": parsed.number,
                                "badges": badges,
                                "success": True,
                                "refreshed": refreshed_only,
                                "title_zh": meta.display_title,
                                "plot_zh": meta.display_plot[:120],
                                "cover_url": meta.cover_url,
                                "sources_used": meta.sources_used,
                            }
                        )
                        continue

                    # Branch C: Local source -> Local target library
                    same_local_dir = Path(src_folder).resolve() == Path(dest_folder).resolve()
                    dst_local_path = Path(dest_file_abs)
                    local_transfer_mode = "exists"
                    refreshed_only = False
                    is_same_file_rename_noop = same_local_dir and src_local_path.name == dst_local_path.name
                    dest_occupied = (not is_same_file_rename_noop) and (dst_local_path.exists() or dst_local_path.is_symlink())
                    dup_in_lib = None
                    if not dest_occupied:
                        dup_in_lib = self._find_local_library_same_num_same_size(
                            parsed.number, self._local_file_size(src_local_path), exclude_path=src_local_path
                        )
                    if dest_occupied or dup_in_lib is not None:
                        conflict_show = dest_file_abs if dest_occupied else str(dup_in_lib)
                        if dup_in_lib is not None and on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                            moved_dup = self._move_local_dup_to_dir(src_local_path, parsed_number=parsed.number, sibling_subs=sibling_subs)
                            msg = f"库内已存在同番号同体积视频，已移至指定目录: {moved_dup or conflict_show}"
                            self._record_manual_outcome(
                                results, "跳过", parsed.number, meta.display_title, str(src_local_path), moved_dup or conflict_show, src_folder, "moved_to_dup_dir" if moved_dup else "dest_exists_same_size", msg
                            )
                            continue
                        if on_exists_mode == "skip" or (dup_in_lib is not None and on_exists_mode == "rename_diff_size"):
                            msg = (
                                f"目标文件已存在，跳过防止重复: {conflict_show}"
                                if dest_occupied
                                else f"库内已存在同番号同体积视频，跳过防止重复: {conflict_show}"
                            )
                            self._record_manual_outcome(
                                results, "跳过", parsed.number, meta.display_title, str(src_local_path), conflict_show, src_folder, "dest_exists_same_size" if dup_in_lib else "dest_exists", msg
                            )
                            continue
                        if on_exists_mode == "move_dup":
                            moved_dup = self._move_local_dup_to_dir(src_local_path, parsed_number=parsed.number, sibling_subs=sibling_subs)
                            msg = (
                                f"目标已存在，已将重复源文件移至: {moved_dup}"
                                if moved_dup
                                else f"目标已存在且未配置「重复文件移至目录」，跳过: {conflict_show}"
                            )
                            self._record_manual_outcome(
                                results, "跳过", parsed.number, meta.display_title, str(src_local_path), moved_dup or conflict_show, src_folder, "moved_to_dup_dir" if moved_dup else "dest_exists", msg
                            )
                            continue
                        if dest_occupied and on_exists_mode == "refresh":
                            refreshed_only = True
                            logger.info(f"[JavOrganizer] 手动整理目标已存在，仅刷新本地元数据与角标 ({parsed.number}): {dest_file_abs}")
                        elif on_exists_mode == "overwrite":
                            try:
                                same_inode = src_local_path.resolve() == dst_local_path.resolve()
                            except OSError:
                                same_inode = False
                            if not same_inode:
                                logger.info(f"[JavOrganizer] 手动整理覆盖删除原本地文件 ({parsed.number}): {dest_file_abs}")
                                dst_local_path.unlink()
                        elif on_exists_mode in ("rename_diff_size", "rename"):
                            def _lookup_local(nm: str) -> Tuple[bool, Optional[int]]:
                                cand = dst_local_path.parent / nm
                                if not (cand.exists() or cand.is_symlink()):
                                    return False, None
                                return True, self._local_file_size(cand)

                            resolved_name, skip_reason, _ = self._resolve_dest_rename_candidate(
                                dst_local_path.name,
                                self._local_file_size(src_local_path),
                                on_exists_mode,
                                _lookup_local,
                                quality_tag=self._extract_quality_label(src_local_path.name, parsed),
                            )
                            if not resolved_name:
                                if on_exists_mode == "rename_diff_size" and str(self._config.get("dup_move_dir") or "").strip():
                                    moved_dup = self._move_local_dup_to_dir(src_local_path, parsed_number=parsed.number, sibling_subs=sibling_subs)
                                    msg = f"目标文件已存在且大小相同，已移至指定目录: {moved_dup or dest_file_abs}"
                                    self._record_manual_outcome(
                                        results, "跳过", parsed.number, meta.display_title, str(src_local_path), moved_dup or dest_file_abs, src_folder, "moved_to_dup_dir" if moved_dup else "dest_exists_same_size", msg
                                    )
                                    continue
                                msg = f"目标文件已存在且大小相同，跳过整理: {dest_file_abs}"
                                self._record_manual_outcome(
                                    results, "跳过", parsed.number, meta.display_title, str(src_local_path), dest_file_abs, src_folder, skip_reason or "dest_exists_same_size", msg
                                )
                                continue
                            dest_name = resolved_name
                            dest_stem = PurePosixPath(dest_name).stem
                            dst_local_path = dst_local_path.parent / dest_name
                            dest_file_abs = str(dst_local_path)

                    if not refreshed_only:
                        if same_local_dir:
                            if src_local_path.name != dst_local_path.name:
                                shutil.move(str(src_local_path), str(dst_local_path))
                                local_transfer_mode = "move"
                                for sub_item in sibling_subs:
                                    sp = Path(sub_item.path)
                                    t_sub = dst_local_path.parent / subtitle_name(dest_stem, sp.name)
                                    if sp.exists() and not t_sub.exists():
                                        shutil.move(str(sp), str(t_sub))
                                if old_stem != dest_stem:
                                    self._cleanup_local_old_prefix(dst_local_path.parent, old_stem=old_stem, remove_strm=True)
                            else:
                                local_transfer_mode = "same"
                        else:
                            local_transfer_mode = self._transfer_local_file(src_local_path, dst_local_path, mode=self._local_transfer_mode())
                            for sub_item in sibling_subs:
                                sp = Path(sub_item.path)
                                t_sub = dst_local_path.parent / subtitle_name(dest_stem, sp.name)
                                if sp.exists() and not t_sub.exists():
                                    if local_transfer_mode == "move":
                                        shutil.move(str(sp), str(t_sub))
                                    else:
                                        shutil.copy2(str(sp), str(t_sub))

                    dest_local_dir_item = FileItem(storage="local", type="dir", path=dest_folder, name=dst_local_path.parent.name)
                    dest_local_file_item = FileItem(
                        storage="local",
                        type="file",
                        path=dest_file_abs,
                        name=dst_local_path.name,
                        basename=dst_local_path.stem,
                        extension=dst_local_path.suffix.lstrip("."),
                        size=dst_local_path.stat().st_size if dst_local_path.exists() else None,
                    )
                    sub_lookup_video = dst_local_path if (refreshed_only or same_local_dir or local_transfer_mode == "move") else src_local_path
                    final_file_abs = self._post_process_item(
                        entry_type="手动整理",
                        parsed=parsed,
                        source_video=sub_lookup_video,
                        target_item=dest_local_file_item,
                        target_diritem=dest_local_dir_item,
                        refresh_artwork=refresh_artwork,
                        sync_emby=sync_emby,
                        pre_scraped_meta=meta,
                        src_path_override=str(src_local_path),
                    )
                    final_folder = str(Path(final_file_abs).parent)

                    if not refreshed_only and not same_local_dir and local_transfer_mode == "move":
                        src_dir_p = Path(src_folder)
                        if clean_empty and self._is_cleanable_local_dir(src_dir_p, keep_names={f"{old_stem}.strm"}):
                            shutil.rmtree(src_dir_p, ignore_errors=True)
                            logger.info(f"[JavOrganizer] 手动整理已清理本地旧源目录: {src_folder}")
                        elif old_stem != dest_stem:
                            self._cleanup_local_old_prefix(src_dir_p, old_stem=old_stem, remove_strm=True)

                    badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
                    results.append(
                        {
                            "dir": final_folder,
                            "src": str(src_local_path),
                            "dest": final_file_abs,
                            "number": parsed.number,
                            "badges": badges,
                            "success": True,
                            "refreshed": refreshed_only,
                            "title_zh": meta.display_title,
                            "plot_zh": meta.display_plot[:120],
                            "cover_url": meta.cover_url,
                            "sources_used": meta.sources_used,
                        }
                    )
            except Exception as loop_err:
                stop_reason = f"异常中断: {loop_err}"
                logger.exception(f"[JavOrganizer] 手动整理任务异常中断: {loop_err}")
            finally:
                if prefetch_pool is not None:
                    prefetch_pool.shutdown(wait=False, cancel_futures=True)

        if not stop_reason and not saved_resume_on_stop:
            self._clear_manual_resume_info()
        ok_count = sum(1 for r in results if r.get("success"))
        skip_count = sum(1 for r in results if r.get("skipped"))
        fail_count = len(results) - ok_count - skip_count
        self._save_manual_status(
            running=False,
            total=len(targets),
            done=len(results),
            ok=ok_count,
            skipped=skip_count,
            failed=fail_count,
            current="",
            stop_reason=stop_reason,
        )
        logger.info(
            f"[JavOrganizer] 手动整理入库完成: 成功 {ok_count} 部, 跳过 {skip_count} 部, 失败 {fail_count} 部 (共 {len(results)} 项)"
        )
        if targets and not saved_resume_on_stop:
            if not stop_reason:
                self._send_plugin_notify(
                    f"✅ JavOrganizer {task_label}任务完成",
                    f"• 成功：{ok_count} 部 · 跳过：{skip_count} 部 · 失败：{fail_count} 部\n• 总计：{len(results)} / {len(targets)} 部",
                )
            else:
                self._send_plugin_notify(
                    f"⏹ JavOrganizer {task_label}任务已停止",
                    f"• 原因：{stop_reason}\n• 进度：{len(results)} / {len(targets)}（成功 {ok_count} · 跳过 {skip_count} · 失败 {fail_count}）",
                )
        return {
            "success": ok_count > 0 or len(results) == 0,
            "total": len(results),
            "ok": ok_count,
            "skipped": skip_count,
            "failed": fail_count,
            "items": results,
        }

    def api_manual_rescrape(
        self,
        dir_path: str = "",
        number: str = "",
        refresh_artwork: bool = True,
        sync_emby: bool = True,
        force_scrape: bool = True,
        forced_tag: str = "",
        on_exists: str = "skip",
        sync: bool = False,
    ):
        target_dirs = (dir_path or "").strip() or str(self._config.get("manual_rescrape_dir", "") or "").strip()
        if not target_dirs:
            return {"success": False, "message": "请提供待整理的目录路径 (dir_path)"}
        lines = [ln.strip() for ln in target_dirs.splitlines() if ln.strip()]
        if sync or len(lines) == 1:
            return self.run_manual_rescrape_dirs(
                target_dirs,
                override_number=number,
                refresh_artwork=refresh_artwork,
                sync_emby=sync_emby,
                force_scrape=force_scrape,
                forced_tag=forced_tag,
                on_exists=on_exists,
            )
        threading.Thread(
            target=self.run_manual_rescrape_dirs,
            args=(target_dirs,),
            kwargs={
                "override_number": number,
                "refresh_artwork": refresh_artwork,
                "sync_emby": sync_emby,
                "force_scrape": force_scrape,
                "forced_tag": forced_tag,
                "on_exists": on_exists,
            },
            daemon=True,
        ).start()
        return {"success": True, "async": True, "message": f"已启动后台手动整理入库任务（共 {len(lines)} 个目录）"}

    def run_batch_retranslate(
        self,
        since: str = "2026-12-01 19:30:00",
        rescrape_missing_plot: bool = True,
        upload_115: bool = True,
        sync_emby: bool = True,
        reset_checkpoint: bool = False,
        fill_missing_extrafanart: bool = False,
        extrafanart_max: int = 6,
    ) -> Dict[str, Any]:
        """Batch re-translate organized movies using the current AI provider/key with pipelined 115 upload and optional extrafanart backfill."""
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)
        if not self._translator.is_ai_ready():
            return {"success": False, "message": "当前未配置有效的 AI 翻译引擎、API Key 或本地服务地址"}

        if not self._batch_retranslate_lock.acquire(blocking=False):
            return {"success": False, "message": "已有批量重译任务正在运行中", "status": dict(self._batch_retranslate_status)}

        ckpt_file = self._data_dir / "retranslate_done.json"
        ef_max = max(1, min(12, int(extrafanart_max or 6)))
        upload_q: _queue_mod.Queue = _queue_mod.Queue(maxsize=2)
        emby_pool: Optional[ThreadPoolExecutor] = None
        uploader: Optional[threading.Thread] = None
        sentinel_sent = False
        try:
            done_set: set[str] = set()
            if not reset_checkpoint and ckpt_file.exists():
                try:
                    raw_ckpt = json.loads(ckpt_file.read_text(encoding="utf-8"))
                    done_set = {str(x).upper() for x in (raw_ckpt.get("done") or [])}
                except Exception:
                    done_set = set()

            with connect_db(self._history_db) as conn:
                rows = conn.execute(
                    "SELECT number, dest_path, title, created_at FROM organize_history WHERE status='成功' AND created_at >= ? ORDER BY id DESC",
                    (since,),
                ).fetchall()

            seen_nums: set[str] = set()
            queue: List[Tuple[str, str, str, str]] = []
            for num, dest_path, old_title, created_at in rows:
                u_num = str(num or "").upper().strip()
                if not u_num or u_num in seen_nums:
                    continue
                seen_nums.add(u_num)
                if u_num not in done_set:
                    queue.append((u_num, str(dest_path or ""), str(old_title or ""), str(created_at or "")))

            status: Dict[str, Any] = {
                "running": True,
                "since": since,
                "total": len(queue),
                "done": 0,
                "skipped": 0,
                "failed": 0,
                "plots_recovered": 0,
                "extrafanart_filled": 0,
                "extrafanart_images": 0,
                "extrafanart_skipped": 0,
                "extrafanart_unavailable": 0,
                "already_checkpointed": len(done_set),
                "current": "",
                "recent_samples": [],
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._batch_retranslate_status = status
            logger.info(
                f"[JavOrganizer] 启动批量 AI 重译任务: 待处理={len(queue)} 部 "
                f"(已完成断点={len(done_set)}, since={since}, 补剧照={bool(fill_missing_extrafanart)}/{ef_max}张)"
            )

            _ckpt_lock = threading.Lock()
            emby_pool = ThreadPoolExecutor(max_workers=2)
            ef_proxy = str(self._config.get("proxy", "") or "").strip() or None
            ef_use_mp_proxy = bool(self._config.get("use_mp_proxy", True))

            def _upload_worker() -> None:
                sc: Optional[StorageChain] = None
                while True:
                    item = upload_q.get()
                    if item is None:
                        upload_q.task_done()
                        break
                    u_num, dest_path, old_title, folder_clean, use_stem, is_local_item, parsed, meta = item
                    try:
                        dest_p = PurePosixPath(dest_path)
                        need_ef = False
                        ef_paths: List[Path] = []
                        with tempfile.TemporaryDirectory(prefix="javorg_bt_") as td:
                            tmp_dir = Path(td)
                            nfo_path = write_nfo(tmp_dir, stem=use_stem, meta=meta, parsed=parsed)
                            if is_local_item or (bool(self._config.get("mirror_local_media", True)) and folder_clean.startswith("/媒体库")):
                                local_dir = Path(folder_clean)
                                local_dir.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(nfo_path, local_dir / nfo_path.name)

                            if is_local_item:
                                if fill_missing_extrafanart:
                                    if (Path(folder_clean) / "extrafanart").is_dir():
                                        with _ckpt_lock:
                                            status["extrafanart_skipped"] += 1
                                    elif meta.sample_images:
                                        ef_paths = download_extrafanart_files(
                                            out_dir=tmp_dir,
                                            sample_urls=list(meta.sample_images or []),
                                            max_count=ef_max,
                                            cover_url=meta.cover_url,
                                            proxy=ef_proxy,
                                            use_mp_proxy=ef_use_mp_proxy,
                                            max_workers=6,
                                        )
                                        if ef_paths:
                                            ef_local = Path(folder_clean) / "extrafanart"
                                            ef_local.mkdir(parents=True, exist_ok=True)
                                            for ep in ef_paths:
                                                shutil.copy2(ep, ef_local / ep.name)
                                            with _ckpt_lock:
                                                status["extrafanart_filled"] += 1
                                                status["extrafanart_images"] += len(ef_paths)
                                        else:
                                            with _ckpt_lock:
                                                status["extrafanart_unavailable"] += 1
                                    else:
                                        with _ckpt_lock:
                                            status["extrafanart_unavailable"] += 1
                            elif upload_115:
                                if sc is None:
                                    sc = StorageChain()
                                dir_item = None
                                with _U115_LOCK:
                                    u115_oper = self._get_cloud_oper(sc)
                                    dir_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=folder_clean + "/")) or sc.get_item(
                                        FileItem(storage=self._cloud_storage_name(), path=folder_clean)
                                    )
                                    if dir_item:
                                        existing = {it.name: it for it in (sc.list_files(dir_item, recursion=False) or [])}
                                        if nfo_path.name in existing and u115_oper:
                                            try:
                                                u115_oper.delete(existing[nfo_path.name])
                                            except Exception:
                                                pass
                                        upload_limit.upload(self, sc.upload_file, dir_item, nfo_path, nfo_path.name)
                                        if fill_missing_extrafanart:
                                            if "extrafanart" in existing:
                                                with _ckpt_lock:
                                                    status["extrafanart_skipped"] += 1
                                            elif meta.sample_images:
                                                need_ef = True
                                            else:
                                                with _ckpt_lock:
                                                    status["extrafanart_unavailable"] += 1
                                    elif fill_missing_extrafanart:
                                        with _ckpt_lock:
                                            status["extrafanart_unavailable"] += 1

                                # Download extrafanart concurrently after releasing _U115_LOCK
                                if need_ef and dir_item:
                                    ef_paths = download_extrafanart_files(
                                        out_dir=tmp_dir,
                                        sample_urls=list(meta.sample_images or []),
                                        max_count=ef_max,
                                        cover_url=meta.cover_url,
                                        proxy=ef_proxy,
                                        use_mp_proxy=ef_use_mp_proxy,
                                        max_workers=6,
                                    )
                                    if ef_paths:
                                        if bool(self._config.get("mirror_local_media", True)) and folder_clean.startswith("/媒体库"):
                                            ef_mirror = Path(folder_clean) / "extrafanart"
                                            ef_mirror.mkdir(parents=True, exist_ok=True)
                                            for ep in ef_paths:
                                                shutil.copy2(ep, ef_mirror / ep.name)
                                        uploaded_cnt = 0
                                        with _U115_LOCK:
                                            ef_dir_item = self._ensure_cloud_folder(sc, f"{folder_clean}/extrafanart")
                                            if ef_dir_item:
                                                for ep in ef_paths:
                                                    if not self._enabled:
                                                        break
                                                    ok_up = False
                                                    for attempt in range(2):
                                                        try:
                                                            upload_limit.upload(self, sc.upload_file, ef_dir_item, ep, ep.name)
                                                            ok_up = True
                                                            break
                                                        except Exception as ue:
                                                            if attempt == 0:
                                                                logger.warning(f"[JavOrganizer] 115 剧照上传重试 ({u_num}/{ep.name}): {ue}")
                                                                time.sleep(5.0)
                                                            else:
                                                                logger.warning(f"[JavOrganizer] 115 剧照上传失败 ({u_num}/{ep.name}): {ue}")
                                                    if ok_up:
                                                        uploaded_cnt += 1
                                                    time.sleep(0.3)
                                        if uploaded_cnt > 0:
                                            with _ckpt_lock:
                                                status["extrafanart_filled"] += 1
                                                status["extrafanart_images"] += uploaded_cnt
                                        else:
                                            with _ckpt_lock:
                                                status["extrafanart_unavailable"] += 1
                                    else:
                                        with _ckpt_lock:
                                            status["extrafanart_unavailable"] += 1

                        try:
                            with connect_db(self._history_db) as conn:
                                conn.execute(
                                    "UPDATE organize_history SET title = ? WHERE number = ? AND status = '成功'",
                                    (meta.display_title, u_num),
                                )
                                conn.commit()
                        except Exception:
                            pass

                        if sync_emby and bool(self._config.get("emby_refresh_enabled", False)):
                            try:
                                emby_pool.submit(
                                    self._sync_emby_item_metadata,
                                    FileItem(storage="local" if is_local_item else self._cloud_storage_name(), path=dest_path, name=dest_p.name, type="file"),
                                    meta,
                                )
                            except Exception:
                                pass

                        with _ckpt_lock:
                            done_set.add(u_num)
                            status["done"] += 1
                            samples = status["recent_samples"]
                            samples.append({"number": u_num, "old": old_title[:40], "new": meta.display_title[:45], "has_plot": bool(meta.display_plot)})
                            if len(samples) > 10:
                                del samples[:-10]
                            try:
                                ckpt_file.write_text(json.dumps({"done": sorted(done_set)}, ensure_ascii=False), encoding="utf-8")
                            except Exception:
                                pass
                            cur_done = status["done"]
                            if cur_done % 10 == 0 or cur_done <= 3:
                                logger.info(
                                    f"[JavOrganizer] 批量重译进度: {cur_done}/{status['total']} "
                                    f"(失败={status['failed']}, 补全简介={status['plots_recovered']}, "
                                    f"补剧照={status['extrafanart_filled']}部/{status['extrafanart_images']}张, "
                                    f"无剧照={status['extrafanart_unavailable']}) "
                                    f"| 最新: {u_num} -> {meta.display_title[:36]}"
                                )
                        time.sleep(0.15)
                    except Exception as we:
                        with _ckpt_lock:
                            status["failed"] += 1
                        logger.warning(f"[JavOrganizer] 批量重译上传/写入失败 ({u_num}): {we}")
                    finally:
                        upload_q.task_done()

            uploader = threading.Thread(target=_upload_worker, daemon=True)
            uploader.start()

            for idx, (u_num, dest_path, old_title, _) in enumerate(queue, 1):
                if not self._enabled:
                    break
                status["current"] = u_num
                dest_p = PurePosixPath(dest_path)
                use_stem = dest_p.stem or u_num
                folder_clean = "/" + str(dest_p.parent).strip("/")
                parsed = parse_file(dest_p.name) or ParsedFile(raw_name=u_num, number=u_num, category="censored")
                is_local_item = (self._target_storage() == "local") or (
                    bool(dest_path) and Path(dest_path).is_file() and not dest_path.lower().endswith(".strm")
                )

                meta = self._scraper.get_cached(u_num)
                had_plot = bool(meta and meta.plot)
                if not meta or (rescrape_missing_plot and not meta.plot and (meta.category or parsed.category) in ("censored", "amateur")):
                    fresh = self._scraper.scrape(parsed, force_refresh=True)
                    if fresh:
                        meta = fresh
                        if not had_plot and meta.plot:
                            with _ckpt_lock:
                                status["plots_recovered"] += 1

                if not meta or meta.source == "local":
                    with _ckpt_lock:
                        status["skipped"] += 1
                    continue
                if (meta.category or parsed.category) == "domestic":
                    with _ckpt_lock:
                        done_set.add(u_num)
                        status["skipped"] += 1
                    continue

                src_title = meta.original_title or meta.title or u_num
                src_title, actress_glossary = self._prepare_retranslate_context(parsed, meta, src_title)
                title_zh, plot_zh, used_ai = self._translator.translate_title_and_plot(
                    src_title, meta.plot, fallback_google_on_block=True, extra_glossary=actress_glossary
                )
                if not used_ai and not title_zh:
                    time.sleep(5)
                    title_zh, plot_zh, used_ai = self._translator.translate_title_and_plot(
                        src_title, meta.plot, fallback_google_on_block=True, extra_glossary=actress_glossary
                    )
                if not title_zh:
                    with _ckpt_lock:
                        status["failed"] += 1
                    err_reason = getattr(self._translator, "last_ai_error", "") or "未知原因"
                    logger.warning(f"[JavOrganizer] 批量重译跳过 ({u_num}): AI 与兜底翻译均失败 ({err_reason})")
                    continue
                if not used_ai:
                    err_reason = getattr(self._translator, "last_ai_error", "") or "AI 拦截"
                    logger.warning(f"[JavOrganizer] 批量重译降级 Google 翻译 ({u_num}): {err_reason}")

                dp = getattr(self, "_dict_pack", None)
                if parsed.category != "domestic" and dp and dp.enabled:
                    dp.apply_to_metadata(meta)
                if parsed.category != "domestic":
                    self._translator.apply_builtin_actress_names(meta)
                meta.title_zh = title_zh
                if getattr(self._translator, "plot_translate_mode", "follow_ai") == "off":
                    meta.plot_zh = ""
                elif plot_zh:
                    meta.plot_zh = plot_zh
                self._scraper.save_cache(meta)

                upload_q.put((u_num, dest_path, old_title, folder_clean, use_stem, is_local_item, parsed, meta))

            upload_q.put(None)
            sentinel_sent = True
            uploader.join()
            emby_pool.shutdown(wait=True)

            status["running"] = False
            status["current"] = ""
            status["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.info(
                f"[JavOrganizer] 批量 AI 重译完成: 成功={status['done']}, 跳过={status['skipped']}, "
                f"失败={status['failed']}, 补全简介={status['plots_recovered']}, "
                f"补剧照={status['extrafanart_filled']}部/{status['extrafanart_images']}张, "
                f"无剧照={status['extrafanart_unavailable']}"
            )
            return {"success": True, **status}
        except Exception as e:
            logger.error(f"[JavOrganizer] 批量 AI 重译异常: {e}", exc_info=True)
            self._batch_retranslate_status["running"] = False
            self._batch_retranslate_status["error"] = str(e)
            return {"success": False, "message": str(e)}
        finally:
            if uploader is not None and not sentinel_sent:
                try:
                    upload_q.put(None)
                    uploader.join(timeout=30)
                except Exception:
                    pass
            if emby_pool is not None:
                try:
                    emby_pool.shutdown(wait=False)
                except Exception:
                    pass
            self._batch_retranslate_status["running"] = False
            self._batch_retranslate_lock.release()

    def api_batch_retranslate(
        self,
        since: str = "2026-12-01 19:30:00",
        rescrape_missing_plot: bool = True,
        upload_115: bool = True,
        sync_emby: bool = True,
        status_only: bool = False,
        reset_checkpoint: bool = False,
        fill_missing_extrafanart: bool = False,
        extrafanart_max: int = 6,
    ):
        if status_only or self._batch_retranslate_status.get("running"):
            return {"success": True, "status": dict(self._batch_retranslate_status)}
        threading.Thread(
            target=self.run_batch_retranslate,
            kwargs={
                "since": since,
                "rescrape_missing_plot": rescrape_missing_plot,
                "upload_115": upload_115,
                "sync_emby": sync_emby,
                "reset_checkpoint": reset_checkpoint,
                "fill_missing_extrafanart": fill_missing_extrafanart,
                "extrafanart_max": extrafanart_max,
            },
            daemon=True,
        ).start()
        return {
            "success": True,
            "started": True,
            "message": f"已启动后台批量 AI 重译任务 (since={since}, 补剧照={bool(fill_missing_extrafanart)}/{int(extrafanart_max or 6)}张)",
        }

    def run_backfill_artwork(
        self,
        fill_covers: bool = True,
        fill_dmm_extrafanart: bool = True,
        extrafanart_max: int = 6,
        upload_115: bool = True,
        sync_emby: bool = True,
        fix_multi_strm: bool = True,
    ) -> Dict[str, Any]:
        """Backfill missing covers, multi-version STRM companion files, and DMM thumbnail extrafanart without retranslating."""
        if not self._scraper:
            self.init_plugin(self._config)
        if not self._backfill_artwork_lock.acquire(blocking=False):
            return {"success": False, "message": "已有补封面/剧照任务正在运行中", "status": dict(self._backfill_artwork_status)}

        ef_max = max(1, min(12, int(extrafanart_max or 6)))
        ef_proxy = str(self._config.get("proxy", "") or "").strip() or None
        ef_use_mp_proxy = bool(self._config.get("use_mp_proxy", True))
        mirror_local = bool(self._config.get("mirror_local_media", True))
        status: Dict[str, Any] = {
            "running": True,
            "multi_strm_fixed": 0,
            "covers_total": 0,
            "covers_filled": 0,
            "covers_failed": 0,
            "ef_total": 0,
            "ef_filled": 0,
            "ef_images": 0,
            "ef_skipped": 0,
            "ef_unavailable": 0,
            "ef_failed": 0,
            "current_phase": "init",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._backfill_artwork_status = status

        try:
            with connect_db(self._history_db) as conn:
                rows = conn.execute(
                    "SELECT number, dest_path FROM organize_history WHERE status='成功' ORDER BY id DESC"
                ).fetchall()

            seen_nums: set[str] = set()
            entries: List[Tuple[str, str, str]] = []
            for num, dest in rows:
                u_num = str(num or "").upper().strip()
                dest_s = str(dest or "").strip()
                if not u_num or not dest_s or u_num in seen_nums:
                    continue
                seen_nums.add(u_num)
                folder_clean = "/" + str(PurePosixPath(dest_s).parent).strip("/")
                entries.append((u_num, dest_s, folder_clean))

            sc: Optional[StorageChain] = StorageChain() if upload_115 else None
            emby_pool = ThreadPoolExecutor(max_workers=2)

            # A. Fix multi-version STRM folders missing companion .nfo / .jpg
            if fix_multi_strm:
                status["current_phase"] = "multi_strm"
                cd_re = re.compile(r"-CD\d+$", re.IGNORECASE)
                for u_num, dest_s, folder_clean in entries:
                    if not self._enabled:
                        break
                    local_dir = Path(folder_clean)
                    if not local_dir.is_dir():
                        continue
                    try:
                        names = os.listdir(local_dir)
                    except OSError:
                        continue
                    strms = [n for n in names if n.lower().endswith(".strm")]
                    if len(strms) < 2:
                        continue
                    # Find a template stem that already has .nfo and at least one .jpg
                    tpl_stem = ""
                    for sn in sorted(strms):
                        st = sn[:-5]
                        if (local_dir / f"{st}.nfo").is_file() and (local_dir / f"{st}-poster.jpg").is_file():
                            tpl_stem = st
                            break
                    if not tpl_stem:
                        continue
                    # Skip pure multi-disc (-CD1/-CD2) sets where companion files belong to the same release
                    non_cd_strms = [s for s in strms if not cd_re.search(s[:-5])]
                    if len(non_cd_strms) < 2:
                        continue
                    copied_files: List[Path] = []
                    for sn in strms:
                        st = sn[:-5]
                        if st == tpl_stem or cd_re.search(st):
                            continue
                        for suffix in (".nfo", "-poster.jpg", "-fanart.jpg", "-thumb.jpg"):
                            src_f = local_dir / f"{tpl_stem}{suffix}"
                            dst_f = local_dir / f"{st}{suffix}"
                            if src_f.is_file() and not dst_f.exists():
                                try:
                                    shutil.copy2(src_f, dst_f)
                                    copied_files.append(dst_f)
                                except Exception:
                                    pass
                    if copied_files:
                        if upload_115 and sc is not None:
                            with _U115_LOCK:
                                dir_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=folder_clean + "/")) or sc.get_item(
                                    FileItem(storage=self._cloud_storage_name(), path=folder_clean)
                                )
                                if dir_item:
                                    for cf in copied_files:
                                        try:
                                            upload_limit.upload(self, sc.upload_file, dir_item, cf, cf.name)
                                        except Exception as ue:
                                            logger.warning(f"[JavOrganizer] 多版本配套上传失败 ({u_num}/{cf.name}): {ue}")
                                        time.sleep(0.3)
                        status["multi_strm_fixed"] += 1
                        logger.info(f"[JavOrganizer] 修复多版本 STRM 配套文件: {u_num} (+{len(copied_files)} 个)")

            # B. Backfill missing covers (dirs with no .jpg locally)
            if fill_covers:
                status["current_phase"] = "covers"
                cover_targets: List[Tuple[str, str, str]] = []
                for u_num, dest_s, folder_clean in entries:
                    local_dir = Path(folder_clean)
                    if not local_dir.is_dir():
                        continue
                    try:
                        if any(n.lower().endswith(".jpg") for n in os.listdir(local_dir)):
                            continue
                    except OSError:
                        continue
                    cover_targets.append((u_num, dest_s, folder_clean))
                status["covers_total"] = len(cover_targets)
                logger.info(f"[JavOrganizer] 开始补齐缺封面条目: {len(cover_targets)} 部")

                for idx, (u_num, dest_s, folder_clean) in enumerate(cover_targets, 1):
                    if not self._enabled:
                        break
                    try:
                        dest_p = PurePosixPath(dest_s)
                        use_stem = dest_p.stem or u_num
                        parsed = parse_file(dest_p.name) or ParsedFile(raw_name=u_num, number=u_num, category="censored")
                        meta = self._scraper.get_cached(u_num)
                        cov_low = str(getattr(meta, "cover_url", "") or "").lower()
                        pos_low = str(getattr(meta, "poster_url", "") or "").lower()
                        has_blocked_jav321 = "://www.jav321.com/" in cov_low or "://www.jav321.com/" in pos_low
                        did_force_rescrape = False
                        if (not meta or not meta.cover_url or has_blocked_jav321) and "FC2" not in u_num:
                            fresh = self._scraper.scrape(parsed, force_refresh=True)
                            did_force_rescrape = True
                            if fresh:
                                meta = fresh
                        if not meta or (not meta.cover_url and not meta.poster_url):
                            status["covers_failed"] += 1
                            continue

                        local_dir = Path(folder_clean)
                        with tempfile.TemporaryDirectory(prefix="javorg_cov_") as td:
                            use_crack_model = bool(self._config.get("watermark_crack_model", True))
                            badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))

                            def _gen_cov(m):
                                return generate_artwork_files(
                                    out_dir=Path(td),
                                    stem=use_stem,
                                    cover_url=m.cover_url,
                                    poster_url=m.poster_url,
                                    badges=badges,
                                    watermark_enabled=bool(self._config.get("watermark_enabled", True)),
                                    watermark_style=str(self._config.get("watermark_style", "pill_row") or "pill_row"),
                                    watermark_position=str(self._config.get("watermark_position", "top_left") or "top_left"),
                                    watermark_thumb=bool(self._config.get("watermark_thumb", True)),
                                    watermark_font=str(self._config.get("watermark_font", "pmzd") or "pmzd"),
                                    watermark_custom_font=str(self._config.get("watermark_custom_font", "") or "").strip(),
                                    proxy=ef_proxy,
                                    use_mp_proxy=ef_use_mp_proxy,
                                    download_extrafanart=False,
                                )

                            art_files = _gen_cov(meta)
                            jpg_paths = [p for k, p in art_files.items() if k in ("poster", "fanart", "thumb") and p and p.is_file()]
                            if not jpg_paths and not did_force_rescrape and "FC2" not in u_num:
                                fresh = self._scraper.scrape(parsed, force_refresh=True)
                                if fresh and (fresh.cover_url or fresh.poster_url):
                                    meta = fresh
                                    art_files = _gen_cov(meta)
                                    jpg_paths = [p for k, p in art_files.items() if k in ("poster", "fanart", "thumb") and p and p.is_file()]
                            if not jpg_paths:
                                status["covers_failed"] += 1
                                continue
                            if mirror_local and local_dir.is_dir():
                                for jp in jpg_paths:
                                    shutil.copy2(jp, local_dir / jp.name)
                            if upload_115 and sc is not None:
                                with _U115_LOCK:
                                    dir_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=folder_clean + "/")) or sc.get_item(
                                        FileItem(storage=self._cloud_storage_name(), path=folder_clean)
                                    )
                                    if dir_item:
                                        for jp in jpg_paths:
                                            for attempt in range(2):
                                                try:
                                                    upload_limit.upload(self, sc.upload_file, dir_item, jp, jp.name)
                                                    break
                                                except Exception as ue:
                                                    if attempt == 0:
                                                        time.sleep(5.0)
                                                    else:
                                                        logger.warning(f"[JavOrganizer] 补封面上传失败 ({u_num}/{jp.name}): {ue}")
                                            time.sleep(0.3)
                        if sync_emby and bool(self._config.get("emby_refresh_enabled", False)):
                            try:
                                emby_pool.submit(
                                    self._sync_emby_item_metadata,
                                    FileItem(storage=self._cloud_storage_name(), path=dest_s, name=dest_p.name, type="file"),
                                    meta,
                                )
                            except Exception:
                                pass
                        status["covers_filled"] += 1
                        if idx <= 3 or idx % 15 == 0:
                            logger.info(f"[JavOrganizer] 补封面进度: {idx}/{status['covers_total']} (成功={status['covers_filled']}, 失败={status['covers_failed']})")
                    except Exception as ce:
                        status["covers_failed"] += 1
                        logger.warning(f"[JavOrganizer] 补封面异常 ({u_num}): {ce}")
                    time.sleep(0.2)

            # C. Backfill 208 DMM thumbnail extrafanart entries (no retranslation)
            if fill_dmm_extrafanart:
                status["current_phase"] = "dmm_extrafanart"
                ckpt_file = self._data_dir / "retranslate_done.json"
                done_set: set[str] = set()
                if ckpt_file.exists():
                    try:
                        done_set = {str(x).upper() for x in (json.loads(ckpt_file.read_text(encoding="utf-8")).get("done") or [])}
                    except Exception:
                        done_set = set()
                cache_db = self._data_dir / "cache.db"
                dmm_small_map: Dict[str, Tuple[List[str], str]] = {}
                if cache_db.exists():
                    with connect_db(cache_db) as cconn:
                        for num, payload in cconn.execute("SELECT number, payload FROM metadata_cache").fetchall():
                            u = str(num or "").upper().strip()
                            if done_set and u not in done_set:
                                continue
                            try:
                                d = json.loads(payload)
                                urls = d.get("sample_images") or []
                            except Exception:
                                continue
                            if not urls:
                                continue
                            u0 = str(urls[0])
                            if "pics.dmm.co.jp" in u0.lower() and re.search(r"(?<!jp)-\d+\.jpg", u0, re.IGNORECASE):
                                dmm_small_map[u] = (list(urls), str(d.get("cover_url") or ""))

                entry_map = {u: (ds, fc) for u, ds, fc in entries}
                ef_targets = [(u, entry_map[u][0], entry_map[u][1], dmm_small_map[u][0], dmm_small_map[u][1]) for u in sorted(dmm_small_map) if u in entry_map]
                status["ef_total"] = len(ef_targets)
                logger.info(f"[JavOrganizer] 开始补齐 DMM 缩略图剧照: {len(ef_targets)} 部")

                for idx, (u_num, dest_s, folder_clean, urls, cover) in enumerate(ef_targets, 1):
                    if not self._enabled:
                        break
                    try:
                        need_ef = False
                        if upload_115 and sc is not None:
                            with _U115_LOCK:
                                dir_item = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=folder_clean + "/")) or sc.get_item(
                                    FileItem(storage=self._cloud_storage_name(), path=folder_clean)
                                )
                                if not dir_item:
                                    status["ef_unavailable"] += 1
                                    continue
                                existing = {it.name for it in (sc.list_files(dir_item, recursion=False) or [])}
                                if "extrafanart" in existing:
                                    status["ef_skipped"] += 1
                                    continue
                                need_ef = True
                        else:
                            if (Path(folder_clean) / "extrafanart").is_dir():
                                status["ef_skipped"] += 1
                                continue
                            need_ef = True

                        if need_ef:
                            with tempfile.TemporaryDirectory(prefix="javorg_ef208_") as td:
                                ef_paths = download_extrafanart_files(
                                    out_dir=Path(td),
                                    sample_urls=urls,
                                    max_count=ef_max,
                                    cover_url=cover,
                                    proxy=ef_proxy,
                                    use_mp_proxy=ef_use_mp_proxy,
                                    max_workers=6,
                                )
                                if not ef_paths:
                                    status["ef_unavailable"] += 1
                                    continue
                                if mirror_local and folder_clean.startswith("/媒体库") and Path(folder_clean).is_dir():
                                    ef_mirror = Path(folder_clean) / "extrafanart"
                                    ef_mirror.mkdir(parents=True, exist_ok=True)
                                    for ep in ef_paths:
                                        shutil.copy2(ep, ef_mirror / ep.name)
                                uploaded_cnt = 0
                                if upload_115 and sc is not None:
                                    with _U115_LOCK:
                                        ef_dir_item = self._ensure_cloud_folder(sc, f"{folder_clean}/extrafanart")
                                        if ef_dir_item:
                                            for ep in ef_paths:
                                                if not self._enabled:
                                                    break
                                                ok_up = False
                                                for attempt in range(2):
                                                    try:
                                                        upload_limit.upload(self, sc.upload_file, ef_dir_item, ep, ep.name)
                                                        ok_up = True
                                                        break
                                                    except Exception as ue:
                                                        if attempt == 0:
                                                            time.sleep(5.0)
                                                        else:
                                                            logger.warning(f"[JavOrganizer] 补剧照上传失败 ({u_num}/{ep.name}): {ue}")
                                                if ok_up:
                                                    uploaded_cnt += 1
                                                time.sleep(0.3)
                                else:
                                    uploaded_cnt = len(ef_paths)
                                if uploaded_cnt > 0:
                                    status["ef_filled"] += 1
                                    status["ef_images"] += uploaded_cnt
                                else:
                                    status["ef_unavailable"] += 1
                        if idx <= 3 or idx % 20 == 0:
                            logger.info(
                                f"[JavOrganizer] 补剧照进度: {idx}/{status['ef_total']} "
                                f"(新补={status['ef_filled']}部/{status['ef_images']}张, 跳过={status['ef_skipped']}, 无剧照={status['ef_unavailable']})"
                            )
                    except Exception as ee:
                        status["ef_failed"] += 1
                        logger.warning(f"[JavOrganizer] 补剧照异常 ({u_num}): {ee}")
                    time.sleep(0.2)

            emby_pool.shutdown(wait=True)
            status["current_phase"] = "done"
            status["running"] = False
            status["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.info(
                f"[JavOrganizer] 补齐任务完成: 多版本修复={status['multi_strm_fixed']}, "
                f"补封面={status['covers_filled']}/{status['covers_total']}(失败={status['covers_failed']}), "
                f"补剧照={status['ef_filled']}部/{status['ef_images']}张(跳过={status['ef_skipped']}, 无剧照={status['ef_unavailable']}, 失败={status['ef_failed']})"
            )
            return {"success": True, **status}
        except Exception as e:
            logger.error(f"[JavOrganizer] 补齐任务异常: {e}", exc_info=True)
            status["running"] = False
            status["error"] = str(e)
            return {"success": False, "message": str(e)}
        finally:
            self._backfill_artwork_status["running"] = False
            self._backfill_artwork_lock.release()

    def api_backfill_artwork(
        self,
        fill_covers: bool = True,
        fill_dmm_extrafanart: bool = True,
        extrafanart_max: int = 6,
        upload_115: bool = True,
        sync_emby: bool = True,
        fix_multi_strm: bool = True,
        status_only: bool = False,
    ):
        if status_only or self._backfill_artwork_status.get("running"):
            return {"success": True, "status": dict(self._backfill_artwork_status)}
        threading.Thread(
            target=self.run_backfill_artwork,
            kwargs={
                "fill_covers": fill_covers,
                "fill_dmm_extrafanart": fill_dmm_extrafanart,
                "extrafanart_max": extrafanart_max,
                "upload_115": upload_115,
                "sync_emby": sync_emby,
                "fix_multi_strm": fix_multi_strm,
            },
            daemon=True,
        ).start()
        return {
            "success": True,
            "started": True,
            "message": "已启动后台补封面/剧照/多版本 STRM 修复任务",
        }

    # ------------------------------------------------------------------
    # 115 Cookie Alert & Batch Offline Engine Helpers
    # ------------------------------------------------------------------
    def _send_plugin_notify(self, title: str, text: str) -> None:
        tg_bot = getattr(self, "_tg_bot", None)
        if tg_bot and getattr(tg_bot, "token", "") and getattr(tg_bot, "allowed_chat_ids", None):
            try:
                msg = f"{title}\n{text}".strip()
                if tg_bot.send_broadcast(msg) > 0:
                    return
            except Exception as e:
                logger.debug(f"[JavOrganizer] 插件内 TG 通知发送失败，回退系统通知: {e}")
        try:
            mtype = NotificationType.Plugin if NotificationType is not None else None
            kwargs: Dict[str, Any] = {"title": title, "text": text}
            if mtype is not None:
                kwargs["mtype"] = mtype
            self.post_message(**kwargs)
        except Exception as e:
            logger.debug(f"[JavOrganizer] 发送系统通知失败: {e}")

    def _notify_115_cookie_expired(self, reason: str) -> None:
        now = time.time()
        last_ts = float(_RT.get("ck_alert_ts") or 0.0)
        if (now - last_ts) < 21600:
            return
        _RT["ck_alert_ts"] = now
        logger.warning(f"[JavOrganizer] {reason}")
        if bool(self._config.get("batch_offline_notify", True)):
            self._send_plugin_notify(
                "⚠️ JavOrganizer 115 Cookie 已失效",
                f"检测到 {reason}。\n请前往插件设置「115 网盘」更新 115 Cookie，以免影响 115 转存监控与离线任务。",
            )

    def _collect_owned_numbers_for_batch(self) -> set[str]:
        owned: set[str] = set()
        try:
            owned.update(self._done_numbers_from_history())
        except Exception:
            pass
        scan_roots: List[str] = []
        for k in ("local_mirror_dir", "target_local_root"):
            v = str((self._config or {}).get(k, "") or "").strip()
            if v and v not in scan_roots:
                scan_roots.append(v)
        for root_str in scan_roots:
            if not os.path.isdir(root_str):
                continue
            for rdir, _, files in os.walk(root_str):
                for fn in files:
                    low = fn.lower()
                    if low.endswith((".strm", ".mp4", ".mkv", ".avi", ".ts", ".nfo")):
                        p = parse_file(os.path.join(rdir, fn))
                        if p and p.number:
                            owned.add(p.number.upper())
        return owned

    def _build_batch_offline_manager(self) -> BatchOfflineManager:
        data_dir = getattr(self, "_data_dir", Path("/config/plugins/JavOrganizer"))

        def _get_bo_cfg() -> Dict[str, Any]:
            c = dict(getattr(self, "_config", {}) or {})
            if not self._enabled:
                c["quota_resume"] = c["quota_alert"] = False
            if not str(c.get("cloud115_cookie") or "").strip():
                resolved_ck = self._resolve_115_cookie()
                if resolved_ck:
                    c["cloud115_cookie"] = resolved_ck
            return c

        return BatchOfflineManager(
            data_dir=data_dir,
            get_config_fn=_get_bo_cfg,
            get_owned_numbers_fn=self._collect_owned_numbers_for_batch,
            trigger_scan_fn=lambda: self.run_cloud115_watch(force=True),
            notify_fn=self._send_plugin_notify,
            is_organizing_fn=lambda: bool(getattr(self, "_scan_lock", _GLOBAL_SCAN_LOCK).locked()),
        )

    def api_batch_offline(
        self,
        action: str = "status",
        links: str = "",
        file_path: str = "",
        zip_password: str = "",
        ed2k_only: bool = True,
        dedup: bool = True,
        notify: bool = True,
        batch_size: int = 85,
        cooldown: int = 60,
        wait_timeout: int = 3600,
        download_only: Optional[bool] = None,
        suffix: Optional[str] = None,
        clean_junk: Optional[bool] = None,
    ) -> Dict[str, Any]:
        mgr = getattr(self, "_batch_offline", None) or self._build_batch_offline_manager()
        self._batch_offline = mgr
        act = str(action or "status").strip().lower()
        if act == "status":
            return {"success": True, "status": mgr.get_status()}
        if act == "pause":
            return mgr.pause("API 请求暂停")
        if act == "reset":
            return mgr.reset()
        if act in ("import", "start"):
            imported = None
            if links.strip() or file_path.strip():
                try:
                    imported = mgr.import_and_save_queue(
                        links_text=links,
                        file_path=file_path,
                        zip_password=zip_password,
                        ed2k_only=ed2k_only,
                        dedup=dedup,
                        keywords=str((self._config or {}).get("batch_offline_keywords", "") or ""),
                    )
                except Exception as e:
                    return {"success": False, "message": str(e)}
            if act == "import":
                return {"success": True, "imported": imported, "status": mgr.get_status()}
            dl_only = bool((self._config or {}).get("batch_offline_download_only", False)) if download_only is None else bool(download_only)
            suf_val = str((self._config or {}).get("batch_offline_suffix", "") or "").strip() if suffix is None else str(suffix or "").strip()
            clean_val = bool((self._config or {}).get("batch_offline_clean_junk", True)) if clean_junk is None else bool(clean_junk)
            res = mgr.start(
                batch_size=batch_size,
                cooldown=cooldown,
                notify=notify,
                wait_timeout=wait_timeout,
                download_only=dl_only,
                suffix=suf_val,
                clean_junk=clean_val,
            )
            if imported is not None:
                res["imported"] = imported
            return res
        return {"success": False, "message": f"未知 action: {act}"}

    def run_sync_dict_pack(self, force: bool = False) -> Dict[str, Any]:
        dp = getattr(self, "_dict_pack", None)
        if not dp:
            return {"ok": False, "error": "离线词典包管理器未初始化"}
        lock = getattr(self, "_dict_pack_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._dict_pack_lock = lock
        with lock:
            res = dp.sync(force=bool(force))
        if res.get("ok"):
            if res.get("updated"):
                counts = res.get("counts") or {}
                logger.info(
                    f"[JavOrganizer] 离线翻译词典包同步完成: 版本={res.get('version')} | "
                    f"女优={counts.get('actresses', 0)}, 分类={counts.get('categories', 0)}, "
                    f"片商={counts.get('makers', 0)}, 厂牌={counts.get('labels', 0)}, 标题={counts.get('titles', 0)}"
                )
            else:
                logger.debug(f"[JavOrganizer] 离线翻译词典包已是最新: {res.get('version')}")
        else:
            logger.warning(f"[JavOrganizer] 离线翻译词典包同步失败: {res.get('error')}")
        return res

    def api_dict_pack(
        self,
        action: str = "status",
        force: bool = False,
        kind: str = "actress",
        q: str = "",
    ) -> Dict[str, Any]:
        if not getattr(self, "_dict_pack", None):
            self.init_plugin(getattr(self, "_config", {}) or {})
        dp = getattr(self, "_dict_pack", None)
        act = str(action or "status").strip().lower()
        if act == "sync":
            return self.run_sync_dict_pack(force=bool(force))
        if act == "lookup":
            if not dp:
                return {"ok": False, "error": "词典包未初始化"}
            k = str(kind or "actress").strip().lower()
            fn_map = {
                "actress": dp.lookup_actress,
                "actresses": dp.lookup_actress,
                "category": dp.lookup_category,
                "categories": dp.lookup_category,
                "genre": dp.lookup_category,
                "maker": dp.lookup_maker,
                "makers": dp.lookup_maker,
                "studio": dp.lookup_maker,
                "label": dp.lookup_label,
                "labels": dp.lookup_label,
                "title": dp.lookup_title,
                "titles": dp.lookup_title,
            }
            fn = fn_map.get(k)
            if not fn:
                return {"ok": False, "error": f"不支持的 kind: {kind}"}
            if not dp.enabled:
                return {"ok": False, "error": "离线翻译词典包未启用，请先在插件设置中开启"}
            return {"ok": True, "kind": k, "query": q, "result": fn(q)}
        st = dp.get_status() if dp else {"enabled": False, "ready": False}
        return {"ok": True, **st}

    def _load_dismissed_progress(self) -> Dict[str, str]:
        if not hasattr(self, "_data_dir"):
            return {}
        pf = self._data_dir / "progress_dismissed.json"
        if not pf.is_file():
            return {}
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if k and v}
        except Exception:
            pass
        return {}

    def _save_dismissed_progress(self, target: str, marker: str) -> Dict[str, str]:
        data = self._load_dismissed_progress()
        if marker:
            data[str(target)] = str(marker)
        if hasattr(self, "_data_dir"):
            try:
                self._data_dir.mkdir(parents=True, exist_ok=True)
                pf = self._data_dir / "progress_dismissed.json"
                tmp = pf.with_name(f"{pf.name}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, pf)
            except Exception:
                pass
        return data

    def api_dismiss_progress(self, target: str = "all") -> Dict[str, Any]:
        act = str(target or "all").strip().lower()
        if act in ("batch_offline", "all"):
            bo_mgr = getattr(self, "_batch_offline", None)
            if bo_mgr is None and hasattr(self, "_data_dir"):
                bo_mgr = self._build_batch_offline_manager()
            bo = bo_mgr.get_status() if bo_mgr is not None else {}
            bo_marker = str(bo.get("updated_at") or "") or "__dismissed__"
            self._save_dismissed_progress("batch_offline", bo_marker)
        if act in ("manual", "all"):
            mr = self._load_manual_status()
            mr_marker = str(mr.get("updated_at") or "") or "__dismissed__"
            self._save_dismissed_progress("manual", mr_marker)
        return {"success": True, "dismissed": self._load_dismissed_progress()}

    def _list_batch_offline_files(self) -> List[str]:
        """List existing .txt/.zip link files under plugin data_dir/uploads, data_dir, and /downloads."""
        allowed = {".txt", ".zip", ".list", ".urls", ".csv"}
        candidates: List[Tuple[float, str]] = []
        seen: set[str] = set()
        data_dir = getattr(self, "_data_dir", Path("/config/plugins/JavOrganizer"))
        scan_dirs = [data_dir / "uploads", data_dir, Path("/downloads")]
        for d in scan_dirs:
            try:
                if not d.is_dir():
                    continue
                for p in d.iterdir():
                    if not p.is_file():
                        continue
                    name = p.name
                    if name.startswith(".") or p.suffix.lower() not in allowed:
                        continue
                    p_str = str(p)
                    if p_str in seen:
                        continue
                    seen.add(p_str)
                    try:
                        mt = p.stat().st_mtime
                    except OSError:
                        mt = 0.0
                    candidates.append((mt, p_str))
            except OSError:
                continue
        candidates.sort(key=lambda x: x[0], reverse=True)
        return [p for _, p in candidates[:30]]

    def _save_uploaded_batch_offline_file(self, filename: str, b64_data: str) -> Optional[Path]:
        """Decode and store browser-uploaded .txt/.zip link pack safely under <data_dir>/uploads."""
        raw_s = str(b64_data or "").strip()
        if not raw_s:
            return None
        if "," in raw_s and raw_s.lower().startswith("data:"):
            raw_s = raw_s.split(",", 1)[1].strip()
        raw_bytes = base64.b64decode(raw_s, validate=True)
        if not raw_bytes:
            raise ValueError("上传文件内容为空")
        if len(raw_bytes) > 20 * 1024 * 1024:
            raise ValueError("上传文件超过 20MB 限制")

        allowed = {".txt", ".zip", ".list", ".urls", ".csv"}
        base_name = Path(str(filename or "links.txt").replace("\\", "/")).name
        safe_name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base_name).strip("._")
        if not safe_name:
            safe_name = f"upload_{int(time.time())}.txt"
        suf = Path(safe_name).suffix.lower()
        if suf not in allowed:
            safe_name = f"{safe_name}.txt"

        data_dir = getattr(self, "_data_dir", Path("/config/plugins/JavOrganizer"))
        up_dir = data_dir / "uploads"
        up_dir.mkdir(parents=True, exist_ok=True)
        dest = up_dir / safe_name
        tmp = dest.with_name(f".{safe_name}.{os.getpid()}.tmp")
        tmp.write_bytes(raw_bytes)
        os.replace(tmp, dest)
        return dest

    # ------------------------------------------------------------------
    # Dynamic 115 directory options for UI form
    # ------------------------------------------------------------------
    def _fetch_u115_dir_options(self) -> List[str]:
        global _U115_DIR_CACHE
        now = time.time()
        storage = self._cloud_storage_name()
        cached_ts, cached_opts = _U115_DIR_CACHE.get(storage, (0.0, []))
        if cached_opts and (now - cached_ts) < 600:
            return list(cached_opts)

        opts = [
            "/媒体库/小姐姐/岛国AV/有码",
            "/媒体库/小姐姐/岛国AV/有码中字",
            "/媒体库/小姐姐/岛国AV/无码",
            "/媒体库/小姐姐/岛国AV/无码破解",
            "/媒体库/小姐姐/岛国AV/无码流出",
            "/媒体库/小姐姐/国产传媒",
            "/媒体库/小姐姐",
            "/云下载",
        ]
        if self._detect_115_risk_cooldown() or not _U115_LOCK.acquire(blocking=False):
            return list(cached_opts) if cached_opts else opts
        try:
            sc = StorageChain()
            for base in ("/媒体库", "/媒体库/小姐姐", "/媒体库/小姐姐/岛国AV"):
                it = sc.get_item(FileItem(storage=self._cloud_storage_name(), path=base))
                if not it:
                    continue
                for sub in sc.list_files(it, recursion=False) or []:
                    if sub.type == "dir":
                        p = "/" + sub.path.strip("/")
                        if p not in opts:
                            opts.append(p)
            _U115_DIR_CACHE[storage] = (time.time(), list(opts))
        except Exception:
            pass
        finally:
            _U115_LOCK.release()
        return opts

    # ------------------------------------------------------------------
    # Vuetify UI Form & Detail Page
    # ------------------------------------------------------------------
    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        qb_options = self._fetch_qb_downloader_options()
        storage_options = self._fetch_storage_options()

        def _col(item: dict, md: int = 6, sm: Optional[int] = None) -> dict:
            props: Dict[str, Any] = {"cols": 12, "md": md}
            if sm is not None:
                props["sm"] = sm
            return {"component": "VCol", "props": props, "content": [item]}

        def _switch(model: str, label: str, md: int = 6, tip: str = "", color: str = "primary") -> dict:
            sw_props: Dict[str, Any] = {"model": model, "label": label, "color": color, "hideDetails": "auto"}
            if not tip:
                return _col({"component": "VSwitch", "props": sw_props}, md=md, sm=6)
            sw_props["class"] = "flex-grow-0"
            return _col(
                {
                    "component": "div",
                    "props": {"class": "d-flex align-center", "title": tip, "style": "cursor: help;"},
                    "content": [
                        {"component": "VSwitch", "props": sw_props},
                        {
                            "component": "VIcon",
                            "props": {
                                "icon": "mdi-help-circle-outline",
                                "size": "16",
                                "color": "medium-emphasis",
                                "class": "ms-1",
                            },
                        },
                    ],
                },
                md=md,
                sm=6,
            )

        def _field(comp: str, model: str, label: str, md: int = 6, **extra: Any) -> dict:
            props: Dict[str, Any] = {
                "model": model,
                "label": label,
                "variant": "outlined",
                "density": "comfortable",
                "hideDetails": "auto",
            }
            if extra.get("hint") or extra.get("persistentHint"):
                props["hideDetails"] = False
            props.update(extra)
            return _col({"component": comp, "props": props}, md=md)

        def _row(*cols: dict) -> dict:
            return {"component": "VRow", "props": {"dense": True, "class": "mb-1"}, "content": list(cols)}

        def _section_header(title: str, subtitle: str) -> List[dict]:
            return [
                {"component": "div", "props": {"class": "text-h6 font-weight-bold"}, "text": title},
                {"component": "div", "props": {"class": "text-body-2 text-medium-emphasis mt-1"}, "text": subtitle},
                {"component": "VDivider", "props": {"class": "my-4"}},
            ]

        def _panels(model: str, items: List[Tuple[str, str, List[dict]]]) -> dict:
            return {
                "component": "VExpansionPanels",
                "props": {"model": model, "multiple": True, "variant": "accordion"},
                "content": [
                    {
                        "component": "VExpansionPanel",
                        "content": [
                            {
                                "component": "VExpansionPanelTitle",
                                "content": [
                                    {"component": "VIcon", "props": {"icon": icon, "color": "primary", "size": "small", "class": "me-2"}},
                                    {"component": "span", "props": {"class": "font-weight-medium"}, "text": p_title},
                                ],
                            },
                            {"component": "VExpansionPanelText", "content": content},
                        ],
                    }
                    for p_title, icon, content in items
                ],
            }

        nav_tabs = [
            ("base_tab", "基础设置", "mdi-tune-variant"),
            ("ingest_tab", "入库入口", "mdi-folder-move-outline"),
            ("naming_tab", "输出命名", "mdi-format-letter-case"),
            ("scrape_ai_tab", "刮削与翻译", "mdi-translate"),
            ("artwork_sub_tab", "封面与字幕", "mdi-image-multiple-outline"),
            ("external_tab", "外部联动", "mdi-connection"),
            ("mteam_tab", "馒头与删种", "mdi-download-box-outline"),
            ("offline_tab", "115 批量离线", "mdi-cloud-upload-outline"),
            ("tools_tab", "手动工具", "mdi-wrench-outline"),
        ]

        preview_cards = [
            {
                "component": "VCol",
                "props": {"cols": 6, "sm": 4, "md": 2},
                "content": [
                    {
                        "component": "VCard",
                        "props": {
                            "variant": "outlined",
                            "color": "{{ (model.watermark_style || 'pill_row') === '" + s["id"] + "' ? 'primary' : '' }}",
                            "class": "pa-2 text-center",
                            "style": "cursor: pointer;",
                            "onClick": "() => { model.watermark_style = '" + s["id"] + "' }",
                        },
                        "content": [
                            {
                                "component": "VImg",
                                "props": {
                                    "src": "{{ '/api/v1/plugin/JavOrganizer/watermark_preview?style="
                                    + s["id"]
                                    + "&position=' + encodeURIComponent(model.watermark_position || 'top_left') + '&font=' + encodeURIComponent(model.watermark_font || 'pmzd') + '&custom_font=' + encodeURIComponent(model.watermark_custom_font || '') + '&crack_model=' + (model.watermark_crack_model === false ? '0' : '1') }}",
                                    "aspectRatio": "2/3",
                                    "cover": True,
                                    "class": "rounded mb-1",
                                },
                            },
                            {"component": "div", "props": {"class": "text-caption font-weight-medium"}, "text": s["title"]},
                        ],
                    }
                ],
            }
            for s in WATERMARK_STYLES
        ]

        base_tab_panel = [
            *_section_header("基础设置", "管理插件主开关、默认目标目录、特征自动分流规则、代理及目标文件冲突策略。"),
            _row(
                _field("VTextField", "target_115_root", "默认目标入库目录", md=6, placeholder="/media/jav/censored", hint="未命中下方特征分流规则时的兜底入库目录", persistentHint=True),
                _field("VTextField", "proxy", "自定义代理地址（可选）", md=6, placeholder="http://127.0.0.1:7890", hint="关闭「复用 MP 系统代理」时生效", persistentHint=True),
            ),
            _row(
                _field(
                    "VSelect",
                    "dest_on_exists",
                    "自动整理目标已存在处理",
                    md=6,
                    items=[
                        {"title": "跳过刮削与整理（目标存在即跳过）", "value": "skip"},
                        {"title": "同大小移入指定目录(未填则跳过)，不同大小保留 Emby 多版本", "value": "rename_diff_size"},
                        {"title": "总是重命名保留 Emby 多版本 ( - 画质/版本2)", "value": "rename"},
                        {"title": "跳过入库并将源文件移至指定目录", "value": "move_dup"},
                        {"title": "同番号验证后替换（支持跨目录）", "value": "verified_replace"},
                        {"title": "本地同名直接覆盖，115 自动转存冲突转人工复核", "value": "overwrite"},
                    ],
                    hint="适用于 qB、本地和 115 自动整理。验证替换按目录匹配同番号，手动重刮另设。",
                    persistentHint=True,
                ),
                _field(
                    "VTextField",
                    "dup_move_dir",
                    "重复文件移至目录（可选）",
                    md=6,
                    placeholder="/media/jav/duplicates",
                    hint="选择移入去重目录时生效，支持本地或 115 路径",
                    persistentHint=True,
                ),
            ),
            _row(_switch("replace_delete_verified", "验证通过后删除旧片和旧镜像", md=12,
                         tip="仅同番号验证后替换生效，默认开启。核验通过后直接删除本地旧片和旧镜像。关闭可保留回退副本。")),
            _row(_field("VTextarea", "dest_replace_dirs", "自定义替换目录", md=12, rows=4,
                        hint="仅同番号验证后替换生效。旧目录 => 新版目录，每行一组，首条优先。", persistentHint=True)),
            {"component": "VDivider", "props": {"class": "my-3"}},
            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "特征自动分流规则（115 与本地通用）"},
            _row(
                _field(
                    "VTextarea",
                    "routing_rules",
                    "特征分流规则",
                    md=12,
                    rows=5,
                    hint="每行一条：条件 => 目标目录；支持 domestic / leak / cracked / uncensored / chinese / fc2 / amateur / 4k 及 {brand}/{actor}/{studio}/{year}",
                    persistentHint=True,
                ),
            ),
            {"component": "VDivider", "props": {"class": "my-3"}},
            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "核心开关（鼠标悬停 ? 可查看说明）"},
            _row(
                _switch("enabled", "启用插件", md=6, tip="总开关：控制自动监控与服务端定时任务"),
                _switch("preserve_suffix", "保留特征后缀", md=6, tip="保留源文件名中的 -LTX / -UC / -C 等特征后缀"),
            ),
            _row(
                _switch("mirror_local_media", "同步写入本地镜像", md=6, tip="115 入库时同步写入本地 NFO / 封面镜像以配合 OneSTRM"),
                _switch("use_mp_proxy", "复用 MP 系统代理", md=6, tip="访问海外刮削站与 GitHub 时优先复用 MoviePilot 全局代理"),
            ),
        ]

        ingest_tab_panel = [
            *_section_header("入库入口", "统一配置「qB / 本地目录」与「115 转存监控」双入口。"),
            _panels(
                "_exp_ingest",
                [
                    (
                        "qB 与本地目录监控（支持 115 / 纯本地双目标）",
                        "mdi-folder-download-outline",
                        [
                            _row(
                                _field(
                                    "VSelect",
                                    "target_storage",
                                    "入库存储位置",
                                    md=6,
                                    items=storage_options,
                                    hint="原生 u115 与 115网盘Plus 二选一。切换前请确认账号与片库一致，未完成的替换保留原接口。",
                                    persistentHint=True,
                                ),
                                _switch("cloud115_same_account", "两个 115 接口使用同一账号", md=6,
                                        tip="仅同一账号开启。按文件 ID 复用监控记录，跨接口识别入库历史。"),
                                _field(
                                    "VSelect",
                                    "local_transfer_mode",
                                    "本地整理方式",
                                    md=6,
                                    items=[
                                        {"title": "硬链接 (link，不占双份空间，推荐)", "value": "link"},
                                        {"title": "移动 (move，节省空间并清理源文件)", "value": "move"},
                                        {"title": "复制 (copy，保留源文件)", "value": "copy"},
                                        {"title": "软链接 (softlink)", "value": "softlink"},
                                    ],
                                    hint="仅目标存储为「本地存储」时生效；跨盘硬链接失败自动降级复制",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _field(
                                    "VSelect",
                                    "qb_downloaders",
                                    "qBittorrent 下载器（可选）",
                                    md=6,
                                    items=qb_options,
                                    multiple=True,
                                    chips=True,
                                    closableChips=True,
                                    clearable=True,
                                    hint="留空自动采用 MP 默认 qB；多选时按负载自动分配",
                                    persistentHint=True,
                                ),
                                _field(
                                    "VPathField",
                                    "watch_local_dirs",
                                    "qB / 本地待整理目录",
                                    md=6,
                                    storage="local",
                                    placeholder="/downloads/jav",
                                    hint="多目录用英文逗号分隔；建议 MP 目录媒体类型设为「全部」",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _field("VTextField", "local_watch_interval", "本地扫描间隔（分钟）", md=6, type="number"),
                                _field("VTextField", "local_watch_item_delay", "单部刮削间隔（秒）", md=6, type="number", placeholder="0"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "本地目录监控开关"},
                            _row(
                                _switch("local_watch_enabled", "启用本地目录定时扫描整理", md=6, tip="定时扫描上方本地目录并自动刮削整理入库（无需依赖 MP 转移链）"),
                                _switch("local_watch_run_once", "保存后立即扫描一次本地目录", md=6, tip="保存设置后立即在后台扫描一次上述本地目录", color="success"),
                            ),
                            _row(
                                _switch("stranded_rescue_enabled", "启用 qB 滞留影片定时补救", md=6, tip="关闭本地定时监控时，每 15 分钟自动补救上方本地目录中下载完成超过 10 分钟仍未入库的影片"),
                            ),
                        ],
                    ),
                    (
                        "115 转存监控与防风控",
                        "mdi-cloud-outline",
                        [
                            _row(
                                _field(
                                    "VSelect",
                                    "cloud115_mode",
                                    "115 整理方式",
                                    md=4,
                                    items=[
                                        {"title": "云端秒移 (move)", "value": "move"},
                                        {"title": "云端复制 (copy)", "value": "copy"},
                                    ],
                                ),
                                _field("VTextField", "cloud115_interval", "监控间隔（分钟）", md=4, type="number"),
                                _field("VTextField", "cloud115_upload_delay", "115 文件上传间隔（秒）", md=4, type="number", placeholder="0.5"),
                            ),
                            _row(
                                _field("VTextField", "cloud115_watch_dirs", "115 转存监控目录", md=6, placeholder="/云下载（多个用英文逗号分隔）"),
                                _field("VTextField", "cloud115_exclude_dirs", "监控排除子目录", md=6, placeholder="remux,sample,tmp"),
                            ),
                            _row(
                                _field(
                                    "VTextField",
                                    "cloud115_cookie",
                                    "115 Cookie（可选）",
                                    md=12,
                                    autocomplete="off",
                                    placeholder="CID=xxx; KID=xxx; SEID=xxx; UID=xxx",
                                    hint="留空自动尝试复用 MP 已配置的 u115 / 115网盘Plus Cookie；填写后可启用生活事件及批量离线",
                                    persistentHint=True,
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "115 监控与清理开关（鼠标悬停 ? 可查看说明）"},
                            _row(
                                _switch("cloud115_enabled", "启用 115 转存监控", md=6, tip="开启后定时/生活事件扫描监控目录并自动入库"),
                                _switch("cloud115_clean_empty", "移动后清理空目录", md=6, tip="移走视频与字幕后自动清理无视频空壳或仅含元数据目录"),
                                _switch("cloud115_clean_junk", "清理广告垃圾文件", md=6, tip="跳过推广小视频(<50MB)并清理 .mht/.chm/.apk/.url 等垃圾文件"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        dp = getattr(self, "_dict_pack", None)
        dp_status = dp.get_status() if dp else {}
        dp_counts = dp_status.get("counts") or {}
        if dp_status.get("ready"):
            dp_alert_type = "success" if dp_status.get("enabled") else "info"
            dp_alert_title = f"离线翻译词典已就绪（{'已启用' if dp_status.get('enabled') else '未启用'}） · 版本: {dp_status.get('version') or '未知'}"
            dp_alert_text = (
                f"SQLite 索引 ({float(dp_status.get('db_size_mb') or 0):.2f} MB) · "
                f"女优 {dp_counts.get('actresses', 0)} · 分类 {dp_counts.get('categories', 0)} · "
                f"片商 {dp_counts.get('makers', 0)} · 厂牌 {dp_counts.get('labels', 0)} · 标题 {dp_counts.get('titles', 0)}"
                f"（最近同步: {dp_status.get('synced_at') or '-'}）"
            )
        else:
            dp_alert_type = "warning" if dp_status.get("last_error") else "info"
            dp_alert_title = "离线翻译词典包（JavHub translations 分支 · 尚未缓存）"
            dp_alert_text = (
                f"最近同步失败：{dp_status.get('last_error')}"
                if dp_status.get("last_error")
                else "开启下方「启用离线翻译词典包」后会自动拉取缓存约 9.2 万条女优/分类/片商/厂牌中文词典（零 API 消耗、免 GitHub Token）。"
            )

        scrape_ai_tab_panel = [
            *_section_header("刮削与翻译", "配置 Gemini / OpenAI 中文精译标题与剧情简介、11 大刮削数据源开关，以及离线 SQLite 中文词典包。"),
            _panels(
                "_exp_scrape_ai",
                [
                    (
                        "AI 翻译引擎",
                        "mdi-robot-outline",
                        [
                            _row(
                                _field(
                                    "VSelect",
                                    "ai_provider",
                                    "AI 翻译引擎",
                                    md=6,
                                    items=[
                                        {"title": "Google Gemini (默认)", "value": "gemini"},
                                        {"title": "OpenAI / DeepSeek 兼容", "value": "openai"},
                                        {"title": "Sakura / GalTransl 本地日译中", "value": "sakura"},
                                        {"title": "仅免费 Google 翻译", "value": "google"},
                                        {"title": "关闭翻译", "value": "off"},
                                    ],
                                ),
                                _field(
                                    "VCombobox",
                                    "ai_model",
                                    "AI 模型",
                                    md=6,
                                    autocomplete="off",
                                    items=[
                                        "gemini-4-hydrogen",
                                        "gemini-3.5-flash-lite",
                                        "gemini-4-argon",
                                        "deepseek-chat",
                                        "Sakura-GalTransl-14B-v3.8",
                                        "Sakura-GalTransl-7B-v3.7",
                                    ],
                                ),
                            ),
                            _row(
                                _field(
                                    "VSelect",
                                    "plot_translate_mode",
                                    "简介翻译策略",
                                    md=6,
                                    items=[
                                        {"title": "跟随 AI 引擎精译（默认）", "value": "follow_ai"},
                                        {"title": "仅免费 Google 译简介", "value": "google"},
                                        {"title": "保留原版简介（不译）", "value": "off"},
                                    ],
                                ),
                                _field("VTextField", "ai_base_url", "自定义 Base URL（可选）", md=6, placeholder="OpenAI / DeepSeek / 本地 Sakura 地址，如 http://127.0.0.1:8080/v1"),
                            ),
                            _row(
                                _switch("sakura_worker", "Mac 后台按需启动 Sakura", md=12, tip="需绑定精翻后台 2.1.4 或更新版本，2.1.5 可按实际任务保活 2 或 15 分钟。未绑定时直连原地址"),
                                _field("VTextField", "ai_api_key", "AI API Key", md=12, autocomplete="off", placeholder="Gemini Key / OpenAI sk-...（本地 Sakura 可留空）"),
                            ),
                            _row(
                                _field(
                                    "VTextarea",
                                    "sakura_custom_glossary",
                                    "Sakura 自定义术语表（可选）",
                                    md=12,
                                    rows=3,
                                    placeholder="每行一条，格式：原文->译文 #备注（已内置常见 JAV 术语及离线词典女优名自动注入，此处仅作额外补充或覆盖）\n例：口が裂けても言えません->打死也不能说 #惯用语",
                                ),
                            ),
                            _row(
                                _switch(
                                    "ai_override_javdb_title",
                                    "强制由 AI 翻译原题（跳过 JavDB 中文标题）",
                                    md=12,
                                    tip="开启后即使 JavDB 返回了社区中文标题，也统一用当前 AI 对日文原题重新精译（避免繁体/台湾腔/截断乱译）",
                                ),
                            ),
                        ],
                    ),
                    (
                        "刮削数据源与凭据（11 个数据源）",
                        "mdi-database-search-outline",
                        [
                            _row(
                                _switch("src_r18dev", "R18.dev", md=4, tip="有码主力数据源"),
                                _switch("src_dmm", "DMM / FANZA", md=4, tip="官方元数据与高清剧照"),
                                _switch("src_javbus", "JavBus", md=4, tip="经典综合数据源"),
                            ),
                            _row(
                                _switch("src_javdb", "JavDB", md=4, tip="社区热门综合源（可配合下方 Cookie）"),
                                _switch("src_avbase", "AVBASE", md=4, tip="高清无水印封面与简介"),
                                _switch("src_mgstage", "MGStage", md=4, tip="素人作品数据源"),
                            ),
                            _row(
                                _switch("src_jav321", "Jav321", md=4, tip="素人主力数据源"),
                                _switch("src_javmenu", "JavMenu", md=4, tip="老片与国产兜底"),
                                _switch("src_javgg", "JavGG", md=4, tip="冷门早期作品兜底"),
                            ),
                            _row(
                                _switch("src_fc2", "FC2", md=4, tip="FC2 素人作品源"),
                                _switch("src_madou", "麻豆 / 国产", md=4, tip="国产传媒作品源"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            _row(
                                _field("VTextField", "javdb_cookie", "JavDB Cookie（可选）", md=12, autocomplete="off", placeholder="仅需登录才可见的条目使用"),
                            ),
                        ],
                    ),
                    (
                        "离线翻译词典包（JavHub · SQLite 索引）",
                        "mdi-book-open-page-variant-outline",
                        [
                            {
                                "component": "VAlert",
                                "props": {
                                    "type": dp_alert_type,
                                    "variant": "tonal",
                                    "density": "compact",
                                    "class": "mb-3 text-body-2",
                                    "title": dp_alert_title,
                                },
                                "text": dp_alert_text,
                            },
                            _row(
                                _field(
                                    "VTextField",
                                    "dict_pack_url",
                                    "词典包源地址（可选）",
                                    md=12,
                                    placeholder=DEFAULT_DICT_PACK_BASE_URL,
                                    hint="默认从 JavHub 公开 translations 分支拉取（仅非商业使用），本地缓存为 SQLite 并支持 SHA-256 校验；可在 translations/overrides.json 自定义纠偏词条",
                                    persistentHint=True,
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "词典同步开关（鼠标悬停 ? 可查看说明）"},
                            _row(
                                _switch("dict_pack_enabled", "启用离线词典包", md=6, tip="开启后离线毫秒级转换女优名、分类标签、片商、厂牌与缓存标题"),
                                _switch("dict_pack_skip_titles", "跳过词典包标题", md=6, tip="仅用词典包中文化女优/分类标签/片商/厂牌，标题全部交由当前 AI（如本地 14B）实时精译"),
                            ),
                            _row(
                                _switch("dict_pack_auto_update", "每 24 小时检查更新", md=6, tip="每 24 小时比对上游 version.txt 与 SHA-256 增量更新"),
                                _switch("dict_pack_sync_now", "保存后立即同步", md=6, tip="保存配置后立刻触发一次词典同步", color="success"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        cur_cfg = getattr(self, "_config", None) or {}
        tg_bot_obj = getattr(self, "_tg_bot", None)
        tg_is_active = bool(tg_bot_obj is not None and bool(cur_cfg.get("tg_bot_enabled", False)))
        tg_cmd_str = str(cur_cfg.get("tg_bot_command") or "/lx").strip() or "/lx"
        tg_prog_min = int(cur_cfg.get("tg_bot_progress_interval", 30) or 0)

        artwork_sub_tab_panel = [
            *_section_header("封面与字幕", "配置竖版海报角标样式、可选样品剧照下载，以及 4 级中文字幕自动同步与音轨校轴。"),
            _panels(
                "_exp_artwork",
                [
                    (
                        "海报角标、字体与实时预览",
                        "mdi-palette-swatch",
                        [
                            _row(
                                _field("VSelect", "watermark_style", "水印风格", md=3, items=[{"title": s["title"], "value": s["id"]} for s in WATERMARK_STYLES]),
                                _field(
                                    "VSelect",
                                    "watermark_position",
                                    "水印位置",
                                    md=3,
                                    items=[
                                        {"title": "左上角", "value": "top_left"},
                                        {"title": "右上角", "value": "top_right"},
                                        {"title": "左下角", "value": "bottom_left"},
                                        {"title": "右下角", "value": "bottom_right"},
                                    ],
                                ),
                                _field("VSelect", "watermark_font", "角标字体", md=3, items=[{"title": f["title"], "value": f["id"]} for f in WATERMARK_FONTS]),
                                _field(
                                    "VCombobox",
                                    "watermark_custom_font",
                                    "自定义字体路径",
                                    md=3,
                                    items=list_custom_font_files(),
                                    placeholder="/config/plugins/JavOrganizer/fonts/myfont.ttf",
                                    clearable=True,
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "角标渲染选项"},
                            _row(
                                _switch("watermark_enabled", "启用封面角标", md=6, tip="在竖版海报上叠加中字/LTX/4K 等角标"),
                                _switch("watermark_thumb", "缩略图同步打标", md=6, tip="生成 Emby 横版缩略图时同步渲染角标"),
                                _switch("watermark_crack_model", "区分破解模型(LTX等)", md=6, tip="LTX 等破解作品角标直接显示 LTX 字样而非通用「破解」"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "点击下方任意角标卡片即可切换选中并实时预览："},
                            {"component": "VRow", "props": {"dense": True}, "content": preview_cards},
                        ],
                    ),
                    (
                        "样品剧照下载 (extrafanart)",
                        "mdi-image-multiple",
                        [
                            _row(
                                _field(
                                    "VTextField",
                                    "extrafanart_max",
                                    "每部最多下载剧照张数",
                                    md=12,
                                    type="number",
                                    hint="保存到 extrafanart/fanart1..N.jpg 供 Emby 艺术图展示（建议 4~6 张，上限 12；115 模式会增加对应上传请求）",
                                    persistentHint=True,
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            _row(
                                _switch("extrafanart_enabled", "下载样品剧照 (extrafanart)", md=6, tip="从刮削源下载官方样品剧照（大批量整理 115 建议按需开启）"),
                            ),
                        ],
                    ),
                    (
                        "中文字幕自动同步（4 级多源 + 免安装音轨校轴）",
                        "mdi-subtitles-outline",
                        [
                            _row(
                                _field("VTextField", "opensubtitles_api_key", "OpenSubtitles API Key（可选）", md=4, autocomplete="off", placeholder="免费 Api-Key"),
                                _field("VTextField", "subdl_api_key", "SubDL API Key（可选）", md=4, autocomplete="off", placeholder="免费 API Key"),
                                _field("VPathField", "local_sub_dir", "本地字幕库目录（可选）", md=4, storage="local", placeholder="/downloads/subtitles（优先匹配）"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "① 字幕源开关"},
                            _row(
                                _switch("sub_enabled", "同步下载中文字幕", md=6, tip="整理时自动搜索匹配与视频时长一致的高分中文字幕"),
                                _switch("sub_cloud_cid", "115 影片指纹匹配", md=6, tip="开启迅雷字幕时从 115 分段读取 60 KiB，失败自动按番号搜索"),
                                _switch("sub_thunder", "迅雷 CID/番号字幕", md=6, tip="查询迅雷云字幕接口"),
                                _switch("sub_subtitlecat", "SubtitleCat 字幕", md=6, tip="优先抓取原生中字并按点赞与时长筛选"),
                                _switch("sub_opensubtitles", "OpenSubtitles 字幕", md=6, tip="需配合免费 OpenSubtitles API Key 使用"),
                                _switch("sub_subdl", "SubDL 字幕", md=6, tip="需配合免费 SubDL API Key 使用"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "② 字幕保护与校轴增强（鼠标悬停 ? 可查看说明）"},
                            _row(
                                _switch("sub_skip_if_hardsub", "已有硬字幕跳过在线", md=6, tip="检测到 -C / -UC 等硬字幕后缀或同级自带字幕时跳过在线下载"),
                                _switch("sub_auto_badge", "命中字幕自动加中字标", md=6, tip="下载到外挂中文字幕时自动补加「中字」角标与 -C 后缀"),
                            ),
                            _row(
                                _switch("sub_translate_foreign", "AI 翻译外语字幕", md=6, tip="仅搜到日文/英文字幕时自动调用 AI 译为简体中文"),
                                _switch("sub_ffsubsync", "本地音轨自动校轴", md=6, tip="利用容器内置 ffmpeg + FFT 自动校准片头广告造成的音画偏移（免安装）"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        external_tab_panel = [
            *_section_header("外部联动", "集中配置 OneSTRM 生成 STRM 通知、Emby 局部刷新与独立 Telegram 机器人。"),
            _panels(
                "_exp_external",
                [
                    (
                        "OneSTRM Webhook 与 Emby 刷新",
                        "mdi-emby",
                        [
                            _row(
                                _field("VTextField", "webhook_url", "OneSTRM Webhook", md=8, placeholder="http://172.17.0.1:18003/update_db/moviepilot"),
                                _field("VTextField", "emby_refresh_delay", "Emby 刷新延迟（秒）", md=4, type="number"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            _row(
                                _switch("emby_refresh_enabled", "自动刷新 Emby 与女优头像", md=6, tip="入库或触发 STRM 后自动通知 Emby 局部刷新并推送女优高清头像"),
                            ),
                        ],
                    ),
                    (
                        "独立 TG 机器人（远程离线 · 进度播报 · 精简日志）",
                        "mdi-robot-outline",
                        [
                            {
                                "component": "VAlert",
                                "props": {
                                    "type": "success" if tg_is_active else "info",
                                    "variant": "tonal",
                                    "density": "compact",
                                    "class": "mb-3 text-body-2",
                                    "title": "TG 机器人轮询运行中" if tg_is_active else "TG 机器人未启用",
                                },
                                "text": (
                                    f"监听指令：{tg_cmd_str} · 定时进度播报："
                                    + (f"每 {tg_prog_min} 分钟" if (bool(cur_cfg.get("tg_bot_progress_enabled", True)) and tg_prog_min > 0) else "已关闭")
                                    if tg_is_active
                                    else "填写下方 Bot Token 与 Chat ID 并开启开关保存后，即可在 Telegram 中直接提交离线链接、查看精简日志或控制手动任务。"
                                ),
                            },
                            _row(
                                _field(
                                    "VTextField",
                                    "tg_bot_token",
                                    "Telegram Bot Token",
                                    md=6,
                                    autocomplete="off",
                                    placeholder="123456789:AAxxxxxxxxxxxxxxxxxxxxxxxxx",
                                ),
                                _field("VTextField", "tg_bot_chat_ids", "允许的 Chat ID（可选）", md=6, placeholder="多个用英文逗号分隔，留空不限制"),
                            ),
                            _row(
                                _field("VTextField", "tg_bot_command", "触发命令", md=6, placeholder="/lx"),
                                _field("VTextField", "tg_bot_progress_interval", "进度间隔（分）", md=6, type="number", placeholder="30"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "机器人开关与测试"},
                            _row(
                                _switch("tg_bot_enabled", "启用独立 TG 机器人", md=6, tip="启动长轮询监听 TG 私聊/群消息中的离线链接与控制命令"),
                                _switch("tg_bot_progress_enabled", "定时推送离线与刮削进度", md=6, tip="批量离线或手动整理运行中每隔设定分钟数推送进度到 TG"),
                                _switch("tg_bot_test_run_once", "保存后发送 TG 测试消息", md=6, tip="保存设置后向目标 Chat ID 发送一条测试通知验证连通性", color="info"),
                            ),
                            {
                                "component": "VAlert",
                                "props": {"type": "info", "variant": "tonal", "class": "mt-2 text-body-2", "title": "TG 机器人常用命令"},
                                "text": "• /lx <链接>（或直接发 ed2k/magnet/.txt/.zip） |  • /status（离线进度）  |  • /manual（手动进度）  |  • /scrape（刮削进度）\n• /rescrape（手动刮削） |  • /stopmanual / /resumemanual  |  • /logs（100行精简日志）  |  • /version / /update",
                            },
                        ],
                    ),
                ],
            ),
        ]

        mteam_tab_panel = [
            *_section_header("馒头与删种", "独立管理 M-Team LTX 自动搜索推种过滤条件、并发限流与入库后 qB 自动删种。"),
            _panels(
                "_exp_mteam",
                [
                    (
                        "M-Team LTX 自动检索与过滤",
                        "mdi-magnify-scan",
                        [
                            _row(
                                _field("VTextField", "mteam_keyword", "搜索关键词", md=3, placeholder="LTX"),
                                _field("VTextField", "mteam_min_seeders", "最少做种数", md=3, type="number"),
                                _field("VTextField", "mteam_max_pages", "每次最多翻页", md=3, type="number"),
                                _field("VTextField", "mteam_interval", "轮询间隔（分钟）", md=3, type="number"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "过滤与推种开关（鼠标悬停 ? 可查看说明）"},
                            _row(
                                _switch("mteam_enabled", "启用自动滚动拉取", md=6, tip="按间隔拉取。因空间不足自动暂停的下载会在空间充足后恢复，手动暂停保持不变。"),
                                _switch("mteam_only_free", "仅限 Free / 站免", md=6, tip="跳过不免费的种子以保护分享率"),
                            ),
                            _row(
                                _switch("mteam_only_chinese", "仅限中字标签/标题", md=6, tip="仅抓取自带中字标识的种子"),
                                _switch("mteam_run_once", "保存后立即拉取一批", md=6, tip="保存配置后立刻在后台执行一轮推种", color="success"),
                            ),
                        ],
                    ),
                    (
                        "并发限流、空间保护与自动删种",
                        "mdi-harddisk",
                        [
                            _row(
                                _field("VTextField", "mteam_max_active", "qB 最大同时下载数", md=4, type="number"),
                                _field("VTextField", "mteam_batch_limit", "单轮最多推送部数", md=4, type="number"),
                                _field("VTextField", "mteam_max_size_gb", "单部体积上限（GB）", md=4, type="number"),
                            ),
                            _row(
                                _field("VTextField", "mteam_min_free_gb", "下载盘最低剩余空间（GB）", md=6, type="number"),
                                _field("VTextField", "qb_auto_delete_delay", "延迟删种（分钟）", md=6, type="number"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            _row(
                                _switch("qb_limit_115_upload", "115 实际上传时限制 qB 上传", md=6,
                                        tip="实际分片上传时将 qB 上传限制为 100 KiB/s，完成或失败后恢复。秒传和更低的上限保持不变。"),
                                _switch("qb_auto_delete_enabled", "整理完成后自动删种", md=6, tip="核验主片后按延迟清理自有种子、随附海报、NFO 和已识别的附赠视频。分盘不按附赠文件处理。"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        offline_file_options = self._list_batch_offline_files()
        bo_mgr_form = getattr(self, "_batch_offline", None)
        if bo_mgr_form is None and hasattr(self, "_data_dir"):
            bo_mgr_form = self._build_batch_offline_manager()
        bo_st_form = bo_mgr_form.get_status() if bo_mgr_form is not None else {}
        bo_f_status = str(bo_st_form.get("status") or "idle")
        bo_f_total = int(bo_st_form.get("total_items") or 0)
        bo_f_idx = int(bo_st_form.get("next_index") or 0)
        bo_f_chip_color = (
            "primary" if bo_f_status == "running"
            else ("warning" if bo_f_status == "paused" else ("success" if bo_f_status == "completed" else "secondary"))
        )
        bo_f_chips = [
            {
                "component": "VChip",
                "props": {"size": "small", "variant": "tonal", "color": bo_f_chip_color},
                "text": f"状态: {bo_f_status} ({bo_f_idx}/{bo_f_total})" if bo_f_total > 0 else "队列: 空闲",
            },
        ]
        if bo_st_form.get("paused_reason"):
            bo_f_chips.append(
                {
                    "component": "VChip",
                    "props": {"size": "small", "variant": "tonal", "color": "warning"},
                    "text": str(bo_st_form["paused_reason"])[:60],
                }
            )

        bo_upload_handler = (
            "(val) => { "
            "const f = Array.isArray(val) ? val[0] : val; "
            "if (!f) { model.batch_offline_upload_name = ''; model.batch_offline_upload_b64 = ''; model._bo_upload_tip = ''; return; } "
            "if (f.size > 20 * 1024 * 1024) { model._bo_upload_tip = '文件超过 20MB，请压缩成 .zip 或改用服务器路径'; return; } "
            "model._bo_upload_tip = '正在读取 ' + f.name + ' ...'; "
            "const r = new FileReader(); "
            "r.onload = () => { "
            "const s = String(r.result || ''); "
            "model.batch_offline_upload_name = f.name; "
            "model.batch_offline_upload_b64 = s.includes(',') ? s.split(',')[1] : s; "
            "model._bo_upload_tip = '已就绪: ' + f.name + ' (' + Math.max(1, Math.round(f.size / 1024)) + ' KB)，请点击右下角「保存」上传并导入'; "
            "}; "
            "r.readAsDataURL(f); "
            "}"
        )

        offline_tab_panel = [
            *_section_header("115 批量离线", "直接从电脑/手机上传 .txt / .zip 链接包、从下拉选服务器已有文件或直接粘贴链接，支持包内+已有库去重、分批防风控与配额断点续跑。"),
            {
                "component": "VCard",
                "props": {"variant": "outlined", "rounded": "lg", "class": "pa-3 mb-3"},
                "content": [
                    {
                        "component": "div",
                        "props": {"class": "d-flex align-center justify-space-between flex-wrap ga-2"},
                        "content": [
                            {
                                "component": "div",
                                "props": {"class": "d-flex align-center flex-wrap ga-2"},
                                "content": [
                                    {"component": "VIcon", "props": {"icon": "mdi-cloud-upload-outline", "color": "primary", "size": "small"}},
                                    {"component": "span", "props": {"class": "text-body-2 font-weight-medium"}, "text": "当前批量离线队列"},
                                    *bo_f_chips,
                                ],
                            },
                            {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": f"服务器可选文件: {len(offline_file_options)} 个"},
                        ],
                    }
                ],
            },
            _row(
                _col(
                    {
                        "component": "VFileInput",
                        "props": {
                            "label": "直接上传 .txt / .zip 链接文件（电脑/手机直选，最大 20MB）",
                            "accept": ".txt,.zip,.list,.urls,.csv",
                            "prependIcon": "",
                            "prependInnerIcon": "mdi-file-upload-outline",
                            "variant": "outlined",
                            "density": "comfortable",
                            "clearable": True,
                            "showSize": True,
                            "persistentHint": True,
                            "hideDetails": False,
                            "hint": "{{ _bo_upload_tip || '选择本地 .txt / .zip 文件后，选好下方操作并点右下角「保存」即上传导入' }}",
                            "onUpdate:modelValue": bo_upload_handler,
                        },
                    },
                    md=8,
                ),
                _field("VTextField", "batch_offline_zip_pwd", "ZIP 解压密码（可选）", md=4, autocomplete="off", placeholder="无密码可留空"),
            ),
            _row(
                _field(
                    "VCombobox",
                    "batch_offline_file",
                    "或选择服务器已有 .txt / .zip 文件（下拉直接点选或手填路径）",
                    md=12,
                    items=offline_file_options,
                    clearable=True,
                    placeholder="/config/plugins/JavOrganizer/uploads/links.zip",
                    hint="已自动扫描 /config/plugins/JavOrganizer/（含 uploads/）与 /downloads 下的 .txt/.zip 文件；上传文件保存后也会自动填入此处",
                    persistentHint=True,
                ),
            ),
            _row(
                _field("VTextarea", "batch_offline_links", "或直接粘贴离线链接（每行一条，可选）", md=12, rows=3, placeholder="ed2k://|file|...\nmagnet:?xt=urn:btih:..."),
            ),
            _row(
                _field("VTextField", "batch_offline_target_dir", "115 离线转存目录（可选）", md=4, placeholder="留空默认与 115 监控目录一致（不存在自动创建）"),
                _field("VCombobox", "batch_offline_suffix", "自动添加后缀（可选）", md=4, items=["LTX", "LTX-C", "UC", "U", "C", "4K"], clearable=True, placeholder="如 LTX（原文件缺后缀时自动补齐防入错库）"),
                _field("VTextField", "batch_offline_keywords", "关键词筛选（可选，逗号分隔）", md=4, placeholder="如：LTX,破解,中字（留空不筛选）"),
            ),
            _row(
                _field("VTextField", "batch_offline_batch_size", "每批链接数（1~100）", md=4, type="number"),
                _field("VTextField", "batch_offline_cooldown", "批次间隔冷却（秒）", md=4, type="number"),
                _field(
                    "VSelect",
                    "batch_offline_action",
                    "保存后批量离线操作",
                    md=4,
                    items=[
                        {"title": "不操作（保持当前状态）", "value": "none"},
                        {"title": "保存后启动 / 继续断点", "value": "start"},
                        {"title": "仅导入去重队列暂不启动", "value": "import"},
                        {"title": "暂停当前批量任务", "value": "pause"},
                        {"title": "重置并清空当前队列", "value": "reset"},
                    ],
                ),
            ),
            {"component": "VDivider", "props": {"class": "my-3"}},
            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "离线去重与通知选项（鼠标悬停 ? 可查看说明）"},
            _row(
                _switch("batch_offline_ed2k_only", "仅提交 ed2k 链接", md=6, tip="过滤磁力只保留秒离线率更高的 ed2k"),
                _switch("batch_offline_dedup", "包内 + 已有库双重去重", md=6, tip="包内按番号留最优版本并排除库内已入库影片"),
                _switch("batch_offline_notify", "CK 失效 / 进度通知", md=6, tip="Cookie 失效、风控或离线完成时推送告警通知"),
                _switch(
                    "batch_offline_clean_junk",
                    "离线后清理广告垃圾",
                    md=6,
                    tip="提交后顺手将该批次伴生的 .url / .html / .lnk / 广告图与小广告片移入 115 回收站，保留正片与字幕",
                    color="success",
                ),
                _switch(
                    "batch_offline_download_only",
                    "仅离线下载（不刮削）",
                    md=6,
                    tip="仅分批提交 115 离线，不触发刮削扫描也不等待目录消化（按冷却间隔连续推）；建议上方转存目录填非监控目录（如 /离线下载）",
                    color="warning",
                ),
            ),
        ]

        tools_tab_panel = [
            *_section_header("运行维护", "执行结果见插件详情。媒体库按整理历史每页检查 20 项，修复只补缺失附件。"),
            _row(
                _field("VSelect", "maintenance_action", "操作", md=6, items=[
                    {"title": a, "value": b} for a,b in [
                        ("媒体库检查及版本对比", "audit"), ("预览下方手动整理路径", "preview"),
                        ("按历史 ID 补缺失附件", "repair"), ("按历史 ID 补翻并更新 NFO（保留备份）", "translate"),
                        ("按 115 编号重试", "retry"), ("标记已人工复核，保留源文件", "review")]]),
                _field("VTextField", "maintenance_ids", "编号或历史 ID（逗号分隔）", md=6)),
            _row(
                _field("VTextField", "maintenance_number", "纠正番号（单条重试）", md=4),
                _field("VTextField", "maintenance_before", "检查游标（首批留空）", md=4, type="number"),
                _switch("maintenance_run", "保存后执行一次", md=4)),
            _row(_switch("quota_alert", "115 额度恢复提醒", md=4),
                 _switch("quota_resume", "额度恢复后自动续传", md=4, tip="仅恢复因额度不足暂停的队列，包括升级前断点"),
                 _switch("daily_summary", "每日整理汇总", md=4)),

            *_section_header("手动工具", "按需展开工具面板：手动整理/原地补缺/失败补传、库内去重与空目录清理、批量 AI 重译（115 批量离线已移至左侧独立菜单）。"),
            _panels(
                "_exp_tools",
                [
                    (
                        "手动指定目录整理 / 原地重刮 / 补传与中止",
                        "mdi-folder-refresh-outline",
                        [
                            _row(
                                _field(
                                    "VTextarea",
                                    "manual_rescrape_dir",
                                    "待整理的目录或路径（本地或 115）",
                                    md=12,
                                    rows=2,
                                    placeholder="/云下载/待整理 或 /media/jav/censored/ABF-399",
                                    hint="支持单个影片、单个目录或父目录批量（一行一个，最多递归3层）；按当前分流与命名规则整理入库",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _field("VTextField", "manual_rescrape_number", "强制指定番号（可选）", md=4, placeholder="留空自动识别，如 ABF-399"),
                                _field(
                                    "VSelect",
                                    "manual_rescrape_forced_tag",
                                    "强制特征标记（可选）",
                                    md=4,
                                    items=[
                                        {"title": "自动识别（按文件名与馒头记录）", "value": ""},
                                        {"title": "LTX 破解（移至无码破解并打 LTX 角标）", "value": "ltx"},
                                        {"title": "无码破解（移至无码破解并保留/打破解标）", "value": "cracked"},
                                        {"title": "无码流出（移至无码流出并打流出角标）", "value": "leak"},
                                        {"title": "普通无码（移至无码目录）", "value": "uncensored"},
                                        {"title": "补标中字（叠加中字标签与 -C 后缀）", "value": "chinese"},
                                    ],
                                ),
                                _field(
                                    "VSelect",
                                    "manual_rescrape_on_exists",
                                    "目标已存在处理方式",
                                    md=4,
                                    items=[
                                        {"title": "跳过不覆盖（推荐）", "value": "skip"},
                                        {"title": "同大小移入指定目录(未填则跳过)，不同大小保留 Emby 多版本", "value": "rename_diff_size"},
                                        {"title": "总是重命名保留 Emby 多版本 ( - 画质/版本2)", "value": "rename"},
                                        {"title": "跳过入库并将源文件移至指定目录", "value": "move_dup"},
                                        {"title": "仅刷新目标封面与 NFO", "value": "refresh"},
                                        {"title": "覆盖替换目标视频", "value": "overwrite"},
                                    ],
                                ),
                            ),
                            _row(
                                _field("VTextField", "manual_rescrape_delay", "单部刮削间隔（秒）", md=6, type="number", placeholder="0", hint="每整理完一部后的等待秒数，0 为不等待", persistentHint=True),
                                _field("VTextField", "cloud115_upload_delay", "115 文件上传间隔（秒）", md=6, type="number", placeholder="0.5", hint="同部影片 NFO / 封面 / 剧照 / 字幕间的上传间隔（默认 0.5 秒）", persistentHint=True),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "基础选项（鼠标悬停 ? 可查看说明）"},
                            _row(
                                _switch("manual_rescrape_refresh_artwork", "重下封面并重绘角标", md=6, tip="重新下载海报与横图并按当前角标样式重绘"),
                                _switch("manual_rescrape_sync_emby", "同步刷新 Emby 与头像", md=6, tip="整理完成后触发 Emby 局部刷新并同步女优高清头像"),
                                _switch("manual_rescrape_run_once", "保存后立即执行整理", md=6, tip="保存配置后立即在后台启动本次手动整理任务", color="success"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "原地重刮 / 补缺模式（不移动原目录）"},
                            _row(
                                _switch("manual_rescrape_in_place", "原地重刮", md=6, tip="仅更新封面、NFO 与字幕，不移动或重命名视频文件"),
                                _switch("manual_rescrape_fill_missing", "原地重刮仅补缺", md=6, tip="已有 .nfo 与封面时跳过；若开启剧照且缺 extrafanart 也会自动补全"),
                            ),
                            _row(
                                _switch("manual_rescrape_in_place_mkdir", "原地按部建子目录", md=6, tip="就地一部一文件夹：在当前目录下以视频文件名新建子文件夹并移入同部文件"),
                                _switch("manual_rescrape_sub_only", "仅下载字幕", md=6, tip="仅补下中文字幕，不重刮封面与 NFO，不移动或重命名视频"),
                            ),
                            _row(
                                _switch(
                                    "manual_rescrape_force_redownload_sub",
                                    "强制重下覆盖已有字幕",
                                    md=6,
                                    tip="配合「仅下载字幕」使用：关闭时已有同级字幕则跳过补缺；开启后忽略已有字幕并先删旧再重下覆盖（适合用新规则重刷错片字幕）",
                                    color="warning",
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "任务控制与补传"},
                            _row(
                                _switch(
                                    "manual_retry_pending_uploads",
                                    f"补传失败封面/NFO ({len(self._get_pending_115_uploads())})",
                                    md=6,
                                    tip="一键补传此前 115 上传失败的元数据、封面与剧照（括号内为当前待补传目录数）",
                                    color="warning",
                                ),
                                _switch(
                                    "manual_rescrape_resume_now",
                                    f"续跑中断任务 ({len(self._get_manual_resume_info().get('remaining_paths') or [])})",
                                    md=6,
                                    tip="从上次风控或手动中断的断点继续处理剩余影片（括号内为剩余部数）",
                                    color="info",
                                ),
                                _switch("manual_rescrape_stop_now", "立即停止当前任务", md=6, tip="安全中断当前正在运行的手动整理、原地重刮或补传任务", color="error"),
                            ),
                        ],
                    ),
                    (
                        "库内去重与空目录清理（本地 / 115）",
                        "mdi-broom",
                        [
                            _row(
                                _field("VTextField", "dedup_scan_dir", "扫描去重目录（本地 / 115）", md=6, placeholder="/media/jav/uncensored（多目录用逗号分隔）"),
                                _field("VTextField", "dedup_115_delay", "115 请求间隔（秒）", md=3, type="number", placeholder="0.5"),
                                _field("VTextField", "dedup_max_dirs", "115 单次最多扫描目录数", md=3, type="number", placeholder="200"),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "清理选项与执行"},
                            _row(
                                _switch("dedup_clean_empty_dirs", "清理无视频空目录", md=6, tip="同步清理不含任何视频文件的空目录与残留系统元数据目录"),
                                _switch("dedup_dry_run", "仅试运行预览", md=6, tip="只扫描统计不实际删除，并缓存结果 2 小时"),
                                _switch("dedup_run_once", "保存后立即执行去重清理", md=6, tip="保存配置后立即在后台启动去重与空目录清理", color="success"),
                            ),
                        ],
                    ),
                    (
                        "批量 AI 重译历史库（含缺简介补刮）",
                        "mdi-auto-fix",
                        [
                            _row(
                                _field(
                                    "VTextField",
                                    "batch_retranslate_since",
                                    "起始入库时间 (since)",
                                    md=12,
                                    placeholder="2026-12-01 19:30:00",
                                    hint="仅处理该时间之后整理成功的影片",
                                    persistentHint=True,
                                ),
                            ),
                            {"component": "VDivider", "props": {"class": "my-3"}},
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2"}, "text": "重译选项与执行"},
                            _row(
                                _switch("batch_retranslate_rescrape_missing", "缺简介尝试补刮", md=6, tip="老条目缺失剧情简介时尝试补刮并翻译"),
                                _switch("batch_retranslate_upload_115", "同步覆盖 115 NFO", md=6, tip="重译后同步覆盖云端 115 .nfo 文件"),
                                _switch("batch_retranslate_sync_emby", "同步更新 Emby 元数据", md=6, tip="写完 NFO 后触发 Emby 刷新标题与简介"),
                                _switch("batch_retranslate_reset_checkpoint", "清空断点从头重译", md=6, tip="忽略上次进度游标，按起始时间重新全部重译"),
                                _switch("batch_retranslate_run_once", "保存后立即启动批量重译", md=6, tip="保存后在后台启动断点续跑重译", color="success"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        def _naming_preview_expr(
            sample_num: str,
            sample_suf: str,
            sample_actors: List[str],
            sample_title: str,
            sample_orig: str,
            sample_year: str,
            sample_date: str,
            sample_studio: str,
            sample_label: str,
            sample_series: str,
            sample_brand: str,
            sample_conds: List[str],
            show_sidecars: bool = False,
        ) -> str:
            payload = {
                "num": sample_num,
                "suf": sample_suf,
                "actors": sample_actors,
                "title": sample_title,
                "orig": sample_orig,
                "year": sample_year,
                "date": sample_date,
                "studio": sample_studio,
                "label": sample_label,
                "series": sample_series,
                "brand": sample_brand,
                "conds": sample_conds,
                "sidecars": show_sidecars,
            }
            s_json = json.dumps(payload, ensure_ascii=False)
            js = (
                "(() => { try { "
                f"const s = {s_json}; "
                "const m = model || {}; "
                "const san = (v, mx=80) => { "
                "  let x = String(v || '').replace(/[\\\\/:*?\"<>|\\r\\n\\t]+/g, ' ').replace(/\\s+/g, ' ').replace(/^[ .]+|[ .]+$/g, ''); "
                "  if (mx > 0 && x.length > mx) x = x.slice(0, mx).replace(/^[ .]+|[ .]+$/g, ''); "
                "  return x; "
                "}; "
                "const unk = san(m.unknown_actor || '佚名', 40) || '佚名'; "
                "const mlbl = san(m.multi_actor_label || '多人合演', 40) || '多人合演'; "
                "const rawThr = m.multi_actor_threshold; "
                "const parsedThr = parseInt(rawThr, 10); "
                "const thr = (rawThr === undefined || rawThr === null || rawThr === '' || Number.isNaN(parsedThr)) ? 3 : Math.max(0, parsedThr); "
                "const names = []; "
                "for (const a of s.actors) { const nm = san(a, 60); if (nm && !names.includes(nm)) names.push(nm); } "
                "const actor = !names.length ? unk : (thr > 0 && names.length > thr ? mlbl : names[0]); "
                "const actors = !names.length ? unk : (san(names.slice(0, 3).join(', '), 80) || names[0]); "
                "const ps = m.preserve_suffix !== false; "
                "const stemRaw = ps ? (s.num + s.suf) : s.num; "
                "const sufRaw = ps ? s.suf : ''; "
                "const ctx = { "
                "  number: san(s.num, 50) || s.num, "
                "  stem: san(stemRaw, 80) || s.num, "
                "  suffix: san(sufRaw, 40), "
                "  part: '', "
                "  actor: actor, "
                "  actors: actors, "
                "  title: san(s.title, 80) || s.num, "
                "  original_title: san(s.orig, 80) || s.num, "
                "  year: san(s.year || '未知年份', 10), "
                "  date: san(s.date || '未知日期', 20), "
                "  studio: san(s.studio || '未知厂商', 50) || '未知厂商', "
                "  maker: san(s.studio || '未知厂商', 50) || '未知厂商', "
                "  label: san(s.label || '未知厂牌', 50), "
                "  series: san(s.series || '无系列', 50), "
                "  brand: san(s.brand || s.studio || '其他', 50) "
                "}; "
                "const exp = (tpl, isDir) => { "
                "  const raw = String(tpl || '').trim(); "
                "  if (!raw) return isDir ? ctx.number : ctx.stem; "
                "  const out = raw.replace(/\\{([a-z_]+)\\}/g, (_, k) => ctx[k] !== undefined ? ctx[k] : ''); "
                "  if (isDir) { "
                "    const segs = out.replace(/\\\\/g, '/').split('/').map(p => san(p, 100)).filter(p => p && p !== '.' && p !== '..'); "
                "    return segs.length ? segs.join('/') : ctx.number; "
                "  } "
                "  const cf = san(out, 120); "
                "  return (cf && cf !== '.' && cf !== '..') ? cf : ctx.stem; "
                "}; "
                "let base = '/' + String(m.target_115_root || '/媒体库/小姐姐/岛国AV/有码').trim().replace(/^\\/+|\\/+$/g, ''); "
                "const rules = String(m.routing_rules || '').split(/\\r?\\n/); "
                "const alias = { '流出': 'leak', '无码': 'uncensored', '無碼': 'uncensored', '破解': 'cracked', '中字': 'chinese', 'sub': 'chinese', '素人': 'amateur', '国产': 'domestic', '國產': 'domestic' }; "
                "for (const ln of rules) { "
                "  const l = ln.trim(); "
                "  if (!l || l.startsWith('#')) continue; "
                "  const sp = l.includes('=>') ? l.split('=>') : (l.includes('=') ? l.split('=') : null); "
                "  if (!sp || sp.length < 2) continue; "
                "  const cTokens = sp[0].trim().toLowerCase().replace(/,/g, '|').split('|').map(x => alias[x.trim()] || x.trim()).filter(Boolean); "
                "  if (cTokens.some(t => s.conds.includes(t))) { "
                "    const tgt = sp.slice(1).join('=').trim().replace(/\\{([a-z_]+)\\}/g, (_, k) => ctx[k] !== undefined ? ctx[k] : ''); "
                "    const bSegs = tgt.split('/').map(p => san(p, 80)).filter(p => p && p !== '.' && p !== '..'); "
                "    if (bSegs.length) base = '/' + bSegs.join('/'); "
                "    break; "
                "  } "
                "} "
                "const relFolder = exp(m.folder_template || '{number}', true); "
                "const fileStem = exp(m.file_template || '{stem}', false); "
                "if (s.sidecars) return fileStem + '.nfo  |  ' + fileStem + '-poster.jpg  |  ' + fileStem + '-fanart.jpg  |  ' + fileStem + '.chs.srt'; "
                "return base + '/' + relFolder + '/' + fileStem + '.mp4'; "
                "} catch (e) { return '预览计算异常: ' + e.message; } })()"
            )
            return "{{ " + js + " }}"

        naming_tab_panel = [
            *_section_header("输出命名与女优分类", "自定义子目录层级与文件命名模板（支持按女优/年份/厂商分类），仅影响新入库影片，不影响已入库目录。"),
            _row(
                _field(
                    "VCombobox",
                    "folder_template",
                    "子目录模板",
                    md=6,
                    items=[
                        "{number}",
                        "{actor}/{number}",
                        "{actor}/{number} {title}",
                        "{year}/{actor}/{number}",
                        "{studio}/{number}",
                    ],
                    hint="按女优分类建议填 {actor}/{number}；保持原结构请填默认 {number}",
                    persistentHint=True,
                ),
                _field(
                    "VCombobox",
                    "file_template",
                    "文件名模板",
                    md=6,
                    items=[
                        "{stem}",
                        "{number}{suffix}",
                        "{number}{suffix} {title}",
                        "{actor} - {stem}",
                    ],
                    hint="{stem} 为默认标准名（含自动保留的 -LTX/-UC/-C 等后缀与分片）",
                    persistentHint=True,
                ),
            ),
            _row(
                _field(
                    "VTextField",
                    "unknown_actor",
                    "无女优兜底目录名",
                    md=4,
                    placeholder="佚名",
                    hint="素人或未标注女优时的目录名",
                    persistentHint=True,
                ),
                _field(
                    "VTextField",
                    "multi_actor_threshold",
                    "多人合演人数阈值",
                    md=4,
                    type="number",
                    hint="女优人数超过该值归入合演目录；填 0 则始终取第一位主演",
                    persistentHint=True,
                ),
                _field(
                    "VTextField",
                    "multi_actor_label",
                    "多人合演目录名",
                    md=4,
                    placeholder="多人合演",
                    hint="超出多人合演人数阈值时使用的 {actor} 目录名",
                    persistentHint=True,
                ),
            ),
            {
                "component": "VCard",
                "props": {"variant": "outlined", "rounded": "lg", "class": "pa-4 mt-2 mb-3"},
                "content": [
                    {
                        "component": "div",
                        "props": {"class": "d-flex align-center mb-2"},
                        "content": [
                            {"component": "VIcon", "props": {"icon": "mdi-eye-outline", "color": "primary", "size": "small", "class": "me-2"}},
                            {"component": "span", "props": {"class": "text-subtitle-2 font-weight-bold"}, "text": "实时命名预览（修改上方模板或分流规则即刻刷新）"},
                        ],
                    },
                    {
                        "component": "VAlert",
                        "props": {
                            "type": "success",
                            "variant": "tonal",
                            "density": "compact",
                            "class": "mb-2 text-body-2",
                            "title": "示例 1 · 单人主演（无码破解 + 中字）",
                            "text": _naming_preview_expr(
                                "SSIS-001",
                                "-LTX-C",
                                ["三上悠亚"],
                                "完全专属 终极美颜视觉冲击",
                                "完全専属 究極のビジュアル",
                                "2023",
                                "2023-06-27",
                                "S1 NO.1 STYLE",
                                "S1 NO.1 STYLE",
                                "NO.1 STYLE",
                                "S1 NO.1 STYLE",
                                ["cracked", "ltx", "chinese"],
                            ),
                        },
                    },
                    {
                        "component": "VAlert",
                        "props": {
                            "type": "primary",
                            "variant": "tonal",
                            "density": "compact",
                            "class": "mb-2 text-body-2",
                            "title": "示例 2 · 多人合演（4 位女优 · 随阈值实时切换）",
                            "text": _naming_preview_expr(
                                "MIDE-999",
                                "-LTX",
                                ["三上悠亚", "桥本有菜", "桃乃木香奈", "河北彩花"],
                                "梦幻豪华合演特别篇",
                                "夢の豪華共演スペシャル",
                                "2024",
                                "2024-02-15",
                                "MOODYZ",
                                "MOODYZ DIVA",
                                "豪华合演",
                                "MOODYZ",
                                ["cracked", "ltx"],
                            ),
                        },
                    },
                    {
                        "component": "VAlert",
                        "props": {
                            "type": "warning",
                            "variant": "tonal",
                            "density": "compact",
                            "class": "mb-2 text-body-2",
                            "title": "示例 3 · 无女优 / 素人无名（随兜底目录名实时变化）",
                            "text": _naming_preview_expr(
                                "SIRO-1736",
                                "-LTX",
                                [],
                                "续 Nana 20年老豆腐店",
                                "続・なな 20年続くお豆腐屋さん",
                                "2014",
                                "2014-01-12",
                                "シロウトTV",
                                "シロウトTV",
                                "シロウトTV",
                                "シロウトTV",
                                ["cracked", "ltx", "amateur"],
                            ),
                        },
                    },
                    {
                        "component": "VAlert",
                        "props": {
                            "type": "info",
                            "variant": "tonal",
                            "density": "compact",
                            "class": "text-body-2",
                            "title": "配套元数据 / 海报 / 字幕文件名（以示例 1 为例）",
                            "text": _naming_preview_expr(
                                "SSIS-001",
                                "-LTX-C",
                                ["三上悠亚"],
                                "完全专属 终极美颜视觉冲击",
                                "完全専属 究極のビジュアル",
                                "2023",
                                "2023-06-27",
                                "S1 NO.1 STYLE",
                                "S1 NO.1 STYLE",
                                "NO.1 STYLE",
                                "S1 NO.1 STYLE",
                                ["cracked", "ltx", "chinese"],
                                show_sidecars=True,
                            ),
                        },
                    },
                ],
            },
            {
                "component": "VAlert",
                "props": {"type": "info", "variant": "tonal", "class": "mt-2 text-body-2"},
                "text": "可用变量：{number} 番号 | {stem} 含后缀标准名 | {suffix} 纯后缀 | {part} 分片 | {actor} 主力女优/合演分组 | {actors} 前3位女优 | {title} 中文标题 | {original_title} 原标题 | {year} 年份 | {date} 发售日 | {studio} 厂商 | {maker} 制作商 | {label} 厂牌 | {series} 系列 | {brand} 品牌",
            },
        ]

        tab_contents = {
            "base_tab": base_tab_panel,
            "ingest_tab": ingest_tab_panel,
            "naming_tab": naming_tab_panel,
            "scrape_ai_tab": scrape_ai_tab_panel,
            "artwork_sub_tab": artwork_sub_tab_panel,
            "external_tab": external_tab_panel,
            "mteam_tab": mteam_tab_panel,
            "offline_tab": offline_tab_panel,
            "tools_tab": tools_tab_panel,
        }

        pending_up_cnt = len(self._get_pending_115_uploads())
        resume_rem_cnt = len(self._get_manual_resume_info().get("remaining_paths") or [])
        top_chips = [
            {"component": "VChip", "props": {"size": "small", "variant": "tonal", "color": "primary"}, "text": f"JavOrganizer v{self.plugin_version}"},
            {"component": "VChip", "props": {"size": "small", "variant": "tonal", "color": "purple" if self._target_storage() != "local" else "teal"}, "text": f"存储: {self._target_storage()}"},
            {
                "component": "VChip",
                "props": {"size": "small", "variant": "tonal", "color": "success" if dp_status.get("enabled") and dp_status.get("ready") else "secondary"},
                "text": f"词典: SQLite {sum(int(v or 0) for v in dp_counts.values())} 条" if dp_status.get("ready") and dp_status.get("enabled") else ("词典: 已开启(待同步)" if dp_status.get("enabled") else "词典: 未启用"),
            },
            {
                "component": "VChip",
                "props": {"size": "small", "variant": "tonal", "color": "success" if tg_is_active else "secondary"},
                "text": "TG 机器人: 运行中" if tg_is_active else "TG 机器人: 未启用",
            },
        ]
        if pending_up_cnt > 0:
            top_chips.append({"component": "VChip", "props": {"size": "small", "variant": "tonal", "color": "warning"}, "text": f"待补传: {pending_up_cnt} 目录"})
        if resume_rem_cnt > 0:
            top_chips.append({"component": "VChip", "props": {"size": "small", "variant": "tonal", "color": "info"}, "text": f"断点续跑: {resume_rem_cnt} 部"})

        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VCard",
                        "props": {"variant": "outlined", "rounded": "lg", "class": "pa-3 mb-3"},
                        "content": [
                            {
                                "component": "div",
                                "props": {"class": "d-flex align-center justify-space-between flex-wrap ga-2"},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "d-flex align-center flex-wrap ga-2"},
                                        "content": [
                                            {"component": "VIcon", "props": {"icon": "mdi-movie-open-check-outline", "color": "primary", "size": "small"}},
                                            *top_chips,
                                        ],
                                    },
                                    {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": "修改设置后点击右下角「保存」立即生效"},
                                ],
                            }
                        ],
                    },
                    {
                        "component": "VRow",
                        "props": {"align": "start"},
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 3},
                                "content": [
                                    {
                                        "component": "VCard",
                                        "props": {"variant": "outlined", "rounded": "lg", "class": "pa-3"},
                                        "content": [
                                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis font-weight-medium px-3 pb-2"}, "text": "设置导航"},
                                            {
                                                "component": "VTabs",
                                                "props": {
                                                    "model": "_tabs",
                                                    "direction": "vertical",
                                                    "color": "primary",
                                                    "density": "comfortable",
                                                    "hideSlider": True,
                                                },
                                                "content": [
                                                    {
                                                        "component": "VTab",
                                                        "props": {
                                                            "value": val,
                                                            "prependIcon": icon,
                                                            "rounded": "lg",
                                                            "class": "justify-start mb-1 text-none",
                                                            "style": "letter-spacing: normal;",
                                                        },
                                                        "text": title,
                                                    }
                                                    for val, title, icon in nav_tabs
                                                ],
                                            },
                                        ],
                                    }
                                ],
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 9},
                                "content": [
                                    {
                                        "component": "VCard",
                                        "props": {"variant": "outlined", "rounded": "lg", "class": "pa-5"},
                                        "content": [
                                            {
                                                "component": "VWindow",
                                                "props": {"model": "_tabs"},
                                                "content": [
                                                    {
                                                        "component": "VWindowItem",
                                                        "props": {"value": val},
                                                        "content": tab_contents[val],
                                                    }
                                                    for val, _, _ in nav_tabs
                                                ],
                                            }
                                        ],
                                    }
                                ],
                            },
                        ],
                    }
                ],
            }
        ], {
            "_tabs": "base_tab",
            "_exp_ingest": [0, 1],
            "_exp_artwork": [0],
            "_exp_scrape_ai": [0, 2],
            "_exp_external": [0, 1],
            "_exp_mteam": [0, 1],
            "_exp_tools": [0],
            "maintenance_run": False, "maintenance_action": "audit", "maintenance_number": "",
            "maintenance_ids": "", "maintenance_before": "", "quota_alert": False,
            "quota_resume": False, "daily_summary": False,
            "enabled": False,
            "preserve_suffix": True,
            "mirror_local_media": True,
            "use_mp_proxy": True,
            "proxy": "",
            "qb_downloaders": [],
            "target_storage": "u115",
            "cloud115_same_account": False,
            "local_transfer_mode": "link",
            "local_watch_enabled": False,
            "stranded_rescue_enabled": False,
            "local_watch_interval": 5,
            "local_watch_item_delay": 0,
            "local_watch_run_once": False,
            "watch_local_dirs": "/pt/小姐姐/",
            "target_115_root": DEFAULT_TARGET_ROOT,
            "routing_rules": DEFAULT_ROUTING_RULES,
            "folder_template": DEFAULT_FOLDER_TEMPLATE,
            "file_template": DEFAULT_FILE_TEMPLATE,
            "unknown_actor": DEFAULT_UNKNOWN_ACTOR,
            "multi_actor_threshold": DEFAULT_MULTI_ACTOR_THRESHOLD,
            "multi_actor_label": DEFAULT_MULTI_ACTOR_LABEL,
            "sakura_worker": True,
            "ai_provider": "gemini",
            "ai_model": DEFAULT_GEMINI_MODEL,
            "ai_api_key": "",
            "ai_base_url": "",
            "sakura_custom_glossary": "",
            "ai_override_javdb_title": False,
            "plot_translate_mode": "follow_ai",
            "dict_pack_enabled": False,
            "dict_pack_skip_titles": False,
            "dict_pack_url": "",
            "dict_pack_auto_update": True,
            "dict_pack_sync_now": False,
            "watermark_enabled": True,
            "watermark_style": "pill_row",
            "watermark_position": "top_left",
            "watermark_thumb": True,
            "watermark_crack_model": True,
            "watermark_font": "pmzd",
            "watermark_custom_font": "",
            "extrafanart_enabled": False,
            "extrafanart_max": 6,
            "src_r18dev": True,
            "src_dmm": True,
            "src_javbus": True,
            "src_javdb": True,
            "src_avbase": True,
            "src_mgstage": True,
            "src_jav321": True,
            "src_javmenu": True,
            "src_javgg": True,
            "src_fc2": True,
            "src_madou": True,
            "sub_enabled": True,
            "sub_cloud_cid": True,
            "sub_thunder": True,
            "sub_subtitlecat": True,
            "sub_opensubtitles": False,
            "opensubtitles_api_key": "",
            "sub_subdl": False,
            "subdl_api_key": "",
            "sub_skip_if_hardsub": True,
            "sub_ffsubsync": False,
            "sub_translate_foreign": False,
            "sub_auto_badge": True,
            "local_sub_dir": "",
            "cloud115_enabled": True,
            "cloud115_mode": "move",
            "cloud115_interval": 3,
            "cloud115_upload_delay": 0.5,
            "cloud115_clean_empty": True,
            "cloud115_clean_junk": True,
            "cloud115_watch_dirs": "/云下载",
            "cloud115_exclude_dirs": "remux,4k特效remux,纪录片,种子文件",
            "cloud115_cookie": "",
            "javdb_cookie": "",
            "webhook_url": "http://172.17.0.1:18003/update_db/moviepilot",
            "emby_refresh_enabled": True,
            "emby_refresh_delay": 10,
            "manual_rescrape_dir": "",
            "manual_rescrape_number": "",
            "manual_rescrape_forced_tag": "",
            "manual_rescrape_on_exists": "skip",
            "manual_rescrape_in_place": False,
            "manual_rescrape_in_place_mkdir": False,
            "manual_rescrape_fill_missing": False,
            "manual_rescrape_sub_only": False,
            "manual_rescrape_force_redownload_sub": False,
            "manual_retry_pending_uploads": False,
            "manual_rescrape_resume_now": False,
            "manual_rescrape_stop_now": False,
            "dest_on_exists": "skip",
            "dup_move_dir": "",
            "dedup_scan_dir": "",
            "dedup_115_delay": 0.5,
            "dedup_max_dirs": 200,
            "dedup_clean_empty_dirs": True,
            "dedup_dry_run": False,
            "dedup_run_once": False,
            "tg_bot_enabled": False,
            "tg_bot_test_run_once": False,
            "tg_bot_token": "",
            "tg_bot_chat_ids": "",
            "tg_bot_command": "/lx",
            "tg_bot_progress_enabled": True,
            "tg_bot_progress_interval": 30,
            "manual_rescrape_refresh_artwork": True,
            "manual_rescrape_sync_emby": True,
            "manual_rescrape_delay": 0,
            "manual_rescrape_run_once": False,
            "batch_retranslate_since": "2026-12-01 19:30:00",
            "batch_retranslate_rescrape_missing": True,
            "batch_retranslate_upload_115": True,
            "batch_retranslate_sync_emby": True,
            "batch_retranslate_reset_checkpoint": False,
            "batch_retranslate_run_once": False,
            "batch_offline_target_dir": "",
            "batch_offline_suffix": "",
            "batch_offline_keywords": "",
            "batch_offline_links": "",
            "batch_offline_file": "",
            "batch_offline_upload_name": "",
            "batch_offline_upload_b64": "",
            "_bo_upload_tip": "",
            "batch_offline_zip_pwd": "",
            "batch_offline_ed2k_only": True,
            "batch_offline_dedup": True,
            "batch_offline_notify": True,
            "batch_offline_clean_junk": True,
            "batch_offline_download_only": False,
            "batch_offline_batch_size": 85,
            "batch_offline_cooldown": 60,
            "batch_offline_action": "none",
            "mteam_enabled": False,
            "replace_delete_verified": replacement_files.DELETE_VERIFIED_DEFAULT,
            "dest_replace_dirs": (getattr(self, "_config", None) or {}).get("mteam_ltx_dirs", upgrades.DEFAULT),
            "mteam_run_once": False,
            "mteam_keyword": "LTX",
            "mteam_only_free": True,
            "mteam_only_chinese": False,
            "mteam_max_active": 5,
            "mteam_batch_limit": 5,
            "mteam_min_seeders": 2,
            "mteam_max_size_gb": 15,
            "mteam_min_free_gb": 100,
            "mteam_interval": 5,
            "mteam_max_pages": 20,
            "qb_auto_delete_enabled": True,
            "qb_limit_115_upload": False,
            "qb_auto_delete_delay": 5,
        }

    def get_page(self) -> List[dict]:
        rows = self._get_history(limit=30)
        summary = self._get_history_summary()
        bt = dict(getattr(self, "_batch_retranslate_status", {}) or {})
        bt_running = bool(bt.get("running", False))
        bt_text = f"{bt.get('done', 0)}/{bt.get('total', 0)}" if bt_running else "空闲"
        bt_color = "warning" if bt_running else "secondary"

        bo_mgr = getattr(self, "_batch_offline", None)
        if bo_mgr is None and hasattr(self, "_data_dir"):
            bo_mgr = self._build_batch_offline_manager()
        bo = bo_mgr.get_status() if bo_mgr is not None else {}

        def _stat_card(label: str, value: str, icon: str, color: str) -> dict:
            return {
                "component": "VCol",
                "props": {"cols": 6, "md": 3},
                "content": [
                    {
                        "component": "VCard",
                        "props": {"variant": "tonal", "color": color},
                        "content": [
                            {
                                "component": "VCardText",
                                "props": {"class": "d-flex align-center justify-space-between py-3 px-4"},
                                "content": [
                                    {
                                        "component": "div",
                                        "content": [
                                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": label},
                                            {"component": "div", "props": {"class": "text-h6 font-weight-bold"}, "text": value},
                                        ],
                                    },
                                    {"component": "VIcon", "props": {"icon": icon, "size": "large"}},
                                ],
                            }
                        ],
                    }
                ],
            }

        def _chip(text: str, color: str) -> dict:
            return {
                "component": "VChip",
                "props": {"size": "small", "variant": "tonal", "color": color, "class": "me-1"},
                "text": text,
            }

        entry_colors = {"qB整理": "primary", "本地整理": "teal", "115转存": "purple", "手动整理": "info", "手动重刮": "info", "手动补救": "cyan"}
        badge_colors = {"中字": "success", "LTX": "warning", "破解": "orange", "无码": "cyan", "流出": "pink", "4K": "indigo", "8K": "deep-purple"}

        def _split_dir_file(p_str: str) -> Tuple[str, str]:
            s = str(p_str or "").strip()
            if not s or s == "-":
                return "", "-"
            idx = s.rfind("/")
            if idx == -1:
                return "", s
            return s[: idx + 1], s[idx + 1 :]

        def _storage_badge(p_str: str, is_src: bool, etype_val: str) -> str:
            if etype_val == "115转存":
                return "115"
            if etype_val in ("qB整理", "本地整理") and is_src:
                return "本地"
            if not is_src and self._cloud_storage_name() != "local":
                return "115"
            s = str(p_str or "").strip()
            if s.startswith(("/vol", "/mnt", "/pt", "/downloads", "/media", "/data", "/home")):
                return "本地"
            return "115" if self._cloud_storage_name() != "local" else "本地"

        def _path_line_node(p_str: str, label: str, is_target: bool) -> dict:
            parent_d, fname = _split_dir_file(p_str)
            dot_style = (
                "width:8px;height:8px;min-width:8px;border-radius:50%;background:#7c4dff;margin-top:5px;"
                if is_target
                else "width:8px;height:8px;min-width:8px;border-radius:50%;border:2px solid #9e9e9e;margin-top:5px;"
            )
            line_col = [
                {"component": "div", "props": {"style": dot_style}},
            ]
            if not is_target:
                line_col.append(
                    {"component": "div", "props": {"style": "width:1px;flex:1;min-height:14px;background:rgba(158,158,158,0.35);margin-top:2px;margin-bottom:2px;"}}
                )
            text_spans = []
            if parent_d:
                text_spans.append({"component": "span", "props": {"class": "text-medium-emphasis"}, "text": parent_d})
            text_spans.append({"component": "span", "props": {"class": "font-weight-medium"}, "text": fname})
            return {
                "component": "div",
                "props": {"class": "d-flex align-stretch"},
                "content": [
                    {
                        "component": "div",
                        "props": {"class": "d-flex flex-column align-center me-2", "style": "width:10px;"},
                        "content": line_col,
                    },
                    {
                        "component": "div",
                        "props": {"class": "d-flex align-start flex-grow-1" + (" pt-1" if is_target else " pb-1")},
                        "content": [
                            {
                                "component": "span",
                                "props": {
                                    "class": "text-caption text-medium-emphasis px-2 py-0 rounded me-2 text-no-wrap",
                                    "style": "background:rgba(255,255,255,0.08);line-height:20px;font-size:11px;",
                                },
                                "text": label,
                            },
                            {
                                "component": "div",
                                "props": {"class": "text-caption", "style": "word-break:break-all;line-height:20px;"},
                                "content": text_spans,
                            },
                        ],
                    },
                ],
            }

        trs = []
        for r in rows:
            etype = str(r.get("entry_type") or "")
            raw_badges = [b.strip() for b in str(r.get("badges") or "").split(",") if b.strip()]
            badge_nodes = [_chip(b, badge_colors.get(b, "secondary")) for b in raw_badges] or [{"component": "span", "props": {"class": "text-medium-emphasis"}, "text": "-"}]
            st_txt = str(r.get("status") or "")
            st_color = "success" if st_txt == "成功" else ("warning" if st_txt == "跳过" else "error")
            msg_txt = str(r.get("message") or "").strip()
            status_children = [_chip(st_txt or "-", st_color)]
            if st_txt != "成功" and msg_txt:
                short_msg = msg_txt[:60] + ("…" if len(msg_txt) > 60 else "")
                status_children.append(
                    {"component": "div", "props": {"class": "text-caption text-medium-emphasis mt-1"}, "text": short_msg}
                )
            title_txt = str(r.get("title") or "")
            short_title = title_txt[:34] + ("…" if len(title_txt) > 34 else "")
            src_txt = str(r.get("src_path") or "").strip() or "-"
            dest_txt = str(r.get("dest_path") or "").strip() or "-"
            path_children = [
                _path_line_node(src_txt, _storage_badge(src_txt, True, etype), is_target=False),
                _path_line_node(dest_txt, _storage_badge(dest_txt, False, etype), is_target=True),
            ]
            trs.append(
                {
                    "component": "tr",
                    "content": [
                        {"component": "td", "props": {"class": "text-caption text-no-wrap"}, "text": str(r.get("created_at") or "")},
                        {"component": "td", "content": [_chip(etype or "-", entry_colors.get(etype, "secondary"))]},
                        {"component": "td", "props": {"class": "font-weight-bold text-no-wrap"}, "text": str(r.get("number") or "")},
                        {"component": "td", "text": short_title},
                        {"component": "td", "props": {"class": "text-no-wrap"}, "content": badge_nodes},
                        {"component": "td", "props": {"class": "text-caption"}, "text": str(r.get("subtitle_source") or "-")},
                        {"component": "td", "props": {"class": "py-2"}, "content": path_children},
                        {"component": "td", "content": status_children},
                    ],
                }
            )
        if not trs:
            trs.append(
                {
                    "component": "tr",
                    "content": [
                        {
                            "component": "td",
                            "props": {"colspan": 8, "class": "text-center text-medium-emphasis py-6"},
                            "text": "暂无整理记录，等待 qB 下载完成、115 转存或手动工具触发...",
                        }
                    ],
                }
            )

        dp_pg = getattr(self, "_dict_pack", None)
        dp_pg_st = dp_pg.get_status() if dp_pg else {}
        dp_pg_cnt = sum(int(v or 0) for v in (dp_pg_st.get("counts") or {}).values())
        pg_cfg = getattr(self, "_config", None) or {}
        tg_pg_on = bool(getattr(self, "_tg_bot", None) is not None and bool(pg_cfg.get("tg_bot_enabled", False)))
        pending_pg_cnt = len(self._get_pending_115_uploads())
        resume_pg_cnt = len(self._get_manual_resume_info().get("remaining_paths") or [])
        status_chips = [
            _chip(f"版本 v{self.plugin_version}", "primary"),
            _chip(
                f"离线词典: SQLite {float(dp_pg_st.get('db_size_mb') or 0):.2f} MB · {dp_pg_cnt} 条"
                if dp_pg_st.get("ready") and dp_pg_st.get("enabled")
                else ("离线词典: 已开启(待同步)" if dp_pg_st.get("enabled") else "离线词典: 未启用"),
                "success" if dp_pg_st.get("ready") and dp_pg_st.get("enabled") else ("info" if dp_pg_st.get("enabled") else "secondary"),
            ),
            _chip("TG 机器人: 运行中" if tg_pg_on else "TG 机器人: 未启用", "success" if tg_pg_on else "secondary"),
            _chip(f"115 待补传: {pending_pg_cnt} 目录" if pending_pg_cnt > 0 else "115 待补传: 0", "warning" if pending_pg_cnt > 0 else "success"),
        ]
        if resume_pg_cnt > 0:
            status_chips.append(_chip(f"断点续跑队列: {resume_pg_cnt} 部", "info"))

        elements = [
            {
                "component": "VRow",
                "props": {"dense": True, "class": "mb-3"},
                "content": [
                    _stat_card("累计成功整理", str(summary["total_ok"]), "mdi-check-decagram-outline", "primary"),
                    _stat_card("今日整理", str(summary["today_ok"]), "mdi-calendar-today", "success"),
                    _stat_card("手动整理", str(summary["manual_ok"]), "mdi-wrench-outline", "info"),
                    _stat_card("批量 AI 重译", bt_text, "mdi-translate", bt_color),
                ],
            },
            {
                "component": "VRow",
                "props": {"dense": True, "class": "mb-3"},
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {"variant": "outlined"},
                                "content": [
                                    {
                                        "component": "VCardText",
                                        "props": {"class": "py-2 px-4 d-flex align-center justify-space-between flex-wrap ga-2"},
                                        "content": [
                                            {
                                                "component": "div",
                                                "props": {"class": "d-flex align-center flex-wrap ga-2"},
                                                "content": [
                                                    {"component": "VIcon", "props": {"icon": "mdi-heart-pulse", "color": "primary", "size": "small"}},
                                                    {"component": "span", "props": {"class": "text-subtitle-2 font-weight-bold me-1"}, "text": "组件运行状态"},
                                                    *status_chips,
                                                ],
                                            },
                                            {
                                                "component": "span",
                                                "props": {"class": "text-caption text-medium-emphasis"},
                                                "text": f"存储模式: {self._cloud_storage_name() if self._target_storage() != 'local' else 'local'} · 剧照下载: {'开启' if bool(pg_cfg.get('extrafanart_enabled', False)) else '关闭'}",
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        ]

        elements.extend(maintenance.cards(self))
        dismissed = self._load_dismissed_progress()

        bo_total = int(bo.get("total_items") or 0)
        bo_st = str(bo.get("status") or "idle")
        bo_failed = int(bo.get("failed_count") or 0)
        bo_paused = bool(str(bo.get("paused_reason") or "").strip())
        bo_marker = str(bo.get("updated_at") or "") or "__dismissed__"
        bo_active = bo_st in ("running", "paused_reload")
        bo_has_issue = (not bo_active) and (bo_st != "idle") and (bo_failed > 0 or bo_paused or bo_st in ("paused", "ready"))
        show_bo_card = (bo_total > 0) and (bo_active or (bo_has_issue and dismissed.get("batch_offline") != bo_marker))

        if show_bo_card:
            bo_idx = int(bo.get("next_index") or 0)
            bo_pct = round(min(100.0, (bo_idx * 100.0) / max(1, bo_total)), 1)
            bo_chip_map = {
                "running": ("运行中", "primary"),
                "paused": ("已暂停", "warning"),
                "paused_reload": ("重载续跑中", "info"),
                "completed": ("已完成", "success"),
                "ready": ("待启动", "secondary"),
            }
            bo_label, bo_color = bo_chip_map.get(bo_st, (bo_st, "secondary"))
            bo_info = (
                f"已提交 {bo_idx} / {bo_total}（第 {bo.get('batches_done', 0)}/{bo.get('total_batches', 0)} 批 · {bo_pct}%）"
                f"  |  新建 {bo.get('submitted', 0)} · 已存在 {bo.get('already_in_115', 0)} · 失败 {bo_failed}"
                f"  |  库内已有跳过 {bo.get('skipped_owned', 0)}"
                f"  |  监控目录待消化 {bo.get('watch_items_now', 0)}"
            )
            bo_right: List[dict] = [
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": f"更新于 {bo.get('updated_at') or '-'}"},
            ]
            if bo_has_issue:
                bo_right.append(
                    {
                        "component": "VBtn",
                        "props": {"size": "x-small", "variant": "text", "color": "medium-emphasis", "prependIcon": "mdi-close"},
                        "text": "关闭",
                        "events": {"click": {"api": "plugin/JavOrganizer/dismiss_progress", "method": "post", "params": {"target": "batch_offline"}}},
                    }
                )
            bo_body = [
                {
                    "component": "div",
                    "props": {"class": "d-flex align-center justify-space-between mb-2 flex-wrap ga-2"},
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "d-flex align-center ga-2"},
                            "content": [
                                {"component": "VIcon", "props": {"icon": "mdi-cloud-upload-outline", "color": bo_color, "size": "small"}},
                                {"component": "span", "props": {"class": "text-subtitle-2 font-weight-bold"}, "text": "115 批量离线入库进度"},
                                _chip(bo_label, bo_color),
                            ],
                        },
                        {"component": "div", "props": {"class": "d-flex align-center ga-2"}, "content": bo_right},
                    ],
                },
                {
                    "component": "VProgressLinear",
                    "props": {"modelValue": bo_pct, "color": bo_color, "height": 8, "rounded": True, "class": "mb-2"},
                },
                {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": bo_info},
            ]
            if bo.get("paused_reason"):
                bo_body.append(
                    {
                        "component": "VAlert",
                        "props": {"type": "warning", "variant": "tonal", "density": "compact", "class": "mt-2"},
                        "text": f"暂停原因：{bo['paused_reason']}",
                    }
                )
            elements.append(
                {
                    "component": "VRow",
                    "props": {"dense": True, "class": "mb-3"},
                    "content": [
                        {
                            "component": "VCol",
                            "props": {"cols": 12},
                            "content": [
                                {
                                    "component": "VCard",
                                    "props": {"variant": "outlined"},
                                    "content": [{"component": "VCardText", "props": {"class": "py-3 px-4"}, "content": bo_body}],
                                }
                            ],
                        }
                    ],
                }
            )

        mr = self._load_manual_status()
        mr_total = int(mr.get("total") or 0)
        mr_done = int(mr.get("done") or 0)
        mr_failed = int(mr.get("failed") or 0)
        mr_running = bool(mr.get("running"))
        mr_stop_reason = str(mr.get("stop_reason") or "").strip()
        mr_incomplete = (not mr_running) and mr_total > 0 and mr_done < mr_total
        mr_marker = str(mr.get("updated_at") or "") or "__dismissed__"
        mr_has_issue = (not mr_running) and (mr_incomplete or mr_failed > 0 or bool(mr_stop_reason))
        show_mr_card = mr_running or (mr_has_issue and dismissed.get("manual") != mr_marker)

        if show_mr_card:
            mr_pct = round(mr_done * 100 / mr_total, 1) if mr_total > 0 else 0.0
            mr_color = "warning" if mr_running else ("error" if (mr_incomplete or mr_failed > 0) else "success")
            mr_label = "进行中" if mr_running else ("已中断" if mr_incomplete else "部分失败")
            mr_cur = f"  |  当前: {mr.get('current')}" if (mr_running and mr.get("current")) else ""
            mr_info = (
                f"已处理 {mr_done} / {mr_total}（{mr_pct}%）"
                f"  |  成功 {mr.get('ok', 0)} · 跳过 {mr.get('skipped', 0)} · 失败 {mr_failed}"
                f"{mr_cur}"
            )
            mr_right: List[dict] = [
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": f"更新于 {mr.get('updated_at') or '-'}"},
            ]
            if mr_has_issue:
                mr_right.append(
                    {
                        "component": "VBtn",
                        "props": {"size": "x-small", "variant": "text", "color": "medium-emphasis", "prependIcon": "mdi-close"},
                        "text": "关闭",
                        "events": {"click": {"api": "plugin/JavOrganizer/dismiss_progress", "method": "post", "params": {"target": "manual"}}},
                    }
                )
            mr_body = [
                {
                    "component": "div",
                    "props": {"class": "d-flex align-center justify-space-between mb-2 flex-wrap ga-2"},
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "d-flex align-center ga-2"},
                            "content": [
                                {"component": "VIcon", "props": {"icon": "mdi-folder-refresh-outline", "color": mr_color, "size": "small"}},
                                {"component": "span", "props": {"class": "text-subtitle-2 font-weight-bold"}, "text": "手动整理入库进度"},
                                _chip(mr_label, mr_color),
                            ],
                        },
                        {"component": "div", "props": {"class": "d-flex align-center ga-2"}, "content": mr_right},
                    ],
                },
                {
                    "component": "VProgressLinear",
                    "props": {"modelValue": mr_pct, "color": mr_color, "height": 8, "rounded": True, "class": "mb-2"},
                },
                {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": mr_info},
            ]
            if mr_has_issue and mr_stop_reason:
                mr_body.append(
                    {
                        "component": "VAlert",
                        "props": {"type": "warning", "variant": "tonal", "density": "compact", "class": "mt-2"},
                        "text": f"中断原因：{mr_stop_reason}",
                    }
                )
            elements.append(
                {
                    "component": "VRow",
                    "props": {"dense": True, "class": "mb-3"},
                    "content": [
                        {
                            "component": "VCol",
                            "props": {"cols": 12},
                            "content": [
                                {
                                    "component": "VCard",
                                    "props": {"variant": "outlined"},
                                    "content": [{"component": "VCardText", "props": {"class": "py-3 px-4"}, "content": mr_body}],
                                }
                            ],
                        }
                    ],
                }
            )

        elements.append(
            {
                "component": "VRow",
                "content": [
                    {
                        "component": "VCol",
                        "props": {"cols": 12},
                        "content": [
                            {
                                "component": "VCard",
                                "props": {"variant": "outlined"},
                                "content": [
                                    {
                                        "component": "VCardTitle",
                                        "props": {"class": "text-subtitle-1 font-weight-bold d-flex align-center ga-2 py-3 px-4"},
                                        "content": [
                                            {"component": "VIcon", "props": {"icon": "mdi-history", "color": "primary", "size": "small"}},
                                            {"component": "span", "text": "最近整理记录"},
                                        ],
                                    },
                                    {"component": "VDivider"},
                                    {
                                        "component": "VTable",
                                        "props": {"hover": True, "density": "comfortable"},
                                        "content": [
                                            {
                                                "component": "thead",
                                                "content": [
                                                    {
                                                        "component": "tr",
                                                        "content": [
                                                            {"component": "th", "text": "时间"},
                                                            {"component": "th", "text": "入口"},
                                                            {"component": "th", "text": "番号"},
                                                            {"component": "th", "text": "中文标题"},
                                                            {"component": "th", "text": "角标"},
                                                            {"component": "th", "text": "字幕"},
                                                            {"component": "th", "text": "路径（刮削 / 媒体库）"},
                                                            {"component": "th", "text": "状态"},
                                                        ],
                                                    }
                                                ],
                                            },
                                            {"component": "tbody", "content": trs},
                                        ],
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        )
        return elements

    def stop_service(self):
        self._enabled = False
        if getattr(self, "_lookahead", None):
            self._lookahead.reset()
        if getattr(self, "_mp_ahead", None):
            self._mp_ahead.reset()
        tg_bot = getattr(self, "_tg_bot", None)
        if tg_bot is not None:
            try:
                tg_bot.stop()
            except Exception:
                pass
            self._tg_bot = None
        bo_mgr = getattr(self, "_batch_offline", None)
        if bo_mgr is not None:
            try:
                bo_mgr.pause_for_reload()
            except Exception:
                pass
