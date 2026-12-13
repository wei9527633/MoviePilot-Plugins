"""MoviePilot v3 plugin: JavOrganizer (成人电影刮削整理)."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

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

from .artwork import (
    WATERMARK_FONTS,
    WATERMARK_STYLES,
    _resolve_proxy,
    download_image,
    generate_artwork_files,
    list_custom_font_files,
    render_style_preview_bytes,
)
from .batch_offline import BatchOfflineManager
from .cloud115 import (
    Cloud115Watcher,
    SYSTEM_JUNK_DIRS,
    is_cleanable_manual_source_dir,
    is_cleanable_watch_subfolder,
    is_disposable_cloud_entry,
    is_junk_ad_file,
)
from .dict_pack import DEFAULT_DICT_PACK_BASE_URL, TranslationDictPack
from .models import ActorInfo, JavMetadata, ParsedFile, SubtitleResult
from .mteam import MTeamClient, MTeamRateLimitError, MTeamStore, detect_mteam_features, is_torrent_free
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
from .scrapers import ScraperEngine
from .subtitles import SUB_EXTS, SubtitleFinder, probe_video_duration_sec
from .translator import DEFAULT_GEMINI_MODEL, Translator

_RT = getattr(sys, "_javorganizer_runtime_locks", None)
if not isinstance(_RT, dict):
    _RT = {
        "post": threading.Lock(),
        "u115": threading.RLock(),
        "scan_115": threading.Lock(),
        "scan_local": threading.Lock(),
        "ck_alert_ts": 0.0,
    }
    setattr(sys, "_javorganizer_runtime_locks", _RT)
_POST_LOCK = _RT["post"]
_U115_LOCK = _RT["u115"]
_GLOBAL_SCAN_LOCK = _RT["scan_115"]
_GLOBAL_LOCAL_SCAN_LOCK = _RT["scan_local"]
_U115_DIR_CACHE: Tuple[float, List[str]] = (0.0, [])


class JavOrganizer(_PluginBase):
    plugin_name = "JavOrganizer"
    plugin_desc = "qB / 本地目录 / 115 转存全入口自动化（支持本地存储与 115 网盘双目标）：番号识别、多源刮削、Gemini 中文翻译、封面裁切水印、4级字幕同步、特征分流、OneSTRM 与 Emby 联动。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/javorganizer.png"
    plugin_version = "1.3.4"
    plugin_author = "town"
    author_url = "https://github.com/town"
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
        self._scan_lock = _GLOBAL_SCAN_LOCK
        self._local_scan_lock = _GLOBAL_LOCAL_SCAN_LOCK
        self._mteam_lock = threading.Lock()
        self._cleanup_lock = threading.Lock()
        self._rescue_lock = threading.Lock()
        self._rescue_exec_lock = threading.Lock()
        self._stranded_rescue_lock = threading.Lock()
        self._manual_rescrape_lock = threading.Lock()
        self._dict_pack_lock = threading.Lock()
        self._batch_retranslate_lock = threading.Lock()
        self._batch_retranslate_status: Dict[str, Any] = {"running": False}
        self._rescue_inflight: set[str] = set()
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
        default_sources = ["r18dev", "dmm", "javbus", "javdb", "avbase", "mgstage", "jav321", "javmenu", "javgg", "fc2", "madou"]
        sources_raw = cfg.get("sources") or list(default_sources)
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
            provider=str(cfg.get("ai_provider", "gemini") or "gemini"),
            api_key=str(cfg.get("ai_api_key", "") or ""),
            model=str(cfg.get("ai_model", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL),
            base_url=str(cfg.get("ai_base_url", "") or ""),
            proxy=proxy or None,
            use_mp_proxy=use_mp_proxy,
            plot_translate_mode=str(cfg.get("plot_translate_mode", "follow_ai") or "follow_ai"),
            dict_pack=self._dict_pack,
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
        self._batch_offline = self._build_batch_offline_manager()

        if self._enabled:
            logger.info(
                f"JavOrganizer 已启用 | 目标存储={self._target_storage()} | 默认目标目录={self._default_target_root()} | "
                f"AI={self._translator.provider}:{self._translator.model}"
            )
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
                manual_on_exists = str(cfg.get("manual_rescrape_on_exists", "skip") or "skip").strip().lower()
                refresh_art = bool(cfg.get("manual_rescrape_refresh_artwork", True))
                sync_emby = bool(cfg.get("manual_rescrape_sync_emby", True))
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
                        },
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
            bo_file = str(cfg.get("batch_offline_file", "") or "").strip()
            bo_pwd = str(cfg.get("batch_offline_zip_pwd", "") or "")
            bo_ed2k_only = bool(cfg.get("batch_offline_ed2k_only", True))
            bo_dedup = bool(cfg.get("batch_offline_dedup", True))
            bo_notify = bool(cfg.get("batch_offline_notify", True))
            bo_batch_size = max(1, min(100, int(cfg.get("batch_offline_batch_size", 85) or 85)))
            bo_cooldown = max(10, int(cfg.get("batch_offline_cooldown", 60) or 60))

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
                                )
                            if bo_action == "start":
                                self._batch_offline.start(
                                    batch_size=bo_batch_size,
                                    cooldown=bo_cooldown,
                                    notify=bo_notify,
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
                    )

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        return [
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
                "description": "读取 u115 指定路径下的子目录",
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
        if bool(self._config.get("cloud115_enabled", True)):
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
        if bool(self._config.get("mteam_enabled", False)):
            mt_mins = max(1, int(self._config.get("mteam_interval", 5) or 5))
            services.append(
                {
                    "id": "JavOrganizerMTeamBatch",
                    "name": "馒头 LTX 滚动批量下载",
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
        if not bool(self._config.get("local_watch_enabled", False)) and self._watch_local_dirs():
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
        return services

    # ------------------------------------------------------------------
    # History SQLite
    # ------------------------------------------------------------------
    def _init_history_db(self) -> None:
        with sqlite3.connect(self._history_db) as conn:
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
    ) -> None:
        try:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with sqlite3.connect(self._history_db) as conn:
                conn.execute(
                    """
                    INSERT INTO organize_history
                    (entry_type, number, title, src_path, dest_path, badges, subtitle_source, status, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    ),
                )
                conn.commit()
        except Exception as e:
            logger.debug(f"写入 JavOrganizer 历史失败: {e}")

    def _get_history(self, limit: int = 30) -> List[Dict[str, Any]]:
        try:
            with sqlite3.connect(self._history_db) as conn:
                conn.row_factory = sqlite3.Row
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
            with sqlite3.connect(db_path) as conn:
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
        raw = str((getattr(self, "_config", None) or {}).get("target_storage", "u115") or "u115").strip().lower()
        return "local" if raw == "local" else "u115"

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
            except OSError as exc:
                logger.warn(f"[JavOrganizer] 硬链接失败（可能跨磁盘），自动降级为复制: {src} -> {dst} ({exc})")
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

    def _cloud115_exclude_dirs(self) -> List[str]:
        raw = str(
            self._config.get("cloud115_exclude_dirs", "remux,4k特效remux,纪录片,种子文件")
            or "remux,4k特效remux,纪录片,种子文件"
        )
        return [x.strip() for x in raw.replace("\n", ",").split(",") if x.strip()]

    def _is_in_local_watch(self, path_str: str) -> bool:
        if not path_str:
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

        dp = getattr(self, "_dict_pack", None)
        dict_changed = bool(dp and dp.enabled and dp.apply_to_metadata(meta))

        import re as _re
        has_kana = bool(_re.search(r"[\u3040-\u30ff]", meta.title_zh or ""))
        plot_mode = getattr(self._translator, "plot_translate_mode", "follow_ai")
        need_plot_zh = bool(meta.plot and not meta.plot_zh and plot_mode != "off")
        if plot_mode == "off" and meta.plot_zh:
            meta.plot_zh = ""
        if not meta.title_zh or has_kana or need_plot_zh or force_refresh:
            if force_refresh:
                src_title = meta.original_title or meta.title
                if src_title:
                    meta.title_zh = self._translator.translate_text(src_title, kind="title") or meta.title_zh
                if plot_mode == "off":
                    meta.plot_zh = ""
                elif meta.plot:
                    meta.plot_zh = self._translator.translate_plot(meta.plot) or meta.plot_zh
            else:
                translated = self._translator.translate_metadata(meta)
                if isinstance(translated, JavMetadata):
                    meta = translated
                else:
                    src_title = meta.original_title or meta.title
                    if src_title and (not meta.title_zh or has_kana):
                        meta.title_zh = self._translator.translate_text(src_title, kind="title") or meta.title_zh
                    if need_plot_zh:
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
        if target_item.storage not in ("u115", "local"):
            return

        src_path = fileitem.path if fileitem else ""
        media_source = getattr(mediainfo, "media_source", None) if mediainfo else None
        parsed = parse_file(target_item.path, extra_context=Path(src_path).name if src_path else "")
        if not parsed:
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
        if parsed.number.upper() in self._done_numbers_from_history():
            return
        with self._rescue_lock:
            if src_path in self._rescue_inflight:
                return
            self._rescue_inflight.add(src_path)
        logger.info(f"[JavOrganizer] 捕获到 MP 原生整理失败（疑被 TMDB 误判），启动插件自动接管: {parsed.number} ({src_path})")
        threading.Thread(target=self._direct_transfer_local_file, args=(local_file,), daemon=True).start()

    def _direct_transfer_local_file(self, local_file: Path) -> Dict[str, Any]:
        src_path = str(local_file)
        res_out: Dict[str, Any] = {"success": False, "reason": "unknown"}
        try:
            with self._rescue_exec_lock:
                if not local_file.is_file() or not self._is_in_local_watch(src_path):
                    res_out = {"success": False, "reason": "invalid_local_file"}
                    return res_out
                parsed = parse_file(local_file)
                if not parsed:
                    res_out = {"success": False, "reason": "not_jav"}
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
                    actual_mode = self._transfer_local_file(
                        local_file, dest_path_obj, mode=self._local_transfer_mode()
                    )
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
                    self._safe_post_process("本地整理", parsed, local_file, target_item, dest_dir)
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
                    dest_dir = Cloud115Watcher.ensure_u115_folder(sc, folder_abs)
                    if not dest_dir:
                        logger.warning(f"[JavOrganizer] 自动接管失败 ({parsed.number}): 无法创建 115 目录 {folder_abs}")
                        res_out = {"success": False, "reason": "cannot_create_115_dir", "folder": folder_abs}
                        return res_out

                    dest_name = PurePosixPath(file_abs).name
                    existing = sc.get_item(FileItem(storage="u115", path=file_abs))
                    if existing:
                        target_item = existing
                    else:
                        logger.info(f"[JavOrganizer] 接管上传本地影片到 115: {local_file.name} -> {file_abs}")
                        uploaded = sc.upload_file(dest_dir, local_file, dest_name)
                        target_item = uploaded or sc.get_item(FileItem(storage="u115", path=file_abs))
                    if not target_item:
                        logger.warning(f"[JavOrganizer] 自动接管失败 ({parsed.number}): 115 上传未返回目标文件 ({file_abs})")
                        res_out = {"success": False, "reason": "upload_failed", "dest": file_abs}
                        return res_out

                self._safe_post_process("qB整理", parsed, local_file, target_item, dest_dir)
                self._reconcile_mp_transfer_history(local_file, parsed, meta, target_item, dest_dir)
                res_out = {"success": True, "number": parsed.number, "dest": file_abs, "storage": "u115"}
                return res_out
        except Exception as e:
            logger.error(f"[JavOrganizer] 自动接管整理异常 ({src_path}): {e}", exc_info=True)
            res_out = {"success": False, "error": str(e)}
            return res_out
        finally:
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
    ) -> None:
        with _POST_LOCK:
            try:
                self._post_process_item(
                    entry_type=entry_type,
                    parsed=parsed,
                    source_video=source_video,
                    target_item=target_item,
                    target_diritem=target_diritem,
                    raw_event_data=raw_event_data,
                )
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
                )

    def _apply_sibling_sub_badge(self, parsed: ParsedFile, sibling_subs: Optional[List[Any]]) -> None:
        """Apply Chinese subtitle flag and normalize suffix tokens when sibling subtitle files exist."""
        if sibling_subs and bool(self._config.get("sub_auto_badge", True)) and not parsed.has_chinese_sub:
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
    ) -> str:
        is_local = target_item.storage == "local"
        storagechain = None if is_local else StorageChain()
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
            if pre_sub_res and pre_sub_res.local_path and Path(pre_sub_res.local_path).exists():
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
                if sub_res.language == "chs" and bool(self._config.get("sub_auto_badge", True)):
                    parsed.has_chinese_sub = True
            elif bool(self._config.get("sub_enabled", True)) and sub_finder and not cloud_sibling_subs:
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
                        expected_duration_sec=expected_duration_sec,
                    )
                if sub_res and sub_res.language == "chs" and bool(self._config.get("sub_auto_badge", True)):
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
                        if not new_local_file.exists() and not new_local_file.is_symlink():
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
                        logger.warn(f"[JavOrganizer] 本地跨目录分流失败 ({parsed.number}): {le}")
                elif storagechain is not None:
                    with _U115_LOCK:
                        u115_oper = Cloud115Watcher.get_u115_oper(storagechain)
                        old_dir_item = target_diritem
                        new_dir_item = Cloud115Watcher.ensure_u115_folder(storagechain, desired_folder)
                        if u115_oper and new_dir_item:
                            if u115_oper.move(target_item, Path(desired_folder), target_path.name):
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
                                target_item = storagechain.get_item(FileItem(storage="u115", path=f"{desired_folder}/{target_path.name}")) or FileItem(
                                    storage="u115",
                                    path=f"{desired_folder}/{target_path.name}",
                                    name=target_path.name,
                                    type="file",
                                    fileid=getattr(target_item, "fileid", None),
                                    pickcode=getattr(target_item, "pickcode", None),
                                    size=getattr(target_item, "size", None),
                                )
                                target_diritem = new_dir_item
                                logger.info(f"[JavOrganizer] 已跨目录分流到 115: {desired_folder}/{target_path.name}")
                                if old_dir_item:
                                    try:
                                        if not (storagechain.list_files(old_dir_item, recursion=False) or []):
                                            u115_oper.delete(old_dir_item)
                                    except Exception:
                                        pass

            if not target_diritem and not is_local and storagechain is not None:
                with _U115_LOCK:
                    target_diritem = Cloud115Watcher.ensure_u115_folder(storagechain, target_folder)

            # 3. Artwork + Watermark
            use_crack_model = bool(self._config.get("watermark_crack_model", True))
            badges = self._filter_enabled_badges(parsed.get_watermark_badges(use_crack_model_badge=use_crack_model))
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
                )
                if refresh_artwork
                else {}
            )

            # 4. NFO
            nfo_path = write_nfo(tmp, stem=stem, meta=meta, parsed=parsed)

            # Collect all files to upload or copy locally
            generated_files: List[Path] = [nfo_path]
            generated_files.extend(art_files.values())
            if sub_res and Path(sub_res.local_path).exists():
                generated_files.append(Path(sub_res.local_path))

            if is_local:
                local_target_dir = Path(target_folder)
                local_target_dir.mkdir(parents=True, exist_ok=True)
                for gf in generated_files:
                    try:
                        shutil.copy2(gf, local_target_dir / gf.name)
                    except Exception as le:
                        logger.warn(f"[JavOrganizer] 写入本地文件 {gf.name} 失败: {le}")
                logger.info(f"[JavOrganizer] 已写入本地元数据/封面/字幕: {local_target_dir}")
            else:
                # 5. Upload to 115 target folder
                if target_diritem and storagechain is not None:
                    with _U115_LOCK:
                        u115_oper = Cloud115Watcher.get_u115_oper(storagechain) if replace_existing_115_meta else None
                        existing_115 = (
                            {it.name: it for it in (storagechain.list_files(target_diritem, recursion=False) or [])}
                            if replace_existing_115_meta
                            else {}
                        )
                        for idx, gf in enumerate(generated_files):
                            if idx > 0:
                                time.sleep(0.3)
                            try:
                                if (
                                    replace_existing_115_meta
                                    and gf.name in existing_115
                                    and existing_115[gf.name].type == "file"
                                    and not is_video_file(gf.name)
                                    and u115_oper
                                ):
                                    try:
                                        if u115_oper.delete(existing_115[gf.name]):
                                            time.sleep(1.5)
                                    except Exception:
                                        pass
                                storagechain.upload_file(target_diritem, gf, gf.name)
                            except Exception as ue:
                                logger.warn(f"[JavOrganizer] 上传 {gf.name} 到 115 失败: {ue}")

                # 6. Local /媒体库 mirror write (for OneSTRM where download_other_files=no)
                if bool(self._config.get("mirror_local_media", True)) and target_folder.startswith("/媒体库"):
                    local_mirror_dir = Path(target_folder)
                    try:
                        local_mirror_dir.mkdir(parents=True, exist_ok=True)
                        for gf in generated_files:
                            shutil.copy2(gf, local_mirror_dir / gf.name)
                        logger.info(f"[JavOrganizer] 已镜像写入本地元数据/字幕: {local_mirror_dir}")
                    except Exception as me:
                        logger.warn(f"[JavOrganizer] 本地镜像写入失败: {me}")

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
        do_emby = bool(self._config.get("emby_refresh_enabled", True)) if sync_emby is None else bool(sync_emby)
        if do_emby:
            delay_sec = max(0, int(self._config.get("emby_refresh_delay", 10) or 10))
            threading.Timer(delay_sec, self._refresh_emby, args=(target_item, meta.actors, meta)).start()

        sub_src = sub_res.source if sub_res else ("cloud_sibling" if cloud_sibling_subs else "")
        self._add_history(
            entry_type=entry_type,
            number=parsed.number,
            title=meta.display_title,
            src_path=src_path_override or str(source_video or ""),
            dest_path=f"{target_folder}/{stem}{parsed.ext}",
            badges=badges,
            subtitle_source=sub_src,
            status="成功",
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
                    mteam_store.enqueue_cleanup(
                        number=parsed.number,
                        source_path=str(source_video),
                        delay_minutes=delay_mins,
                    )
                    threading.Timer(delay_mins * 60 + 5, self.run_qb_cleanup).start()
                    logger.info(f"[JavOrganizer] 已加入 qB 延迟删种队列 ({delay_mins} 分钟后清理): {source_video}")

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
            logger.warn(f"[JavOrganizer] 补发 Webhook 失败: {e}")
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
            logger.warn(f"[JavOrganizer] 刷新 Emby 失败: {e}")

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
    def _prepare_cloud115_candidate(
        self,
        video_item: FileItem,
        sibling_subs: List[FileItem],
        parent_dir_item: Optional[FileItem],
    ) -> Tuple[Optional[ParsedFile], Optional[JavMetadata], Optional[Path], Optional[SubtitleResult]]:
        """Read-only per-item prep (parse, scrape/translate, pre-fetch subtitle) safe for worker threads."""
        parsed = parse_file(video_item.path, extra_context=parent_dir_item.name if parent_dir_item else "")
        if not parsed:
            return None, None, None, None
        parsed = self._enrich_parsed_from_mteam(parsed)
        self._apply_sibling_sub_badge(parsed, sibling_subs)

        meta = self._scrape_and_translate(parsed)
        if not meta or meta.source == "local":
            return parsed, meta, None, None

        pre_tmp: Optional[Path] = None
        pre_sub_res: Optional[SubtitleResult] = None
        sub_finder = getattr(self, "_sub_finder", None)
        if (
            bool(self._config.get("sub_enabled", True))
            and sub_finder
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
                    expected_duration_sec=expected_dur,
                )
                if pre_sub_res and pre_sub_res.language == "chs" and bool(self._config.get("sub_auto_badge", True)):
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
            cookie = str(self._config.get("cloud115_cookie", "") or "").strip()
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
                u115_oper = Cloud115Watcher.get_u115_oper(storagechain)
                if not u115_oper:
                    return {**summary, "skipped": True, "reason": "u115_not_configured"}

                min_mb = max(0, int(self._config.get("cloud115_min_size_mb", 50) or 50))
                candidates = self._watcher.scan_watch_dirs(
                    storagechain=storagechain,
                    watch_dirs=self._cloud115_watch_dirs(),
                    exclude_dirs=self._cloud115_exclude_dirs(),
                    min_video_size_mb=min_mb,
                )
                cleanable_dirs = list(getattr(self._watcher, "last_cleanable_dirs", []) or [])
                self._last_115_full_scan = time.time()
            finally:
                _U115_LOCK.release()
            summary["scanned"] = len(candidates)
            mode = str(self._config.get("cloud115_mode", "move") or "move").lower()
            preserve_suffix = bool(self._config.get("preserve_suffix", True))
            clean_empty = bool(self._config.get("cloud115_clean_empty", True))
            clean_junk = bool(self._config.get("cloud115_clean_junk", True))
            deleted_parent_ids: set[str] = set()

            def _iter_prepared_candidates():
                if len(candidates) <= 1:
                    for c in candidates:
                        yield c, self._prepare_cloud115_candidate(*c)
                    return
                with ThreadPoolExecutor(max_workers=3, thread_name_prefix="javorg_pre") as pool:
                    pending = deque()
                    it = iter(candidates)
                    while len(pending) < 4:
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
                    fkey = f"u115:{video_item.fileid or video_item.path}"
                    if not parsed:
                        continue
                    if not meta or meta.source == "local":
                        logger.info(f"[JavOrganizer] 115 监控跳过未命中在线源的文件: {video_item.path}")
                        self._watcher.mark_processed(fkey, video_item.path, "", "skipped_no_meta")
                        continue
                    if self._watcher.is_processed(fkey):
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
                        dest_dir_item = Cloud115Watcher.ensure_u115_folder(storagechain, folder_abs)
                        if not dest_dir_item:
                            summary["errors"] += 1
                            continue

                        ok = (
                            u115_oper.copy(video_item, Path(folder_abs), dest_name)
                            if mode == "copy"
                            else u115_oper.move(video_item, Path(folder_abs), dest_name)
                        )
                        if not ok and mode != "copy":
                            if storagechain.get_item(FileItem(storage="u115", path=video_item.path)) is None:
                                moved_fallback = f"{folder_abs}/{video_item.name}"
                                if storagechain.get_item(FileItem(storage="u115", path=moved_fallback)):
                                    moved_file_abs = moved_fallback
                                ok = True
                        if not ok:
                            summary["errors"] += 1
                            continue

                        # Also move/copy sibling subtitles in 115 folder
                        moved_subs: List[FileItem] = []
                        for sub_item in sibling_subs:
                            sub_ext = Path(sub_item.name).suffix.lower()
                            sub_new_name = f"{dest_stem}.chs{sub_ext}"
                            sub_ok = (
                                u115_oper.copy(sub_item, Path(folder_abs), sub_new_name)
                                if mode == "copy"
                                else u115_oper.move(sub_item, Path(folder_abs), sub_new_name)
                            )
                            if not sub_ok and mode != "copy":
                                if storagechain.get_item(FileItem(storage="u115", path=f"{folder_abs}/{sub_new_name}")):
                                    try:
                                        u115_oper.delete(sub_item)
                                        sub_ok = True
                                    except Exception:
                                        pass
                            if sub_ok:
                                moved_subs.append(sub_item)

                        moved_name = PurePosixPath(moved_file_abs).name
                        new_video_item = storagechain.get_item(FileItem(storage="u115", path=moved_file_abs)) or FileItem(
                            storage="u115", path=moved_file_abs, name=moved_name, type="file"
                        )

                    final_file_abs = self._post_process_item(
                        entry_type="115转存",
                        parsed=parsed,
                        source_video=None,
                        target_item=new_video_item,
                        target_diritem=dest_dir_item,
                        cloud_sibling_subs=moved_subs,
                        pre_scraped_meta=meta,
                        pre_sub_res=pre_sub_res,
                    ) or moved_file_abs
                    self._watcher.mark_processed(fkey, video_item.path, final_file_abs, "done")

                    # Clean leftover subtitles, system/ad junk, & empty source subfolder after move
                    if mode == "move" and parent_dir_item and (clean_junk or clean_empty):
                        with _U115_LOCK:
                            try:
                                rem = storagechain.list_files(parent_dir_item, recursion=False) or []
                                if clean_empty and is_cleanable_watch_subfolder(
                                    parent_dir_item.name, rem, clean_junk=clean_junk
                                ):
                                    if u115_oper.delete(parent_dir_item):
                                        deleted_parent_ids.add(str(getattr(parent_dir_item, "fileid", "") or parent_dir_item.path))
                                        summary["cleaned_dirs"].append(parent_dir_item.path)
                                        logger.info(
                                            f"[JavOrganizer] 已清理 115 来源目录（空/系统元数据/广告与残留字幕）: {parent_dir_item.path}"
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
                finally:
                    if pre_tmp and pre_tmp.exists():
                        shutil.rmtree(pre_tmp, ignore_errors=True)

            # Sweep historical empty / @eaDir-only / leftover-sub-only JAV folders left in 115 watch dirs
            if mode == "move" and clean_empty and cleanable_dirs:
                for dir_item, _ in cleanable_dirs:
                    dkey = str(getattr(dir_item, "fileid", "") or dir_item.path)
                    if dkey in deleted_parent_ids:
                        continue
                    with _U115_LOCK:
                        try:
                            rem = storagechain.list_files(dir_item, recursion=False) or []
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
            logger.warn(f"[JavOrganizer] 读取站点配置失败: {e}")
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
                    logger.warn(f"[JavOrganizer] 已配置的 qBittorrent 下载器均不可用或未启用: {selected}")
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
            logger.warn(f"[JavOrganizer] 获取 qBittorrent 实例失败: {e}")
            return []

    def _get_qb_instance(self):
        svcs = self._get_qb_services()
        return svcs[0][1] if svcs else None

    def _done_numbers_from_history(self) -> set[str]:
        try:
            with sqlite3.connect(self._history_db) as conn:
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
                self._mteam_store = MTeamStore(self._data_dir / "mteam.db")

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

            disk_path = watch_dirs[0] if watch_dirs and Path(watch_dirs[0]).exists() else "/pt"
            du = shutil.disk_usage(disk_path)
            free_gb = round(du.free / (1024 ** 3), 1)

            if not dry_run and min_free_gb > 0 and free_gb < min_free_gb:
                return {
                    "success": True,
                    "skipped": True,
                    "reason": f"磁盘剩余空间 {free_gb}GB 低于保护阈值 {min_free_gb}GB，暂停推种",
                    "disk_free_gb": free_gb,
                }

            active_qb = 0
            qb_numbers: set[str] = set()
            active_per_qb: Dict[str, int] = {name: 0 for name, _ in qb_services}
            total_per_qb: Dict[str, int] = {name: 0 for name, _ in qb_services}
            for qb_name, qb_inst in qb_services:
                try:
                    all_torrents, _ = qb_inst.get_torrents()
                    torrents_list = list(all_torrents or [])
                    total_per_qb[qb_name] = len(torrents_list)
                    for t in torrents_list:
                        t_name = str(getattr(t, "name", "") or "")
                        p_t = parse_file(t_name + ".mp4")
                        if p_t:
                            qb_numbers.add(p_t.number.upper())
                        t_tags = str(getattr(t, "tags", "") or "")
                        if "JavOrganizer" in t_tags:
                            active_qb += 1
                            active_per_qb[qb_name] = active_per_qb.get(qb_name, 0) + 1
                except Exception as qe:
                    logger.warn(f"[JavOrganizer] 读取 qB [{qb_name}] 队列失败: {qe}")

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

            done_numbers = self._done_numbers_from_history()
            seen_batch: set[str] = set()
            items_out: List[Dict[str, Any]] = []
            skipped = {"not_free": 0, "no_number": 0, "seeders": 0, "size": 0, "no_sub": 0, "dup": 0}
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
                    logger.warning(
                        f"[JavOrganizer] 馒头搜索触发限流 (第 {page} 页): {rle}，保留页码断点 ({page if page > 1 else saved_page}) 待下轮继续"
                    )
                    if not dry_run and page > 1:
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

                    if (
                        num in seen_batch
                        or num in done_numbers
                        or num in qb_numbers
                        or self._mteam_store.is_already_pushed(tid, num)
                    ):
                        skipped["dup"] += 1
                        continue
                    seen_batch.add(num)

                    entry = {
                        "id": tid,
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
                        logger.warn(f"[JavOrganizer] 获取馒头种子文件失败: {num} (id={tid})")
                        continue

                    target_name, target_qb = min(
                        qb_services,
                        key=lambda pair: (active_per_qb.get(pair[0], 0), total_per_qb.get(pair[0], 0)),
                    )
                    mp_tag = str(getattr(settings, "TORRENT_TAG", "") or "MOVIEPILOT").strip()
                    tags = list(dict.fromkeys([t for t in (mp_tag, "JavOrganizer", "LTX" if feat["is_ltx"] else "") if t]))
                    ok, _ = target_qb.add_torrent(
                        content=torrent_bytes,
                        is_paused=False,
                        download_dir=download_dir,
                        tag=tags,
                    )
                    if ok:
                        active_per_qb[target_name] = active_per_qb.get(target_name, 0) + 1
                        total_per_qb[target_name] = total_per_qb.get(target_name, 0) + 1
                        entry["downloader"] = target_name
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
                "active_qb": active_qb,
                "allowed_slots": allowed_slots,
                "scanned_pages": scanned_pages,
                "next_page": next_page,
                "rate_limited": rate_limited,
                "pushed": len(items_out) if not dry_run else 0,
                "candidates": len(items_out),
                "skipped": skipped,
                "items": items_out,
            }
            if rate_limit_msg:
                out_res["rate_limit_message"] = rate_limit_msg
            return out_res
        finally:
            self._mteam_lock.release()

    def run_qb_cleanup(self) -> Dict[str, Any]:
        if not self._enabled or not self._mteam_store:
            return {"skipped": True, "reason": "disabled"}
        if not self._cleanup_lock.acquire(blocking=False):
            return {"skipped": True, "reason": "already_running"}

        deleted = 0
        checked = 0
        try:
            due_rows = self._mteam_store.list_due_cleanups()
            if not due_rows:
                return {"success": True, "checked": 0, "deleted": 0}

            qb_services = self._get_qb_services(allow_fallback_all=not bool(self._selected_qb_names()))
            if not qb_services:
                return {"success": False, "error": "qBittorrent 不可用", "checked": len(due_rows)}

            qb_torrents: List[Tuple[str, Any, List[Any]]] = []
            for qb_name, qb_inst in qb_services:
                try:
                    torrents, _ = qb_inst.get_torrents()
                    qb_torrents.append((qb_name, qb_inst, list(torrents or [])))
                except Exception as qe:
                    logger.warn(f"[JavOrganizer] 读取 qB [{qb_name}] 待清理种子失败: {qe}")
            if not qb_torrents:
                return {"success": False, "error": "qBittorrent 队列读取失败", "checked": len(due_rows)}

            watch_roots = {w.rstrip("/") for w in self._watch_local_dirs()}

            for row in due_rows:
                checked += 1
                src_path = str(row["source_path"] or "")
                if not self._is_in_local_watch(src_path):
                    self._mteam_store.mark_cleanup(row["id"], "blocked_outside_watch")
                    continue

                matched_qb_name: Optional[str] = None
                matched_qb_inst: Any = None
                matched_hash: Optional[str] = None
                for qb_name, qb_inst, torrents in qb_torrents:
                    for t in torrents:
                        prog = float(getattr(t, "progress", 0) or 0)
                        if prog < 0.999:
                            continue
                        save_path = str(getattr(t, "save_path", "") or "").rstrip("/")
                        content_path = str(getattr(t, "content_path", "") or "").rstrip("/")
                        t_name = str(getattr(t, "name", "") or "")
                        if not self._is_in_local_watch(save_path or content_path):
                            continue
                        if content_path and (
                            src_path == content_path
                            or src_path.startswith(content_path + "/")
                        ):
                            matched_hash = getattr(t, "hash", None)
                            matched_qb_name = qb_name
                            matched_qb_inst = qb_inst
                            break
                        if save_path and t_name:
                            joined = f"{save_path}/{t_name}"
                            if src_path == joined or src_path.startswith(joined + "/"):
                                matched_hash = getattr(t, "hash", None)
                                matched_qb_name = qb_name
                                matched_qb_inst = qb_inst
                                break
                    if matched_hash:
                        break

                if matched_hash and matched_qb_inst:
                    if matched_qb_inst.delete_torrents(delete_file=True, ids=[matched_hash]):
                        self._mteam_store.mark_cleanup(row["id"], "deleted")
                        deleted += 1
                        logger.info(f"[JavOrganizer] 已自动删除 qB [{matched_qb_name}] 种子及本地文件: {row['number']} ({src_path})")
                        # Clean empty parent subfolder under watch root
                        parent = Path(src_path).parent
                        if str(parent).rstrip("/") not in watch_roots and parent.exists():
                            try:
                                if not any(parent.iterdir()):
                                    parent.rmdir()
                            except Exception:
                                pass
                else:
                    if not Path(src_path).exists():
                        self._mteam_store.mark_cleanup(row["id"], "gone")
                    elif time.time() - float(row["delete_after"]) > 3600:
                        self._mteam_store.mark_cleanup(row["id"], "unmatched")

            return {"success": True, "checked": checked, "deleted": deleted}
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
            done_nums = self._done_numbers_from_history()
            candidates: List[Path] = []
            for wdir in self._watch_local_dirs():
                root = Path(wdir)
                if not root.exists():
                    continue
                for f in sorted(root.rglob("*")):
                    if not f.is_file() or not is_video_file(f) or not self._is_file_settled(f):
                        continue
                    parsed = parse_file(f)
                    if not parsed or parsed.number.upper() in done_nums:
                        continue
                    candidates.append(f)

            summary["scanned"] = len(candidates)
            for fp in candidates:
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
            done_nums = self._done_numbers_from_history()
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
                    if not f.is_file() or not is_video_file(f) or not self._is_file_settled(f, min_age_sec=min_age_sec):
                        continue
                    parsed = parse_file(f)
                    if not parsed or parsed.number.upper() in done_nums:
                        continue
                    sp = str(f)
                    if now - float(fail_ts.get(sp, 0.0)) < retry_cooldown_sec:
                        continue
                    candidates.append(f)

            summary["scanned"] = len(candidates)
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
        item = FileItem(storage="u115", path=clean if clean == "/" else clean + "/", type="dir")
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
                u115_oper = Cloud115Watcher.get_u115_oper(sc)
                root_item = sc.get_item(FileItem(storage="u115", path=clean_path + "/")) or sc.get_item(
                    FileItem(storage="u115", path=clean_path)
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
                                    rec = {"path": it.path, "name": it.name, "size": sz, "storage": "u115"}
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
            "storage": "local" if use_local else "u115",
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
        u115_oper = Cloud115Watcher.get_u115_oper(sc)
        if not u115_oper:
            return {"success": False, "message": "u115 未初始化"}
        src_clean = "/" + src_folder.strip().strip("/")
        dest_clean = "/" + dest_folder.strip().strip("/")
        src_dir = sc.get_item(FileItem(storage="u115", path=src_clean + "/")) or sc.get_item(FileItem(storage="u115", path=src_clean))
        if not src_dir:
            return {"success": False, "message": f"源目录不存在: {src_clean}"}
        dest_dir = Cloud115Watcher.ensure_u115_folder(sc, dest_clean)
        if not dest_dir:
            return {"success": False, "message": f"无法创建目标目录: {dest_clean}"}
        items = sc.list_files(src_dir, recursion=False) or []
        moved = []
        for it in items:
            if only_ext and not it.name.lower().endswith(only_ext.lower()):
                continue
            if u115_oper.move(it, Path(dest_clean), it.name):
                moved.append(it.name)
        rem = sc.list_files(src_dir, recursion=False) or []
        if not rem:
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
            dir_item = sc.get_item(FileItem(storage="u115", path=folder_115 + "/")) or sc.get_item(
                FileItem(storage="u115", path=folder_115)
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
            item = sc.get_item(FileItem(storage="u115", path=clean))
            if not item:
                item = sc.get_item(FileItem(storage="u115", path=clean + "/"))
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
                    sc.get_item(FileItem(storage="u115", path=target_folder.rstrip("/") + "/"))
                    or sc.get_item(FileItem(storage="u115", path=target_folder))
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

    def api_rescue_local(self, number: str = ""):
        done = self._done_numbers_from_history()
        target_num = number.strip().upper()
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
                if target_num and p.number.upper() != target_num:
                    continue
                if p.number.upper() in done:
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
            for fp in files:
                self._direct_transfer_local_file(fp)

        if to_run:
            threading.Thread(target=_worker, args=(to_run,), daemon=True).start()
        return {"success": True, "count": len(launched), "items": launched}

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
            dp = getattr(self, "_dict_pack", None)
            if dp and dp.enabled:
                dp.apply_to_metadata(meta)
            if src_title:
                meta.title_zh = self._translator.translate_text(src_title, kind="title") or meta.title_zh
            if getattr(self._translator, "plot_translate_mode", "follow_ai") == "off":
                meta.plot_zh = ""
            elif meta.plot:
                meta.plot_zh = self._translator.translate_plot(meta.plot) or meta.plot_zh
        self._scraper.save_cache(meta)

        use_stem = stem or parsed.output_stem
        folder_clean = "/" + folder_115.strip().strip("/")
        sc = StorageChain()
        u115_oper = Cloud115Watcher.get_u115_oper(sc)
        dir_item = Cloud115Watcher.ensure_u115_folder(sc, folder_clean)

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
                )
                files_to_upload.extend(art_files.values())

            with _U115_LOCK:
                if dir_item:
                    existing = {it.name: it for it in (sc.list_files(dir_item, recursion=False) or [])}
                    for gf in files_to_upload:
                        if gf.name in existing and u115_oper:
                            try:
                                u115_oper.delete(existing[gf.name])
                            except Exception:
                                pass
                        sc.upload_file(dir_item, gf, gf.name)

            if bool(self._config.get("mirror_local_media", True)) and folder_clean.startswith("/媒体库"):
                local_dir = Path(folder_clean)
                local_dir.mkdir(parents=True, exist_ok=True)
                for gf in files_to_upload:
                    shutil.copy2(gf, local_dir / gf.name)

        # Update latest history row title
        try:
            with sqlite3.connect(self._history_db) as conn:
                conn.execute(
                    "UPDATE organize_history SET title = ? WHERE id = (SELECT id FROM organize_history WHERE number = ? ORDER BY id DESC LIMIT 1)",
                    (meta.display_title, parsed.number),
                )
                conn.commit()
        except Exception:
            pass

        # Refresh Emby & sync actress portraits
        actors_sync: Dict[str, Any] = {}
        if bool(self._config.get("emby_refresh_enabled", True)):
            self._refresh_emby(
                FileItem(storage="u115", path=f"{folder_clean}/{use_stem}.mp4", name=f"{use_stem}.mp4", type="file"),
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
        if is_single_video_dir:
            return valid
        vstem = PurePosixPath(video_name).stem.lower()
        num_low = number.lower()
        return [
            s for s in valid
            if getattr(s, "name", "").lower().startswith(vstem) or num_low in getattr(s, "name", "").lower()
        ]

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
                results.append((pdir, dir_fi, vid_fi, subs, True))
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
                for v in videos:
                    results.append(
                        (
                            cpath,
                            cdir_fi,
                            FileItem(storage="local", type="file", path=str(v), name=v.name, size=v.stat().st_size),
                            subs,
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
                parent_item = sc.get_item(FileItem(storage="u115", path=parent_path.rstrip("/") + "/")) or sc.get_item(
                    FileItem(storage="u115", path=parent_path)
                )
                if parent_item:
                    entries = sc.list_files(parent_item, recursion=False) or []
                    subs = [
                        f for f in entries
                        if f.type == "file" and Path(f.name).suffix.lower() in SUB_EXTS and not is_junk_ad_file(f.name, getattr(f, "size", None))
                    ]
                    results.append((parent_path, parent_item, item, subs, True))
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
            for v in videos:
                results.append((cur_path, cur_item, v, subs, is_single))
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
                    if is_video_file(entry) and not is_junk_ad_file(entry.name, entry.stat().st_size):
                        return False
                    if entry.suffix.lower() == ".strm" and keep_names and entry.name not in keep_names:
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

    def run_manual_rescrape_dirs(
        self,
        dirs_text: str,
        override_number: str = "",
        refresh_artwork: bool = True,
        sync_emby: bool = True,
        force_scrape: bool = True,
        forced_tag: str = "",
        on_exists: str = "skip",
    ) -> Dict[str, Any]:
        """Scan specified local or 115 directories and organize/route videos into target library with metadata, artwork & cleanup."""
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)

        raw_lines = [ln.strip() for ln in str(dirs_text or "").splitlines() if ln.strip()]
        if not raw_lines:
            return {"success": False, "message": "请输入至少一个待整理的目录或文件路径"}

        raw_oe = str(on_exists or "skip").strip().lower()
        on_exists_mode = raw_oe if raw_oe in ("skip", "refresh", "overwrite") else "skip"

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
                    item = sc.get_item(FileItem(storage="u115", path=clean_path + "/")) or sc.get_item(
                        FileItem(storage="u115", path=clean_path)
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

            logger.info(
                f"[JavOrganizer] 启动手动整理入库: 共 {len(targets)} 个待处理视频 (forced_tag={forced_tag or 'auto'}, on_exists={on_exists_mode})"
            )

            override_clean = override_number.strip().upper()
            apply_override = bool(override_clean and len(targets) == 1)

            for idx, (src_folder, src_diritem, video_item, all_subs, is_local_source, is_single_video_dir) in enumerate(targets):
                if idx > 0 and not is_local_source:
                    time.sleep(0.5)

                src_folder_name = PurePosixPath(src_folder).name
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

                sibling_subs = self._match_manual_sibling_subs(video_item.name, parsed.number, all_subs, is_single_video_dir)
                parsed = self._enrich_parsed_from_mteam(parsed)
                self._apply_sibling_sub_badge(parsed, sibling_subs)
                if forced_tag:
                    apply_forced_feature_tag(parsed, forced_tag)

                meta = self._scrape_and_translate(parsed, force_refresh=force_scrape)
                if not meta or meta.source == "local":
                    msg = f"未匹配到在线元数据 ({parsed.number})"
                    self._record_manual_outcome(
                        results, "失败", parsed.number, "", video_item.path, video_item.path, src_folder, "no_online_meta", msg
                    )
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
                old_stem = PurePosixPath(video_item.name).stem
                use_crack_model = bool(self._config.get("watermark_crack_model", True))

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
                        u115_oper = Cloud115Watcher.get_u115_oper(sc)
                        if not u115_oper:
                            conflict_err = "u115_not_configured"
                        elif same_dir:
                            dest_dir_item = src_diritem or Cloud115Watcher.ensure_u115_folder(sc, dest_folder)
                            src_entries = sc.list_files(dest_dir_item, recursion=False) or []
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
                            if conflict_item is not None and on_exists_mode == "skip":
                                conflict_err = "dest_exists"
                            elif conflict_item is not None and on_exists_mode == "refresh":
                                target_video_item = conflict_item
                                refreshed_only = True
                                logger.info(f"[JavOrganizer] 手动整理目标已存在，仅刷新 115 元数据与角标 ({parsed.number}): {dest_file_abs}")
                            elif video_item.name != dest_name:
                                if conflict_item is not None and on_exists_mode == "overwrite":
                                    logger.info(f"[JavOrganizer] 手动整理覆盖删除 115 原文件 ({parsed.number}): {dest_file_abs}")
                                    if u115_oper.delete(conflict_item):
                                        time.sleep(1.5)
                                if not u115_oper.rename(video_item, dest_name):
                                    conflict_err = "rename_failed"
                                else:
                                    used_sub_names: set[str] = set()
                                    for sub_item in sibling_subs:
                                        sub_ext = Path(sub_item.name).suffix.lower()
                                        sub_new_name = f"{dest_stem}.chs{sub_ext}"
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
                                                        storage="u115",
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
                                    target_video_item = sc.get_item(FileItem(storage="u115", path=dest_file_abs)) or FileItem(
                                        storage="u115",
                                        type="file",
                                        path=dest_file_abs,
                                        name=dest_name,
                                        fileid=getattr(video_item, "fileid", None),
                                        pickcode=getattr(video_item, "pickcode", None),
                                        size=getattr(video_item, "size", None),
                                    )
                            else:
                                target_video_item = video_item
                                moved_subs = list(sibling_subs)
                        else:
                            dest_dir_item = Cloud115Watcher.ensure_u115_folder(sc, dest_folder)
                            if not dest_dir_item:
                                conflict_err = "cannot_create_115_dir"
                            else:
                                dest_existing = {it.name: it for it in (sc.list_files(dest_dir_item, recursion=False) or [])}
                                conflict_dest = dest_existing.get(dest_name) or (
                                    dest_existing.get(video_item.name) if video_item.name != dest_name else None
                                )
                                if conflict_dest is not None and on_exists_mode == "skip":
                                    conflict_err = "dest_exists"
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
                                    moved_file_abs = dest_file_abs
                                    ok = u115_oper.move(video_item, Path(dest_folder), dest_name)
                                    if not ok:
                                        if sc.get_item(FileItem(storage="u115", path=video_item.path)) is None:
                                            fallback = f"{dest_folder}/{video_item.name}"
                                            if sc.get_item(FileItem(storage="u115", path=fallback)):
                                                moved_file_abs = fallback
                                                ok = True
                                    if not ok:
                                        conflict_err = "move_failed"
                                    else:
                                        if mirror_local and dest_folder.startswith("/媒体库") and src_folder.startswith("/媒体库"):
                                            local_src = Path(src_folder)
                                            if local_src.is_dir():
                                                for lsub in sorted(local_src.iterdir()):
                                                    if lsub.is_file() and lsub.suffix.lower() in SUB_EXTS:
                                                        target_sub = Path(dest_folder) / f"{dest_stem}.chs{lsub.suffix.lower()}"
                                                        if not target_sub.exists():
                                                            Path(dest_folder).mkdir(parents=True, exist_ok=True)
                                                            shutil.copy2(lsub, target_sub)
                                        used_sub_names = set()
                                        for sub_item in sibling_subs:
                                            sub_ext = Path(sub_item.name).suffix.lower()
                                            sub_new_name = f"{dest_stem}.chs{sub_ext}"
                                            if sub_new_name in used_sub_names or sub_new_name in dest_existing:
                                                if is_cleanable_manual_source_dir(src_folder_name, [sub_item]):
                                                    try:
                                                        if u115_oper.delete(sub_item):
                                                            time.sleep(1.5)
                                                    except Exception:
                                                        pass
                                                continue
                                            sub_ok = u115_oper.move(sub_item, Path(dest_folder), sub_new_name)
                                            if not sub_ok and sc.get_item(FileItem(storage="u115", path=f"{dest_folder}/{sub_new_name}")):
                                                try:
                                                    u115_oper.delete(sub_item)
                                                    sub_ok = True
                                                except Exception:
                                                    pass
                                            if sub_ok:
                                                used_sub_names.add(sub_new_name)
                                                moved_sub = sc.get_item(FileItem(storage="u115", path=f"{dest_folder}/{sub_new_name}")) or FileItem(
                                                    storage="u115", type="file", path=f"{dest_folder}/{sub_new_name}", name=sub_new_name
                                                )
                                                moved_subs.append(moved_sub)
                                                if mirror_local and dest_folder.startswith("/媒体库"):
                                                    local_sub = Path(dest_folder) / sub_new_name
                                                    if not local_sub.exists():
                                                        try:
                                                            Path(dest_folder).mkdir(parents=True, exist_ok=True)
                                                            dl = sc.download_file(moved_sub, Path(dest_folder))
                                                            if dl and Path(dl).exists() and Path(dl) != local_sub:
                                                                shutil.move(str(dl), str(local_sub))
                                                        except Exception:
                                                            pass
                                        moved_name = PurePosixPath(moved_file_abs).name
                                        target_video_item = sc.get_item(FileItem(storage="u115", path=moved_file_abs)) or FileItem(
                                            storage="u115",
                                            type="file",
                                            path=moved_file_abs,
                                            name=moved_name,
                                            fileid=getattr(video_item, "fileid", None),
                                            pickcode=getattr(video_item, "pickcode", None),
                                            size=getattr(video_item, "size", None),
                                        )

                    if conflict_err or not target_video_item or not dest_dir_item:
                        reason = conflict_err or "move_failed"
                        is_skip = reason == "dest_exists"
                        msg = (
                            f"目标文件已存在，跳过防止覆盖: {dest_file_abs}"
                            if is_skip
                            else f"115 文件迁移失败 ({reason}): {video_item.path} -> {dest_file_abs}"
                        )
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
                        continue

                    if not refreshed_only and same_dir and old_stem != dest_stem and mirror_local and src_folder.startswith("/媒体库"):
                        local_dir = Path(src_folder)
                        if local_dir.is_dir():
                            for lsub in list(local_dir.iterdir()):
                                if lsub.is_file() and lsub.suffix.lower() in SUB_EXTS and lsub.name.startswith(old_stem):
                                    t_sub = local_dir / f"{dest_stem}.chs{lsub.suffix.lower()}"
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
                            u115_oper = Cloud115Watcher.get_u115_oper(sc)
                            if u115_oper and src_diritem:
                                try:
                                    rem = sc.list_files(src_diritem, recursion=False) or []
                                    if (
                                        clean_empty
                                        and not self._is_protected_manual_dir(src_folder)
                                        and is_cleanable_manual_source_dir(src_diritem.name, rem)
                                    ):
                                        if u115_oper.delete(src_diritem):
                                            time.sleep(1.5)
                                            logger.info(f"[JavOrganizer] 手动整理已清理 115 旧源目录: {src_folder}")
                                    else:
                                        self._cleanup_115_old_entries(u115_oper, rem, old_stem=old_stem, clean_junk=clean_junk)
                                except Exception:
                                    pass
                        if mirror_local and src_folder.startswith("/媒体库"):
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
                    uploaded_item: Optional[FileItem] = None
                    dest_dir_item = None
                    err_reason = ""
                    refreshed_only = False
                    with _U115_LOCK:
                        existing_115 = sc.get_item(FileItem(storage="u115", path=dest_file_abs))
                        if existing_115 and on_exists_mode == "skip":
                            err_reason = "dest_exists"
                        elif existing_115 and on_exists_mode == "refresh":
                            dest_dir_item = Cloud115Watcher.ensure_u115_folder(sc, dest_folder)
                            if not dest_dir_item:
                                err_reason = "cannot_create_115_dir"
                            else:
                                uploaded_item = existing_115
                                refreshed_only = True
                                logger.info(f"[JavOrganizer] 手动整理 115 目标已存在，仅刷新元数据与角标 ({parsed.number}): {dest_file_abs}")
                        else:
                            if existing_115 and on_exists_mode == "overwrite":
                                u115_oper = Cloud115Watcher.get_u115_oper(sc)
                                if u115_oper:
                                    logger.info(f"[JavOrganizer] 手动整理覆盖删除 115 原文件 ({parsed.number}): {dest_file_abs}")
                                    if u115_oper.delete(existing_115):
                                        time.sleep(1.5)
                            dest_dir_item = Cloud115Watcher.ensure_u115_folder(sc, dest_folder)
                            if not dest_dir_item:
                                err_reason = "cannot_create_115_dir"
                            else:
                                logger.info(f"[JavOrganizer] 手动整理上传本地影片到 115: {src_local_path.name} -> {dest_file_abs}")
                                uploaded_item = sc.upload_file(dest_dir_item, src_local_path, dest_name) or sc.get_item(
                                    FileItem(storage="u115", path=dest_file_abs)
                                )
                                if not uploaded_item:
                                    err_reason = "upload_failed"
                    if err_reason or not uploaded_item or not dest_dir_item:
                        reason = err_reason or "upload_failed"
                        is_skip = reason == "dest_exists"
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
                if dest_occupied:
                    if on_exists_mode == "skip":
                        msg = f"目标文件已存在，跳过防止覆盖: {dest_file_abs}"
                        self._record_manual_outcome(
                            results, "跳过", parsed.number, meta.display_title, str(src_local_path), dest_file_abs, src_folder, "dest_exists", msg
                        )
                        continue
                    if on_exists_mode == "refresh":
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

                if not refreshed_only:
                    if same_local_dir:
                        if src_local_path.name != dst_local_path.name:
                            shutil.move(str(src_local_path), str(dst_local_path))
                            local_transfer_mode = "move"
                            for sub_item in sibling_subs:
                                sp = Path(sub_item.path)
                                t_sub = dst_local_path.parent / f"{dest_stem}.chs{sp.suffix.lower()}"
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
                            t_sub = dst_local_path.parent / f"{dest_stem}.chs{sp.suffix.lower()}"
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

        ok_count = sum(1 for r in results if r.get("success"))
        skip_count = sum(1 for r in results if r.get("skipped"))
        fail_count = len(results) - ok_count - skip_count
        logger.info(
            f"[JavOrganizer] 手动整理入库完成: 成功 {ok_count} 部, 跳过 {skip_count} 部, 失败 {fail_count} 部 (共 {len(results)} 项)"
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
    ) -> Dict[str, Any]:
        """Batch re-translate organized movies using the current AI provider/key with checkpointing and 115 lock."""
        if not self._scraper or not self._translator:
            self.init_plugin(self._config)
        if self._translator.provider in ("off", "google") or not self._translator.api_key:
            return {"success": False, "message": "当前未配置有效的 AI 翻译引擎或 API Key"}

        if not self._batch_retranslate_lock.acquire(blocking=False):
            return {"success": False, "message": "已有批量重译任务正在运行中", "status": dict(self._batch_retranslate_status)}

        ckpt_file = self._data_dir / "retranslate_done.json"
        try:
            done_set: set[str] = set()
            if not reset_checkpoint and ckpt_file.exists():
                try:
                    raw_ckpt = json.loads(ckpt_file.read_text(encoding="utf-8"))
                    done_set = {str(x).upper() for x in (raw_ckpt.get("done") or [])}
                except Exception:
                    done_set = set()

            with sqlite3.connect(self._history_db) as conn:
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
                "already_checkpointed": len(done_set),
                "current": "",
                "recent_samples": [],
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._batch_retranslate_status = status
            logger.info(f"[JavOrganizer] 启动批量 AI 重译任务: 待处理={len(queue)} 部 (已完成断点={len(done_set)}, since={since})")

            sc: Optional[StorageChain] = None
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
                            status["plots_recovered"] += 1

                if not meta or meta.source == "local":
                    status["skipped"] += 1
                    continue
                if (meta.category or parsed.category) == "domestic":
                    done_set.add(u_num)
                    status["skipped"] += 1
                    continue

                src_title = meta.original_title or meta.title or u_num
                title_zh, plot_zh, used_ai = self._translator.translate_title_and_plot(
                    src_title, meta.plot, fallback_google_on_block=True
                )
                if not used_ai and not title_zh:
                    time.sleep(5)
                    title_zh, plot_zh, used_ai = self._translator.translate_title_and_plot(
                        src_title, meta.plot, fallback_google_on_block=True
                    )
                if not title_zh:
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
                meta.title_zh = title_zh
                if getattr(self._translator, "plot_translate_mode", "follow_ai") == "off":
                    meta.plot_zh = ""
                elif plot_zh:
                    meta.plot_zh = plot_zh
                self._scraper.save_cache(meta)

                with tempfile.TemporaryDirectory(prefix="javorg_bt_") as td:
                    nfo_path = write_nfo(Path(td), stem=use_stem, meta=meta, parsed=parsed)
                    if is_local_item or (bool(self._config.get("mirror_local_media", True)) and folder_clean.startswith("/媒体库")):
                        local_dir = Path(folder_clean)
                        local_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(nfo_path, local_dir / nfo_path.name)

                    if upload_115 and not is_local_item:
                        if sc is None:
                            sc = StorageChain()
                        with _U115_LOCK:
                            u115_oper = Cloud115Watcher.get_u115_oper(sc)
                            dir_item = sc.get_item(FileItem(storage="u115", path=folder_clean + "/")) or sc.get_item(
                                FileItem(storage="u115", path=folder_clean)
                            )
                            if dir_item:
                                existing = {it.name: it for it in (sc.list_files(dir_item, recursion=False) or [])}
                                if nfo_path.name in existing and u115_oper:
                                    try:
                                        u115_oper.delete(existing[nfo_path.name])
                                    except Exception:
                                        pass
                                sc.upload_file(dir_item, nfo_path, nfo_path.name)

                try:
                    with sqlite3.connect(self._history_db) as conn:
                        conn.execute(
                            "UPDATE organize_history SET title = ? WHERE number = ? AND status = '成功'",
                            (meta.display_title, u_num),
                        )
                        conn.commit()
                except Exception:
                    pass

                if sync_emby and bool(self._config.get("emby_refresh_enabled", True)):
                    self._sync_emby_item_metadata(
                        FileItem(storage="local" if is_local_item else "u115", path=dest_path, name=dest_p.name, type="file"),
                        meta,
                    )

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

                if status["done"] % 10 == 0 or status["done"] <= 3:
                    logger.info(
                        f"[JavOrganizer] 批量重译进度: {status['done']}/{status['total']} "
                        f"(失败={status['failed']}, 补全简介={status['plots_recovered']}) | 最新: {u_num} -> {meta.display_title[:36]}"
                    )
                time.sleep(1.2)

            status["running"] = False
            status["current"] = ""
            status["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.info(
                f"[JavOrganizer] 批量 AI 重译完成: 成功={status['done']}, 跳过={status['skipped']}, "
                f"失败={status['failed']}, 补全简介={status['plots_recovered']}"
            )
            return {"success": True, **status}
        except Exception as e:
            logger.error(f"[JavOrganizer] 批量 AI 重译异常: {e}", exc_info=True)
            self._batch_retranslate_status["running"] = False
            self._batch_retranslate_status["error"] = str(e)
            return {"success": False, "message": str(e)}
        finally:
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
            },
            daemon=True,
        ).start()
        return {"success": True, "started": True, "message": f"已启动后台批量 AI 重译任务 (since={since})"}

    # ------------------------------------------------------------------
    # 115 Cookie Alert & Batch Offline Engine Helpers
    # ------------------------------------------------------------------
    def _send_plugin_notify(self, title: str, text: str) -> None:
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
        return BatchOfflineManager(
            data_dir=data_dir,
            get_config_fn=lambda: dict(getattr(self, "_config", {}) or {}),
            get_owned_numbers_fn=self._collect_owned_numbers_for_batch,
            trigger_scan_fn=lambda: self.run_cloud115_watch(force=True),
            notify_fn=self._send_plugin_notify,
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
                    )
                except Exception as e:
                    return {"success": False, "message": str(e)}
            if act == "import":
                return {"success": True, "imported": imported, "status": mgr.get_status()}
            res = mgr.start(
                batch_size=batch_size,
                cooldown=cooldown,
                notify=notify,
                wait_timeout=wait_timeout,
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

    # ------------------------------------------------------------------
    # Dynamic 115 directory options for UI form
    # ------------------------------------------------------------------
    @staticmethod
    def _fetch_u115_dir_options() -> List[str]:
        global _U115_DIR_CACHE
        now = time.time()
        cached_ts, cached_opts = _U115_DIR_CACHE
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
        if not _U115_LOCK.acquire(blocking=False):
            return list(cached_opts) if cached_opts else opts
        try:
            sc = StorageChain()
            for base in ("/媒体库", "/媒体库/小姐姐", "/媒体库/小姐姐/岛国AV"):
                it = sc.get_item(FileItem(storage="u115", path=base))
                if not it:
                    continue
                for sub in sc.list_files(it, recursion=False) or []:
                    if sub.type == "dir":
                        p = "/" + sub.path.strip("/")
                        if p not in opts:
                            opts.append(p)
            _U115_DIR_CACHE = (time.time(), list(opts))
        except Exception:
            pass
        finally:
            _U115_LOCK.release()
        return opts

    # ------------------------------------------------------------------
    # Vuetify UI Form & Detail Page
    # ------------------------------------------------------------------
    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        if self._target_storage() == "local" and not bool((getattr(self, "_config", None) or {}).get("cloud115_enabled", True)):
            dir_options = [
                "/媒体库/小姐姐/岛国AV/有码",
                "/媒体库/小姐姐/岛国AV/有码中字",
                "/媒体库/小姐姐/岛国AV/无码",
                "/媒体库/小姐姐/岛国AV/无码破解",
                "/媒体库/小姐姐/岛国AV/无码流出",
                "/媒体库/小姐姐/国产传媒",
                "/媒体库/小姐姐",
            ]
        else:
            dir_options = self._fetch_u115_dir_options()
        qb_options = self._fetch_qb_downloader_options()

        def _col(item: dict, md: int = 6, sm: Optional[int] = None) -> dict:
            props: Dict[str, Any] = {"cols": 12, "md": md}
            if sm is not None:
                props["sm"] = sm
            return {"component": "VCol", "props": props, "content": [item]}

        def _switch(model: str, label: str, md: int = 6) -> dict:
            return _col(
                {"component": "VSwitch", "props": {"model": model, "label": label, "color": "primary", "hideDetails": "auto"}},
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
            ("qb_tab", "qB 与本地入库", "mdi-folder-move-outline"),
            ("cloud115_tab", "115 网盘", "mdi-cloud-outline"),
            ("naming_tab", "输出命名", "mdi-format-letter-case"),
            ("scrape_ai_tab", "刮削与翻译", "mdi-translate"),
            ("artwork_sub_tab", "封面与字幕", "mdi-image-multiple-outline"),
            ("external_tab", "外部联动", "mdi-connection"),
            ("mteam_tab", "馒头与清理", "mdi-download-box-outline"),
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
            *_section_header("基础设置", "管理插件主开关、输出命名后缀、默认目标入库目录及海外站点代理策略。"),
            _row(
                _switch("enabled", "启用插件", md=3),
                _switch("preserve_suffix", "保留特征后缀 (-LTX/-UC/-C)", md=3),
                _switch("mirror_local_media", "镜像写入本地 /媒体库（115 模式）", md=3),
                _switch("use_mp_proxy", "复用 MP 系统代理", md=3),
            ),
            _row(
                _field("VCombobox", "target_115_root", "默认目标入库目录", md=6, items=dir_options, hint="115 或本地入库未命中特征规则时的兜底目录，可下拉选择或手填", persistentHint=True),
                _field("VTextField", "proxy", "自定义代理地址", md=6, placeholder="http://127.0.0.1:7890", hint="关闭「复用 MP 系统代理」时生效", persistentHint=True),
            ),
        ]

        qb_tab_panel = [
            *_section_header("qB 与本地入库", "支持「115 网盘」与「纯本地存储（无 115）」两种目标模式；配置本地监测目录与特征分流规则。"),
            _row(
                _field(
                    "VSelect",
                    "target_storage",
                    "入库存储位置",
                    md=6,
                    items=[
                        {"title": "115 网盘 (u115)", "value": "u115"},
                        {"title": "本地存储 (local，无需 115)", "value": "local"},
                    ],
                    hint="没有 115 网盘请选择「本地存储」，将直接通过硬链接/移动/复制整理到本地媒体库目录",
                    persistentHint=True,
                ),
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
                    hint="仅在入库存储为「本地存储」时生效；跨磁盘硬链接失败时会自动降级为复制",
                    persistentHint=True,
                ),
            ),
            _row(
                _field(
                    "VSelect",
                    "qb_downloaders",
                    "qBittorrent 下载器",
                    md=12,
                    items=qb_options,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                    clearable=True,
                    hint="留空则优先使用 MoviePilot 中设为「默认」的 qB；多选时馒头推种按负载分配，每个种子仅发往一个下载器",
                    persistentHint=True,
                ),
            ),
            _row(
                _field(
                    "VPathField",
                    "watch_local_dirs",
                    "qB / 本地待整理目录",
                    md=12,
                    storage="local",
                    placeholder="/pt/小姐姐/",
                    hint="可点击文件夹浏览 MP 容器内目录，也可手填（多目录逗号分隔）；建议 MP 目录设置中该目录媒体类型设为「全部」",
                    persistentHint=True,
                ),
            ),
            _row(
                _switch("local_watch_enabled", "启用本地目录定时扫描整理", md=4),
                _field("VTextField", "local_watch_interval", "本地扫描间隔(分钟)", md=4, type="number"),
                _switch("local_watch_run_once", "保存后立即扫描一次本地目录", md=4),
            ),
            _row(
                _field(
                    "VTextarea",
                    "routing_rules",
                    "特征自动分流规则（115 与本地通用）",
                    md=12,
                    rows=5,
                    hint="每行一条：条件 => 目标目录，支持 leak / uncensored / cracked / chinese / fc2 / amateur / 4k 及 {brand}/{actor}/{studio}/{year}",
                    persistentHint=True,
                ),
            ),
        ]

        cloud115_tab_panel = [
            *_section_header("115 网盘", "配置 115 转存目录自动整理、云端秒移与生活事件防风控监听。"),
            _row(
                _switch("cloud115_enabled", "启用 115 转存监控", md=3),
                _switch("cloud115_clean_empty", "移动后清理空目录", md=3),
                _field(
                    "VSelect",
                    "cloud115_mode",
                    "115 整理方式",
                    md=3,
                    items=[
                        {"title": "云端秒移 (move)", "value": "move"},
                        {"title": "云端复制 (copy)", "value": "copy"},
                    ],
                ),
                _field("VTextField", "cloud115_interval", "监控间隔(分钟)", md=3, type="number"),
            ),
            _row(
                _field("VCombobox", "cloud115_watch_dirs", "115 转存监控目录", md=5, items=dir_options, placeholder="/云下载（多个用逗号分隔）"),
                _field("VTextField", "cloud115_exclude_dirs", "监控排除子目录", md=4, placeholder="remux,4k特效remux,纪录片,种子文件"),
                _switch("cloud115_clean_junk", "清理广告垃圾文件", md=3),
            ),
            _row(
                _field(
                    "VTextField",
                    "cloud115_cookie",
                    "115 Cookie（可选）",
                    md=12,
                    type="password",
                    autocomplete="new-password",
                    placeholder="CID=xxx; KID=xxx; SEID=xxx; UID=xxx",
                    hint="填写后优先启用生活事件驱动并按 15 分钟保底扫描，多余空格会自动清理",
                    persistentHint=True,
                ),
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
            *_section_header("刮削与翻译", "配置 Gemini / OpenAI 中文精译标题与剧情简介、JavDB 凭据，以及可选离线中文词典包。"),
            _row(
                _field(
                    "VSelect",
                    "ai_provider",
                    "AI 翻译引擎",
                    md=4,
                    items=[
                        {"title": "Google Gemini (默认)", "value": "gemini"},
                        {"title": "OpenAI / DeepSeek 兼容", "value": "openai"},
                        {"title": "仅免费 Google 翻译", "value": "google"},
                        {"title": "关闭翻译", "value": "off"},
                    ],
                ),
                _field("VCombobox", "ai_model", "AI 模型", md=4, autocomplete="off", items=["gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-4-argon", "deepseek-chat"]),
                _field(
                    "VSelect",
                    "plot_translate_mode",
                    "简介翻译策略",
                    md=4,
                    items=[
                        {"title": "跟随 AI 引擎精译（默认）", "value": "follow_ai"},
                        {"title": "仅免费 Google 译简介", "value": "google"},
                        {"title": "保留原版简介（不译）", "value": "off"},
                    ],
                ),
            ),
            _row(
                _field("VTextField", "ai_api_key", "AI API Key", md=6, type="password", autocomplete="new-password", placeholder="Gemini Key 或 OpenAI sk-..."),
                _field("VTextField", "ai_base_url", "自定义 Base URL（可选）", md=6, placeholder="OpenAI / DeepSeek 兼容接口地址，Gemini 留空"),
            ),
            _row(
                _field("VTextField", "javdb_cookie", "JavDB Cookie（可选）", md=12, type="password", autocomplete="new-password", placeholder="仅需登录才可见的条目使用"),
            ),
            {"component": "VDivider", "props": {"class": "my-3"}},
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
                _switch("dict_pack_enabled", "启用离线翻译词典包", md=4),
                _switch("dict_pack_auto_update", "每24小时自动检查更新", md=4),
                _switch("dict_pack_sync_now", "保存后立即拉取/更新", md=4),
            ),
            _row(
                _field(
                    "VTextField",
                    "dict_pack_url",
                    "词典包源地址（可选）",
                    md=12,
                    placeholder=DEFAULT_DICT_PACK_BASE_URL,
                    hint="默认从 JavHub 公开 translations 分支拉取（仅非商业使用），本地缓存并支持 SHA-256 校验；可在 translations/overrides.json 自定义纠偏词条",
                    persistentHint=True,
                ),
            ),
        ]

        artwork_sub_tab_panel = [
            *_section_header("封面与字幕", "配置竖版海报角标样式、自定义字体预览，以及 4 级中文字幕自动同步策略。"),
            _panels(
                "_exp_artwork",
                [
                    (
                        "海报角标、字体与实时预览",
                        "mdi-palette-swatch",
                        [
                            _row(
                                _switch("watermark_enabled", "启用封面角标", md=4),
                                _switch("watermark_thumb", "缩略图同步打标", md=4),
                                _switch("watermark_crack_model", "区分破解模型(LTX等)", md=4),
                            ),
                            _row(
                                _field("VSelect", "watermark_style", "水印风格", md=6, items=[{"title": s["title"], "value": s["id"]} for s in WATERMARK_STYLES]),
                                _field(
                                    "VSelect",
                                    "watermark_position",
                                    "水印位置",
                                    md=6,
                                    items=[
                                        {"title": "左上角", "value": "top_left"},
                                        {"title": "右上角", "value": "top_right"},
                                        {"title": "左下角", "value": "bottom_left"},
                                        {"title": "右下角", "value": "bottom_right"},
                                    ],
                                ),
                            ),
                            _row(
                                _field("VSelect", "watermark_font", "角标字体", md=6, items=[{"title": f["title"], "value": f["id"]} for f in WATERMARK_FONTS]),
                                _field(
                                    "VCombobox",
                                    "watermark_custom_font",
                                    "自定义字体路径",
                                    md=6,
                                    items=list_custom_font_files(),
                                    placeholder="/config/plugins/JavOrganizer/fonts/myfont.ttf",
                                    clearable=True,
                                    hint="将 .ttf/.otf/.ttc 放入 /config/plugins/JavOrganizer/fonts/ 后可直接下拉选择",
                                    persistentHint=True,
                                ),
                            ),
                            {"component": "div", "props": {"class": "text-caption text-medium-emphasis mb-2 mt-2"}, "text": "点击下方任意角标卡片即可切换选中并实时预览："},
                            {"component": "VRow", "props": {"dense": True}, "content": preview_cards},
                        ],
                    ),
                    (
                        "中文字幕自动同步",
                        "mdi-subtitles-outline",
                        [
                            _row(
                                _switch("sub_enabled", "同步下载中文字幕", md=4),
                                _switch("sub_thunder", "迅雷 CID/番号字幕", md=4),
                                _switch("sub_subtitlecat", "SubtitleCat 字幕", md=4),
                            ),
                            _row(
                                _switch("sub_opensubtitles", "OpenSubtitles 字幕", md=4),
                                _switch("sub_subdl", "SubDL 字幕", md=4),
                                _switch("sub_skip_if_hardsub", "已有硬字幕(-C/UC)跳过在线", md=4),
                            ),
                            _row(
                                _switch("sub_translate_foreign", "AI 翻译外语字幕", md=4),
                                _switch("sub_auto_badge", "字幕命中自动加「中字」标", md=4),
                                _switch("sub_ffsubsync", "本地整理启用音轨自动校轴（免安装）", md=4),
                            ),
                            _row(
                                _field("VTextField", "opensubtitles_api_key", "OpenSubtitles API Key（可选）", md=6, type="password", autocomplete="new-password", placeholder="开启 OpenSubtitles 时填写免费 Api-Key"),
                                _field("VTextField", "subdl_api_key", "SubDL API Key（可选）", md=6, type="password", autocomplete="new-password", placeholder="开启 SubDL 时填写免费 API Key"),
                            ),
                            _row(
                                _field("VPathField", "local_sub_dir", "本地字幕库目录（可选）", md=12, storage="local", placeholder="/pt/subtitles（优先于在线下载匹配）"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        external_tab_panel = [
            *_section_header("外部联动", "入库 115 后自动触发 OneSTRM Webhook 生成 .strm，并局部刷新 Emby 与高清女优头像。"),
            _row(
                _field("VTextField", "webhook_url", "OneSTRM Webhook", md=12, placeholder="http://172.17.0.1:18003/update_db/moviepilot"),
            ),
            _row(
                _switch("emby_refresh_enabled", "自动刷新 Emby 与女优头像", md=6),
                _field("VTextField", "emby_refresh_delay", "刷新延迟(秒)", md=6, type="number"),
            ),
        ]

        mteam_tab_panel = [
            *_section_header("馒头与清理", "控制 M-Team LTX 自动搜索推种过滤条件、并发限流与入库后自动删种。"),
            _panels(
                "_exp_mteam",
                [
                    (
                        "M-Team LTX 自动检索与过滤",
                        "mdi-magnify-scan",
                        [
                            _row(
                                _switch("mteam_enabled", "启用自动滚动拉取", md=3),
                                _switch("mteam_run_once", "保存后立即拉取一批", md=3),
                                _switch("mteam_only_free", "仅限 Free / 站免", md=3),
                                _switch("mteam_only_chinese", "仅限中字标签/标题", md=3),
                            ),
                            _row(
                                _field("VTextField", "mteam_keyword", "搜索关键词", md=3, placeholder="LTX"),
                                _field("VTextField", "mteam_min_seeders", "最少做种数", md=3, type="number"),
                                _field("VTextField", "mteam_max_pages", "每次最多翻页", md=3, type="number"),
                                _field("VTextField", "mteam_interval", "轮询间隔(分钟)", md=3, type="number"),
                            ),
                        ],
                    ),
                    (
                        "并发限流、空间保护与自动删种",
                        "mdi-harddisk",
                        [
                            _row(
                                _field("VTextField", "mteam_max_active", "qB 最大同时下载数", md=3, type="number"),
                                _field("VTextField", "mteam_batch_limit", "单轮最多推送部数", md=3, type="number"),
                                _field("VTextField", "mteam_max_size_gb", "单部体积上限(GB)", md=3, type="number", hint="填 0 表示不限制体积", persistentHint=True),
                                _field("VTextField", "mteam_min_free_gb", "/pt 最低剩余空间(GB)", md=3, type="number"),
                            ),
                            _row(
                                _switch("qb_auto_delete_enabled", "整理完成后自动删种", md=6),
                                _field("VTextField", "qb_auto_delete_delay", "延迟删种(分钟)", md=6, type="number"),
                            ),
                        ],
                    ),
                ],
            ),
        ]

        tools_tab_panel = [
            *_section_header("手动工具", "对本地或 115 目录执行单部/批量整理入库（按特征分流与命名规则移动、重命名、清理旧目录与刷新），或断点批量 AI 重译历史库。"),
            _panels(
                "_exp_tools",
                [
                    (
                        "手动指定目录整理入库（支持本地 / 115）",
                        "mdi-folder-refresh-outline",
                        [
                            _row(
                                _field(
                                    "VTextarea",
                                    "manual_rescrape_dir",
                                    "待整理的目录或路径（本地或 115）",
                                    md=12,
                                    rows=2,
                                    placeholder="/云下载/临时目录 或 /媒体库/小姐姐/岛国AV/有码中字/ABF-399",
                                    hint="支持单个影片、单个目录或父目录批量（一行一个，最多递归3层）；自动按当前分流与命名规则移动/重命名入库并清理旧源目录",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _field(
                                    "VTextField",
                                    "manual_rescrape_number",
                                    "强制指定番号（可选）",
                                    md=4,
                                    placeholder="留空自动识别，如 ABF-399",
                                    hint="仅单影片无法自动识别番号时填写",
                                    persistentHint=True,
                                ),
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
                                    hint="如文件名未写特征时可手动指定，默认留空自动识别",
                                    persistentHint=True,
                                ),
                                _field(
                                    "VSelect",
                                    "manual_rescrape_on_exists",
                                    "目标已存在处理方式",
                                    md=4,
                                    items=[
                                        {"title": "跳过不覆盖（推荐）", "value": "skip"},
                                        {"title": "仅刷新目标封面与 NFO", "value": "refresh"},
                                        {"title": "覆盖替换目标视频", "value": "overwrite"},
                                    ],
                                    hint="若目标目录已存在同名视频时的动作",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _switch("manual_rescrape_refresh_artwork", "重下封面并重绘角标", md=4),
                                _switch("manual_rescrape_sync_emby", "同步刷新 Emby 与头像", md=4),
                                _switch("manual_rescrape_run_once", "保存后立即执行手动整理入库", md=4),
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
                                    md=6,
                                    placeholder="2026-12-01 19:30:00",
                                    hint="仅处理该时间之后整理成功的影片",
                                    persistentHint=True,
                                ),
                                _switch("batch_retranslate_rescrape_missing", "缺简介时尝试补刮", md=3),
                                _switch("batch_retranslate_upload_115", "同步覆盖 115 NFO", md=3),
                            ),
                            _row(
                                _switch("batch_retranslate_sync_emby", "同步更新 Emby 元数据", md=4),
                                _switch("batch_retranslate_reset_checkpoint", "清空断点从头重译", md=4),
                                _switch("batch_retranslate_run_once", "保存后立即启动批量重译", md=4),
                            ),
                        ],
                    ),
                    (
                        "115 批量离线入库（ed2k / 磁力 · 流控断点）",
                        "mdi-cloud-upload-outline",
                        [
                            _row(
                                _field(
                                    "VTextarea",
                                    "batch_offline_links",
                                    "粘贴离线链接（每行一条，可选）",
                                    md=12,
                                    rows=4,
                                    placeholder="ed2k://|file|...\nmagnet:?xt=urn:btih:...",
                                    hint="保存启动后将自动清空此输入框；大数据包建议用下方文件/压缩包路径",
                                    persistentHint=True,
                                ),
                            ),
                            _row(
                                _field(
                                    "VPathField",
                                    "batch_offline_file",
                                    "或选择 .txt / .zip 链接文件（可选）",
                                    md=8,
                                    storage="local",
                                    placeholder="/config/plugins/JavOrganizer/links.zip",
                                ),
                                _field(
                                    "VTextField",
                                    "batch_offline_zip_pwd",
                                    "ZIP 解压密码（可选）",
                                    md=4,
                                    type="password",
                                    autocomplete="new-password",
                                    placeholder="无密码可留空",
                                ),
                            ),
                            _row(
                                _switch("batch_offline_ed2k_only", "仅提交秒离线率最高的 ed2k", md=4),
                                _switch("batch_offline_dedup", "包内 + 已有库双重去重", md=4),
                                _switch("batch_offline_notify", "CK 失效 / 进度微信通知", md=4),
                            ),
                            _row(
                                _field(
                                    "VTextField",
                                    "batch_offline_batch_size",
                                    "每批链接数（1~100）",
                                    md=4,
                                    type="number",
                                ),
                                _field(
                                    "VTextField",
                                    "batch_offline_cooldown",
                                    "批次间隔冷却（秒）",
                                    md=4,
                                    type="number",
                                ),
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
                                    hint="操作触发后会自动重置为「不操作」",
                                    persistentHint=True,
                                ),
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
            "qb_tab": qb_tab_panel,
            "cloud115_tab": cloud115_tab_panel,
            "naming_tab": naming_tab_panel,
            "scrape_ai_tab": scrape_ai_tab_panel,
            "artwork_sub_tab": artwork_sub_tab_panel,
            "external_tab": external_tab_panel,
            "mteam_tab": mteam_tab_panel,
            "tools_tab": tools_tab_panel,
        }

        return [
            {
                "component": "VForm",
                "content": [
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
            "_exp_artwork": [0],
            "_exp_mteam": [0, 1],
            "_exp_tools": [0, 1],
            "enabled": False,
            "preserve_suffix": True,
            "mirror_local_media": True,
            "use_mp_proxy": True,
            "proxy": "",
            "qb_downloaders": [],
            "target_storage": "u115",
            "local_transfer_mode": "link",
            "local_watch_enabled": False,
            "local_watch_interval": 5,
            "local_watch_run_once": False,
            "watch_local_dirs": "/pt/小姐姐/",
            "target_115_root": DEFAULT_TARGET_ROOT,
            "routing_rules": DEFAULT_ROUTING_RULES,
            "folder_template": DEFAULT_FOLDER_TEMPLATE,
            "file_template": DEFAULT_FILE_TEMPLATE,
            "unknown_actor": DEFAULT_UNKNOWN_ACTOR,
            "multi_actor_threshold": DEFAULT_MULTI_ACTOR_THRESHOLD,
            "multi_actor_label": DEFAULT_MULTI_ACTOR_LABEL,
            "ai_provider": "gemini",
            "ai_model": DEFAULT_GEMINI_MODEL,
            "ai_api_key": "",
            "ai_base_url": "",
            "plot_translate_mode": "follow_ai",
            "dict_pack_enabled": False,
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
            "sub_enabled": True,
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
            "manual_rescrape_refresh_artwork": True,
            "manual_rescrape_sync_emby": True,
            "manual_rescrape_run_once": False,
            "batch_retranslate_since": "2026-12-01 19:30:00",
            "batch_retranslate_rescrape_missing": True,
            "batch_retranslate_upload_115": True,
            "batch_retranslate_sync_emby": True,
            "batch_retranslate_reset_checkpoint": False,
            "batch_retranslate_run_once": False,
            "batch_offline_links": "",
            "batch_offline_file": "",
            "batch_offline_zip_pwd": "",
            "batch_offline_ed2k_only": True,
            "batch_offline_dedup": True,
            "batch_offline_notify": True,
            "batch_offline_batch_size": 85,
            "batch_offline_cooldown": 60,
            "batch_offline_action": "none",
            "mteam_enabled": False,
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
                        {"component": "td", "props": {"class": "text-caption"}, "text": str(r.get("dest_path") or "")},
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
        ]

        if bo.get("total_items", 0) > 0:
            bo_total = int(bo["total_items"])
            bo_idx = int(bo["next_index"])
            bo_pct = round(min(100.0, (bo_idx * 100.0) / max(1, bo_total)), 1)
            bo_st = str(bo.get("status") or "ready")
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
                f"  |  新建 {bo.get('submitted', 0)} · 已存在 {bo.get('already_in_115', 0)} · 失败 {bo.get('failed_count', 0)}"
                f"  |  库内已有跳过 {bo.get('skipped_owned', 0)}"
                f"  |  监控目录待消化 {bo.get('watch_items_now', 0)}"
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
                        {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": f"更新于 {bo.get('updated_at') or '-'}"},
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
                                                            {"component": "th", "text": "目标路径"},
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
        bo_mgr = getattr(self, "_batch_offline", None)
        if bo_mgr is not None:
            try:
                bo_mgr.pause_for_reload()
            except Exception:
                pass
        self._enabled = False
