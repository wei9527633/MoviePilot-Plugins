"""MetaRefresh 插件单元测试（无外部依赖，Mock MoviePilot 运行时）。"""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _install_mp_mocks() -> None:
    """注入轻量级 app.* 与 apscheduler.* Mock，便于离线直接导入插件包。"""
    if "apscheduler.triggers.combining" not in sys.modules:
        apscheduler = types.ModuleType("apscheduler")
        triggers = types.ModuleType("apscheduler.triggers")
        combining = types.ModuleType("apscheduler.triggers.combining")
        cron = types.ModuleType("apscheduler.triggers.cron")
        interval = types.ModuleType("apscheduler.triggers.interval")

        class _OrTrigger:
            def __init__(self, items):
                self.items = items

        class _CronTrigger:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            @classmethod
            def from_crontab(cls, expr):
                if len(expr.split()) != 5:
                    raise ValueError("invalid cron")
                return cls(crontab=expr)

        class _IntervalTrigger:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        combining.OrTrigger = _OrTrigger
        cron.CronTrigger = _CronTrigger
        interval.IntervalTrigger = _IntervalTrigger
        sys.modules["apscheduler"] = apscheduler
        sys.modules["apscheduler.triggers"] = triggers
        sys.modules["apscheduler.triggers.combining"] = combining
        sys.modules["apscheduler.triggers.cron"] = cron
        sys.modules["apscheduler.triggers.interval"] = interval

    if "app.sdk.plugin" not in sys.modules:
        app_mod = types.ModuleType("app")
        sdk_mod = types.ModuleType("app.sdk")
        sdk_plugin = types.ModuleType("app.sdk.plugin")
        sdk_logging = types.ModuleType("app.sdk.logging")
        sdk_services = types.ModuleType("app.sdk.services")
        schemas_mod = types.ModuleType("app.schemas")
        schemas_types = types.ModuleType("app.schemas.types")
        runtime_mod = types.ModuleType("app.runtime")
        runtime_settings = types.ModuleType("app.runtime.settings")

        class _DummyPluginBase:
            def __init__(self):
                self._store = {}
                self.sent_messages = []
                self.updated_configs = []

            def save_data(self, key, value):
                self._store[key] = value

            def get_data(self, key):
                return self._store.get(key)

            def update_config(self, cfg):
                self.updated_configs.append(cfg)

            def post_message(self, **kwargs):
                self.sent_messages.append(kwargs)

        class _DummyLogger:
            def info(self, *a, **kw): pass
            def warning(self, *a, **kw): pass
            def debug(self, *a, **kw): pass
            def error(self, *a, **kw): pass

        class _DummyMediaServerHelper:
            def get_configs(self): return {}
            def get_services(self, **kwargs): return {}

        class _MessageType:
            MediaServer = "MediaServer"

        class _EventType:
            TransferComplete = "transfer.complete"

        core_mod = types.ModuleType("app.core")
        core_event = types.ModuleType("app.core.event")

        class _Event:
            def __init__(self, event_type=None, event_data=None):
                self.event_type = event_type
                self.event_data = event_data

        class _EventManager:
            @staticmethod
            def register(*_a, **_kw):
                return lambda fn: fn

        core_event.Event = _Event
        core_event.eventmanager = _EventManager()

        sdk_plugin._PluginBase = _DummyPluginBase
        sdk_logging.logger = _DummyLogger()
        sdk_services.MediaServerHelper = _DummyMediaServerHelper
        schemas_types.MessageType = _MessageType
        schemas_types.EventType = _EventType
        runtime_settings.get_runtime_setting = lambda key: ""

        sys.modules["app"] = app_mod
        sys.modules["app.core"] = core_mod
        sys.modules["app.core.event"] = core_event
        sys.modules["app.sdk"] = sdk_mod
        sys.modules["app.sdk.plugin"] = sdk_plugin
        sys.modules["app.sdk.logging"] = sdk_logging
        sys.modules["app.sdk.services"] = sdk_services
        sys.modules["app.schemas"] = schemas_mod
        sys.modules["app.schemas.types"] = schemas_types
        sys.modules["app.runtime"] = runtime_mod
        sys.modules["app.runtime.settings"] = runtime_settings

    if "requests" not in sys.modules:
        req_mod = types.ModuleType("requests")
        req_mod.post = lambda *a, **kw: None
        sys.modules["requests"] = req_mod


_install_mp_mocks()

import importlib.util  # noqa: E402

def _load_metarefresh_pkg():
    pkg_dir = REPO_ROOT / "plugins.v3" / "metarefresh"
    pkg_name = "metarefresh_test_pkg"
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(pkg_dir)]
    sys.modules[pkg_name] = pkg
    for sub in ("core", "ui", "__init__"):
        mod_name = pkg_name if sub == "__init__" else f"{pkg_name}.{sub}"
        spec = importlib.util.spec_from_file_location(mod_name, pkg_dir / f"{sub}.py")
        mod = importlib.util.module_from_spec(spec)
        if sub == "__init__":
            mod.__path__ = [str(pkg_dir)]
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        if sub != "__init__":
            setattr(pkg, sub, mod)
    return sys.modules[pkg_name]


mr_pkg = _load_metarefresh_pkg()
core = mr_pkg.core
MetaRefresh = mr_pkg.MetaRefresh


class TestCoreLogic(unittest.TestCase):
    def test_parse_schedule_spec(self):
        self.assertEqual(core.parse_schedule_spec("03:00", 24), ("times", [(3, 0)]))
        self.assertEqual(
            core.parse_schedule_spec("03：00，15:30，03:00", 24),
            ("times", [(3, 0), (15, 30)]),
        )
        self.assertEqual(core.parse_schedule_spec("0 3 * * *", 24), ("cron", "0 3 * * *"))
        # 非法时间回退到间隔小时
        self.assertEqual(core.parse_schedule_spec("25:99", 12), ("interval", 12))
        self.assertIsNone(core.parse_schedule_spec("", 0))

    def test_filter_libraries_include_and_exclude(self):
        libs = [
            {"id": "1", "name": "电影"},
            {"id": "2", "name": "电视剧"},
            {"id": "3", "name": "18+"},
        ]
        self.assertEqual(
            core.filter_libraries(libs, include_libs="电影, 18+", exclude_libs="18+"),
            [("1", "电影")],
        )
        self.assertEqual(
            core.filter_libraries(libs, include_libs=[], exclude_libs=["18+"]),
            [("1", "电影"), ("2", "电视剧")],
        )

    def test_deduplicate_recent_items_parent_child(self):
        items = [
            {"Id": "s1", "Type": "Series", "Name": "好剧"},
            {"Id": "e1", "Type": "Episode", "SeriesId": "s1", "SeriesName": "好剧", "ParentIndexNumber": 1, "IndexNumber": 1},
            {"Id": "e2", "Type": "Episode", "SeriesId": "s2", "SeriesName": "老剧新集", "ParentIndexNumber": 2, "IndexNumber": 5},
            {"Id": "m1", "Type": "Movie", "Name": "好电影"},
            {"Id": "m1", "Type": "Movie", "Name": "好电影"},
        ]
        deduped = core.deduplicate_recent_items(items)
        ids = [x["Id"] for x in deduped]
        self.assertEqual(ids, ["s1", "e2", "m1"])
        self.assertTrue(deduped[0]["recursive"])
        self.assertFalse(deduped[1]["recursive"])
        self.assertFalse(deduped[2]["recursive"])

    def test_check_item_missing_metadata(self):
        complete_movie = {
            "Id": "m1",
            "Type": "Movie",
            "ImageTags": {"Primary": "abc"},
            "Overview": "有简介",
            "ProviderIds": {"Tmdb": "123"},
        }
        self.assertEqual(core.check_item_missing_metadata(complete_movie), [])

        incomplete_movie = {
            "Id": "m2",
            "Type": "Movie",
            "ImageTags": {},
            "Overview": "   ",
            "ProviderIds": {},
        }
        self.assertEqual(core.check_item_missing_metadata(incomplete_movie), ["封面图", "简介", "外部ID"])

        # Episode 无 ProviderIds 不算缺失外部ID
        ep_ok = {
            "Id": "e1",
            "Type": "Episode",
            "ImageTags": {"Primary": "x"},
            "Overview": "单集简介",
            "ProviderIds": {},
        }
        self.assertEqual(core.check_item_missing_metadata(ep_ok), [])

    def test_group_item_summary_strict_regex(self):
        labels = [
            "剧集A S01E01",
            "剧集A S01E02",
            "STAGE EDITION",  # 不应被误判为季集
            "电影B",
        ]
        lines = core.group_item_summary(labels, limit=10)
        self.assertEqual(
            lines,
            [
                "  • 剧集A（S01E01 等 2 集）",
                "  • STAGE EDITION",
                "  • 电影B",
            ],
        )

    def test_normalize_proxy_and_truncate(self):
        self.assertEqual(core.normalize_proxy_url("127.0.0.1:7890"), {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"})
        long_text = "A" * 5000
        truncated = core.truncate_telegram_text(long_text, max_len=4000)
        self.assertLessEqual(len(truncated), 4000)
        self.assertIn("截断", truncated)

    def test_is_placeholder_episode_title(self):
        for title in ("", "   ", "第 5 集", "第05话", "第5回", "第 5 期", "Episode 5", "Ep 5", "EP05", "E05", "S01E05", "Part 2", "05"):
            self.assertTrue(
                core.is_placeholder_episode_title({"Type": "Episode", "Name": title}),
                msg=f"expected placeholder for {title!r}",
            )
        for title in ("初入道宗", "第 5 集 初入道宗", "Episode 5: Pilot"):
            self.assertFalse(
                core.is_placeholder_episode_title({"Type": "Episode", "Name": title}),
                msg=f"expected non-placeholder for {title!r}",
            )
        # 非 Episode 类型即使标题像占位符也绝不触发
        self.assertFalse(core.is_placeholder_episode_title({"Type": "Movie", "Name": "Episode 5"}))
        self.assertFalse(core.is_placeholder_episode_title({"Type": "Series", "Name": "第 5 集"}))


class TestPluginExecution(unittest.TestCase):
    def test_pagination_and_cutoff(self):
        plugin = MetaRefresh()
        plugin.init_plugin({"enabled": True, "max_items_per_lib": 500})
        now = datetime.now(timezone.utc)

        page1 = [
            {"Id": f"id_{i}", "Type": "Movie", "Name": f"M{i}", "DateCreated": (now - timedelta(minutes=i * 5)).isoformat()}
            for i in range(200)
        ]
        page2 = [
            {"Id": f"id_{200+i}", "Type": "Movie", "Name": f"M{200+i}", "DateCreated": (now - timedelta(days=1 if i < 20 else 10)).isoformat()}
            for i in range(50)
        ]

        inst = MagicMock()
        inst.get_data.side_effect = [{"Items": page1}, {"Items": page2}]
        cutoff = now - timedelta(days=3)
        items = plugin._collect_recent_items(inst, cutoff=cutoff)
        self.assertEqual(len(items), 220)
        self.assertEqual(inst.get_data.call_count, 2)

    def test_run_meta_refresh_smart_skip_and_tg_fallback(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "recent",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "request_interval_ms": 0,
            "meta_refresh_notify": True,
            "tg_bot_token": "tok",
            "tg_chat_id": "123",
        })
        now = datetime.now(timezone.utc).isoformat()
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib1", "name": "电影"}]
        inst.get_data.return_value = {
            "Items": [
                {
                    "Id": "complete_1",
                    "Type": "Movie", "LockData": False, "LockedFields": [],
                    "Name": "完整电影",
                    "DateCreated": now,
                    "ImageTags": {"Primary": "p"},
                    "Overview": "简介",
                    "ProviderIds": {"Tmdb": "1"},
                },
                {
                    "Id": "missing_1",
                    "Type": "Movie", "LockData": False, "LockedFields": [],
                    "Name": "缺图电影",
                    "DateCreated": now,
                    "ImageTags": {},
                    "Overview": "",
                    "ProviderIds": {},
                },
            ]
        }
        inst.post_data.return_value = MagicMock(status_code=204)

        service_info = MagicMock()
        service_info.type = "emby"
        service_info.instance = inst

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}), \
             patch("requests.post", side_effect=RuntimeError("tg network error")):
            plugin.run_meta_refresh(trigger_source="单元测试")

        # 只刷新了缺失的 1 条，完整电影被跳过
        self.assertEqual(inst.post_data.call_count, 1)
        refresh_url = inst.post_data.call_args.kwargs["url"]
        self.assertIn("Items/missing_1/Refresh", refresh_url)
        self.assertIn("MetadataRefreshMode=FullRefresh", refresh_url)
        self.assertIn("ImageRefreshMode=FullRefresh", refresh_url)
        self.assertIn("ReplaceAllMetadata=false", refresh_url)
        self.assertIn("ReplaceAllImages=false", refresh_url)
        # TG 失败后自动回退到 MP 通知
        self.assertEqual(len(plugin.sent_messages), 1)
        self.assertIn("跳过完整 1 项", plugin.sent_messages[0]["text"])
        # 历史记录和统计已保存
        history = plugin.get_data("history")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["refreshed"], 1)
        self.assertEqual(history[0]["skipped"], 1)
        self.assertEqual(history[0]["status"], "success")

    def test_precheck_before_dedup_keeps_missing_episode(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "recent",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "cooldown_days": 0,
            "request_interval_ms": 0,
            "meta_refresh_notify": False,
        })
        now = datetime.now(timezone.utc).isoformat()
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib_tv", "name": "剧集"}]
        inst.get_data.return_value = {
            "Items": [
                {
                    "Id": "series_ok",
                    "Type": "Series", "LockData": False, "LockedFields": [],
                    "Name": "完整剧集",
                    "DateCreated": now,
                    "ImageTags": {"Primary": "p"},
                    "Overview": "有剧集简介",
                    "ProviderIds": {"Tmdb": "999"},
                },
                {
                    "Id": "ep_miss",
                    "Type": "Episode", "LockData": False, "LockedFields": [],
                    "SeriesId": "series_ok",
                    "SeriesName": "完整剧集",
                    "ParentIndexNumber": 1,
                    "IndexNumber": 8,
                    "DateCreated": now,
                    "ImageTags": {},
                    "Overview": "",
                },
            ]
        }
        inst.post_data.return_value = MagicMock(status_code=204)
        service_info = MagicMock(type="emby", instance=inst)

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin.run_meta_refresh(trigger_source="顺序测试")

        self.assertEqual(inst.post_data.call_count, 1)
        url = inst.post_data.call_args.kwargs["url"]
        self.assertIn("Items/ep_miss/Refresh?Recursive=false", url)

    def test_custom_missing_check_fields_backdrop_and_no_provider(self):
        movie = {
            "Id": "m_nb",
            "Type": "Movie", "LockData": False, "LockedFields": [],
            "ImageTags": {"Primary": "p"},
            "BackdropImageTags": [],
            "Overview": "有简介",
            "ProviderIds": {},
        }
        # 默认不含 backdrop，含 provider_ids
        self.assertEqual(core.check_item_missing_metadata(movie), ["外部ID"])
        # 开启 backdrop 且关闭 provider_ids
        self.assertEqual(
            core.check_item_missing_metadata(movie, ["primary", "backdrop", "overview"]),
            ["背景图"],
        )
        movie_with_bd = dict(movie, BackdropImageTags=["bd1"])
        self.assertEqual(
            core.check_item_missing_metadata(movie_with_bd, ["primary", "backdrop", "overview"]),
            [],
        )

    def test_cooldown_skips_repeat_refresh_and_clear_resets(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "recent",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "cooldown_days": 7,
            "request_interval_ms": 0,
            "meta_refresh_notify": False,
        })
        now = datetime.now(timezone.utc).isoformat()
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib1", "name": "电影"}]
        inst.get_data.return_value = {
            "Items": [
                {
                    "Id": "cold_1",
                    "Type": "Movie", "LockData": False, "LockedFields": [],
                    "Name": "冷门缺图",
                    "DateCreated": now,
                    "ImageTags": {},
                    "Overview": "",
                    "ProviderIds": {},
                }
            ]
        }
        inst.post_data.return_value = MagicMock(status_code=204)
        service_info = MagicMock(type="emby", instance=inst)

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin.run_meta_refresh(trigger_source="第1轮")
            self.assertEqual(inst.post_data.call_count, 1)

            plugin.run_meta_refresh(trigger_source="第2轮冷却内")
            self.assertEqual(inst.post_data.call_count, 1)
            self.assertEqual(plugin.get_data("history")[0]["skipped"], 1)

            # A submitted item remains pending until a read-back, even across a cache reset.
            plugin.api_clear_cooldown()
            plugin.run_meta_refresh(trigger_source="仍待复核")
            self.assertEqual(inst.post_data.call_count, 1)
            with plugin.ledger.tx() as db:
                db.execute("UPDATE work SET due=0,tries=4")
            plugin._tick()
            self.assertEqual(plugin.ledger.counts().get('review'), 1)
            res = plugin.api_clear_cooldown()
            self.assertTrue(res["success"])
            plugin.run_meta_refresh(trigger_source="第3轮清空后")
            self.assertEqual(inst.post_data.call_count, 2)

    def test_missing_scan_cursor_advances_and_resets(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "missing_scan",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "max_items_per_lib": 2,
            "cooldown_days": 7,
            "request_interval_ms": 0,
            "meta_refresh_notify": False,
        })
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib1", "name": "大库"}]
        inst.get_data.side_effect = [
            {
                "TotalRecordCount": 3,
                "Items": [
                    {"Id": "a1", "Type": "Movie", "LockData": False, "LockedFields": [], "Name": "A1", "ImageTags": {"Primary": "p"}, "Overview": "ok", "ProviderIds": {"Tmdb": "1"}},
                    {"Id": "a2", "Type": "Movie", "LockData": False, "LockedFields": [], "Name": "A2", "ImageTags": {}, "Overview": "", "ProviderIds": {}},
                ],
            },
            {
                "TotalRecordCount": 3,
                "Items": [
                    {"Id": "a3", "Type": "Movie", "LockData": False, "LockedFields": [], "Name": "A3", "ImageTags": {}, "Overview": "ok", "ProviderIds": {"Tmdb": "3"}},
                ],
            },
        ]
        inst.post_data.return_value = MagicMock(status_code=204)
        service_info = MagicMock(type="emby", instance=inst)

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin.run_meta_refresh(trigger_source="巡检第1轮")
            self.assertEqual(plugin.get_data("scan_cursors")["MyEmby:lib1"], 2)
            self.assertIn("StartIndex=0&Limit=2", inst.get_data.call_args_list[0].kwargs["url"])
            self.assertIn("Items/a2/Refresh", inst.post_data.call_args_list[0].kwargs["url"])

            plugin.run_meta_refresh(trigger_source="巡检第2轮")
            self.assertEqual(plugin.get_data("scan_cursors")["MyEmby:lib1"], 0)
            self.assertIn("StartIndex=2&Limit=2", inst.get_data.call_args_list[1].kwargs["url"])
            self.assertIn("Items/a3/Refresh", inst.post_data.call_args_list[1].kwargs["url"])

    def test_event_transfer_complete_targets_by_tmdb(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "event_refresh_enabled": True,
            "event_refresh_delay": 0,
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "meta_refresh_notify": False,
        })
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib1", "name": "电影"}]
        inst.get_data.return_value = {
            "Items": [
                {
                    "Id": "ev_1",
                    "Type": "Movie", "LockData": False, "LockedFields": [],
                    "Name": "测试电影",
                    "ImageTags": {},
                    "Overview": "",
                    "ProviderIds": {"Tmdb": "12345"},
                }
            ]
        }
        inst.post_data.return_value = MagicMock(status_code=204)
        service_info = MagicMock(type="emby", instance=inst)

        mediainfo = types.SimpleNamespace(title="测试电影", tmdb_id=12345, imdb_id="", year="2026", type="电影")
        transferinfo = types.SimpleNamespace(target_item=types.SimpleNamespace(path="/media/测试电影.mkv"))
        query = core.extract_transfer_query({"mediainfo": mediainfo, "transferinfo": transferinfo})
        self.assertIsNotNone(query)
        self.assertEqual(query["tmdb_id"], "12345")
        self.assertEqual(query["media_type"], "Movie")

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin._run_event_refresh(query)

        self.assertIn("AnyProviderIdEquals=tmdb.12345", inst.get_data.call_args.kwargs["url"])
        self.assertEqual(inst.post_data.call_count, 1)
        self.assertIn("Items/ev_1/Refresh?Recursive=false", inst.post_data.call_args.kwargs["url"])
        self.assertIn("MetadataRefreshMode=FullRefresh", inst.post_data.call_args.kwargs["url"])
        self.assertIn("ReplaceAllMetadata=false", inst.post_data.call_args.kwargs["url"])
        self.assertEqual(plugin.get_data("history")[0]["trigger"], "入库事件")

    def test_placeholder_episode_requires_explicit_text_overwrite(self):
        plugin = MetaRefresh()
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "recent",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "refresh_placeholder_episode_title": True,
            "cooldown_days": 0,
            "request_interval_ms": 0,
            "meta_refresh_notify": False,
        })
        now = datetime.now(timezone.utc).isoformat()
        inst = MagicMock()
        inst.get_librarys.return_value = [{"id": "lib1", "name": "混合"}]
        inst.get_data.return_value = {
            "Items": [
                {
                    "Id": "ep_ph",
                    "Type": "Episode", "LockData": False, "LockedFields": [],
                    "Name": "第 5 集",
                    "SeriesId": "s1",
                    "SeriesName": "凡人",
                    "ParentIndexNumber": 1,
                    "IndexNumber": 5,
                    "DateCreated": now,
                    "ImageTags": {"Primary": "p"},
                    "Overview": "已有临时简介",
                },
                {
                    "Id": "ep_ok",
                    "Type": "Episode", "LockData": False, "LockedFields": [],
                    "Name": "初入道宗",
                    "SeriesId": "s1",
                    "SeriesName": "凡人",
                    "ParentIndexNumber": 1,
                    "IndexNumber": 6,
                    "DateCreated": now,
                    "ImageTags": {"Primary": "p"},
                    "Overview": "已有正式简介",
                },
                {
                    "Id": "mv_miss",
                    "Type": "Movie", "LockData": False, "LockedFields": [],
                    "Name": "缺图电影",
                    "DateCreated": now,
                    "ImageTags": {},
                    "Overview": "",
                    "ProviderIds": {},
                },
            ]
        }
        inst.post_data.return_value = MagicMock(status_code=204)
        service_info = MagicMock(type="emby", instance=inst)

        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin.run_meta_refresh(trigger_source="占位测试")

        self.assertEqual(inst.post_data.call_count, 1)
        self.assertIn("Items/mv_miss/Refresh", inst.post_data.call_args.kwargs["url"])
        self.assertIn("ReplaceAllMetadata=false", inst.post_data.call_args.kwargs["url"])
        episode = plugin.dashboard(group="titles")["rows"][0]
        self.assertEqual(episode["state"], "review")
        ticket = plugin.action(dict(action="preview", mode="rewrite", ids=[episode["id"]]))["ticket"]
        with patch.object(plugin, "_wake"), patch.object(plugin, "_services", return_value={"MyEmby":service_info}):
            self.assertTrue(plugin.action(dict(action="enqueue",ticket=ticket,confirm="overwrite"))["success"])
            old = inst.get_data.return_value
            inst.get_data.return_value = {"Items": [old["Items"][0]]}
            plugin._tick()
            inst.get_data.return_value = old
        self.assertEqual(inst.post_data.call_count, 2)
        url = inst.post_data.call_args.kwargs["url"]
        self.assertIn("Items/ep_ph/Refresh?Recursive=false", url)
        self.assertIn("ReplaceAllMetadata=true", url)
        self.assertIn("ReplaceAllImages=false", url)
        self.assertIn("ImageRefreshMode=None", url)

        # 关闭开关后占位单集被跳过
        plugin.init_plugin({
            "enabled": True,
            "meta_refresh_scope": "recent",
            "meta_refresh_mode": "missing",
            "smart_missing_check": True,
            "refresh_placeholder_episode_title": False,
            "cooldown_days": 0,
            "request_interval_ms": 0,
            "meta_refresh_notify": False,
        })
        # Start with a new store to isolate the disabled rule from pending verification.
        plugin.ledger = mr_pkg.store.Ledger(':memory:')
        inst.post_data.reset_mock()
        with patch.object(plugin, "_services", return_value={"MyEmby": service_info}):
            plugin.run_meta_refresh(trigger_source="关闭占位开关")
        self.assertEqual(inst.post_data.call_count, 1)
        self.assertIn("Items/mv_miss/Refresh", inst.post_data.call_args.kwargs["url"])

    def test_reentrancy_lock_blocks_concurrent_run(self):
        plugin = MetaRefresh()
        plugin.init_plugin({"enabled": True})
        acquired = mr_pkg._RUN_LOCK.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            with patch.object(plugin, "_services") as mock_svc:
                plugin.run_meta_refresh(trigger_source="并发测试")
                mock_svc.assert_not_called()
        finally:
            mr_pkg._RUN_LOCK.release()


if __name__ == "__main__":
    unittest.main()
