"""MoviePilot v3 媒体库元数据刷新插件（MetaRefresh）。"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from pathlib import Path
import json
import secrets

from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger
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
    from app.core.event import Event, eventmanager
except ImportError:
    Event = Any  # type: ignore

    class _NoopEventManager:
        @staticmethod
        def register(*_a: Any, **_kw: Any):
            return lambda fn: fn

    eventmanager = _NoopEventManager()

try:
    from app.schemas.types import EventType
except ImportError:

    class EventType:  # type: ignore
        TransferComplete = "transfer.complete"


from . import core, ui, rules, store
from .engine import Engine, num, timestamp, connect

_RUN_LOCK = threading.Lock()


class MetaRefresh(_PluginBase, Engine):
    """Emby / Jellyfin / Plex 媒体库元数据智能定时刷新插件。"""

    plugin_name = "媒体库元数据刷新"
    plugin_desc = "Emby / Jellyfin 缺项检查、入库补全与延迟复核，支持任务队列和 Plex 手动整库刷新。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/metarefresh-v2.png"
    plugin_version = "2.1.0"
    plugin_author = "wei9527633"
    author_url = "https://github.com/wei9527633/MoviePilot-Plugins"
    plugin_config_prefix = "metarefresh_"
    plugin_order = 15
    auth_level = 1

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._enabled = False
        self._mediaservers: List[str] = []
        self._meta_refresh_enabled = False
        self._meta_refresh_scope = "recent"
        self._meta_refresh_days = 3
        self._meta_refresh_mode = "missing"
        self._meta_refresh_interval = 24
        self._meta_refresh_cron = ""
        self._meta_refresh_libraries: Any = []
        self._exclude_libraries: Any = []
        self._item_types: List[str] = list(core.VALID_ITEM_TYPES)
        self._smart_missing_check = True
        self._missing_check_fields: List[str] = list(core.DEFAULT_CHECK_FIELDS)
        self._refresh_placeholder_episode_title = True
        self._auto_emby_episode = False
        self._wait_zh_overview = False
        self._cooldown_days = 7
        self._event_refresh_enabled = True
        self._event_refresh_delay = 15
        self._max_items_per_lib = 500
        self._request_interval_ms = 200
        self._meta_refresh_notify = True
        self._notify_on_empty = False
        self._tg_bot_token = ""
        self._tg_chat_id = ""
        self._proxy = ""
        self._use_system_proxy = False
        self._library_records: List[Dict[str, Any]] = []
        self._stop = threading.Event()
        self._progress = ""
        self._last_post = 0
        self._epoch = 0
        self._preview = {}
        self._scan_epoch = 0
        self._timer = None
        self.ledger = None

    def init_plugin(self, config: Optional[dict] = None) -> None:
        self.stop_service()
        with _RUN_LOCK:
            self._initialize(config)

    def _initialize(self, config):
        self._stop = threading.Event()
        self._preview = {}
        self._epoch += 1
        self._progress = ""
        if self.ledger is None:
            path = (
                self.get_data_path() / "refresh-v2.sqlite" if hasattr(self, "get_data_path") else ":memory:"
            )
            self.ledger = store.Ledger(path)
            if isinstance(path, Path):
                path.chmod(0o600)
        config = dict(config or {})
        with self._lock:
            self._enabled = bool(config.get("enabled", False))
            self._mediaservers = list(config.get("mediaservers") or [])
            self._meta_refresh_enabled = bool(config.get("meta_refresh_enabled", False))
            self._meta_refresh_scope = str(config.get("meta_refresh_scope") or "recent").lower()
            self._meta_refresh_days = max(1, int(config.get("meta_refresh_days") or 3))
            self._meta_refresh_mode = str(config.get("meta_refresh_mode") or "missing").lower()
            self._meta_refresh_interval = max(0, int(config.get("meta_refresh_interval") or 0))
            self._meta_refresh_cron = str(config.get("meta_refresh_cron") or "").strip()
            self._meta_refresh_libraries = config.get("meta_refresh_libraries") or []
            self._exclude_libraries = config.get("exclude_libraries") or []
            self._item_types = core.parse_item_types(config.get("item_types"))
            self._smart_missing_check = bool(config.get("smart_missing_check", True))
            self._missing_check_fields = rules.fields(config.get("missing_check_fields"))
            self._targets_v2 = config.get("target_ids") or []
            self._overrides = config.get("library_rules") or {}
            self._width = num(config.get("min_width"), 800, 100, 5000)
            self._budget = num(config.get("batch_size"), 40, 1, 500)
            self._verify_delay = num(config.get("verify_delay"), 90, 15, 3600)
            self._verify_retries = num(config.get("verify_retries"), 2, 0, 4)
            self._daily = bool(config.get("daily_digest", False))
            self._alert = bool(config.get("alert_errors", True))
            self._retention = num(config.get("history_limit"), 100, 20, 500)
            self._plex = []
            self._scan_epoch = self._epoch
            self._refresh_placeholder_episode_title = bool(
                config.get("refresh_placeholder_episode_title", True)
            )
            self._auto_emby_episode = config.get("auto_emby_episode") is True
            self._wait_zh_overview = config.get("wait_zh_overview") is True
            raw_cooldown = config.get("cooldown_days")
            self._cooldown_days = max(0, min(365, 7 if raw_cooldown in (None, "") else int(raw_cooldown)))
            self._event_refresh_enabled = bool(config.get("event_refresh_enabled", True))
            raw_delay = config.get("event_refresh_delay")
            self._event_refresh_delay = max(0, min(300, 15 if raw_delay in (None, "") else int(raw_delay)))
            self._max_items_per_lib = max(1, min(5000, int(config.get("max_items_per_lib") or 500)))
            raw_interval = config.get("request_interval_ms")
            self._request_interval_ms = max(
                0, min(10000, 200 if raw_interval in (None, "") else int(raw_interval))
            )
            self._meta_refresh_notify = bool(config.get("meta_refresh_notify", True))
            self._notify_on_empty = bool(config.get("notify_on_empty", False))
            self._tg_bot_token = str(config.get("tg_bot_token") or "").strip()
            self._tg_chat_id = str(config.get("tg_chat_id") or "").strip()
            self._proxy = str(config.get("proxy") or "").strip()
            self._use_system_proxy = bool(config.get("use_system_proxy", False))

        if self._enabled and config.get("meta_refresh_run_once"):
            self.update_config(dict(config, meta_refresh_run_once=False))
            self.ledger.set("requested", "保存立即执行")
        counts = self.ledger.counts()
        if self._enabled and (
            self.ledger.get("requested") or any(counts.get(k) for k in (*store.ACTIVE, "events"))
        ):
            self._wake(5)

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    @staticmethod
    def get_render_mode():
        return (
            ("vue", "ui")
            if (Path(__file__).parent / "ui" / "remoteEntry.js").is_file()
            else ("vuetify", None)
        )

    def get_api(self):
        return [
            dict(path="/" + route, endpoint=endpoint, methods=[method], auth="bear", summary=title)
            for route, endpoint, method, title in (
                ("dashboard", self.dashboard, "GET", "检查结果和任务进度"),
                ("action", self.action, "POST", "执行已确认的队列操作"),
                ("run_now", self.api_run_now, "POST", "按计划补缺"),
                ("clear_history", self.api_clear_history, "POST", "清空历史"),
                ("clear_cooldown", self.api_clear_cooldown, "POST", "重置冷却和游标"),
            )
        ]

    def api_run_now(self):
        return self.action({"action": "run"})

    def dashboard(self, group: str = "missing", query: str = "", lib: str = "", page: int = 1):
        data = self.ledger.page(group, query, lib, page)
        report = self.ledger.get("report", {})
        return dict(
            **data,
            enabled=self._enabled,
            schedule=self._meta_refresh_enabled,
            cron=self._meta_refresh_cron or f"每 {self._meta_refresh_interval} 小时",
            event=self._event_refresh_enabled,
            auto_episode=self._auto_emby_episode,
            paused=self.ledger.get("paused", False),
            progress=self._progress or ("任务执行中" if _RUN_LOCK.locked() else ""),
            counts=self.ledger.counts(),
            history=(self.get_data("history") or [])[: self._retention],
            stats=self.get_data("stats") or {},
            report=report,
            modes=rules.MODES,
            plex=self._plex,
            version=self.plugin_version,
        )

    def _plan(self, payload):
        ids, mode = payload.get("ids"), payload.get("mode")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or mode not in rules.MODES:
            raise ValueError("请选择 1 至 500 项和补全方式")
        if not all(isinstance(k, str) and len(k) == 32 for k in ids):
            raise ValueError("选择无效")
        rows = self.ledger.selected(ids)
        if len(rows) != len(ids) or any(r["state"] in (*store.ACTIVE, "protected", "complete") for r in rows):
            raise ValueError("含已提交、已锁定或过期条目，请重新选择")
        if mode == "emby_episode":
            services = self._services()
            if any(
                r["kind"] != "Episode" or getattr(services.get(r["server"]), "type", None) != "emby"
                for r in rows
            ):
                raise ValueError("此方式仅支持 Emby 单集，请单独选择要替换元数据的集数")
        if mode in rules.SAFE and any(
            r["gaps"] and not rules.actionable(r["gaps"].split("、"), mode) for r in rows
        ):
            raise ValueError("存在需要单独确认的条目，或所选方式无法补全的字段")
        ticket = secrets.token_hex(16)
        self._preview = {ticket: (time.monotonic() + 180, rows, mode)}
        return dict(
            success=True,
            ticket=ticket,
            count=len(rows),
            mode=rules.MODES[mode],
            libraries=sorted({r["server"] + " · " + r["library"] for r in rows}),
            fields=sorted({x for r in rows for x in r["gaps"].split("、") if x}),
            strategy=mode,
            risk=mode not in rules.SAFE,
        )

    def action(self, payload: dict):
        op = payload.get("action")
        if not self._enabled or self._stop.is_set():
            return dict(success=False, message="请先启用插件")
        try:
            with self._lock:
                if op in ("history", "cooldown"):
                    if payload.get("confirm") != op:
                        raise ValueError("请确认清理范围")
                    return self.api_clear_history() if op == "history" else self.api_clear_cooldown()
                if op in ("pause", "resume", "cancel"):
                    if op == "cancel":
                        if payload.get("confirm") != "cancel":
                            raise ValueError("请确认取消队列")
                        self._epoch += 1
                        self.ledger.set("requested", None)
                        self.ledger.set("retry", None)
                    self.ledger.control(op)
                    if op == "resume":
                        self._wake(0)
                elif op == "preview":
                    return self._plan(payload)
                elif op == "enqueue":
                    plan = self._preview.pop(payload.get("ticket", ""), None)
                    if not plan or plan[0] < time.monotonic():
                        raise ValueError("预览已失效，请重新选择")
                    if plan[2] not in rules.SAFE and payload.get("confirm") != "overwrite":
                        raise ValueError("请确认覆盖范围")
                    self.ledger.enqueue(plan[1], plan[2])
                    self._wake(0)
                elif op in ("audit", "run", "plex"):
                    if op == "plex" and (
                        payload.get("confirm") != "plex" or payload.get("server") not in self._plex
                    ):
                        raise ValueError("请确认 Plex 服务器和整库影响范围")
                    if op == "run" and self.ledger.get("paused"):
                        raise ValueError("队列已暂停，请先恢复")
                    if not _RUN_LOCK.acquire(blocking=False):
                        raise ValueError("已有任务在执行，请稍后重试")
                    self._progress = "正在准备"

                    def execute():
                        try:
                            if op == "plex":
                                self._plex_run(payload["server"])
                            else:
                                self._scan_epoch = self._epoch
                                self._scan(
                                    "只读检查" if op == "audit" else "面板手动触发", audit=op == "audit"
                                )
                        finally:
                            self._progress = ""
                            _RUN_LOCK.release()

                    threading.Thread(target=execute, daemon=True).start()
                elif op == "reset" and payload.get("confirm") == "reset":
                    if not _RUN_LOCK.acquire(blocking=False):
                        raise ValueError("任务执行中，暂不能重置")
                    try:
                        self._reset(payload.get("key"))
                    finally:
                        _RUN_LOCK.release()
                else:
                    raise ValueError("不支持此操作")
            return dict(success=True)
        except ValueError as err:
            return dict(success=False, message=str(err))

    def _reset(self, scope):
        lib = next((r for r in self.ledger.get("report", {}).get("libraries", []) if r["key"] == scope), None)
        if not lib:
            raise ValueError("请重新检查媒体库")
        with self.ledger.tx() as db:
            keys = [
                r[0] + ":" + r[1] for r in db.execute("SELECT server,item FROM work WHERE scope=?", (scope,))
            ]
            db.execute("DELETE FROM backoff WHERE id IN (SELECT id FROM work WHERE scope=?)", (scope,))
        cooldown = self.get_data("cooldown") or {}
        for key in keys:
            cooldown.pop(key, None)
        self.save_data("cooldown", cooldown)
        self.save_data(
            "scan_cursors",
            {
                k: v
                for k, v in (self.get_data("scan_cursors") or {}).items()
                if rules.libkey(*k.rsplit(":", 1)) != scope
            },
        )

    def api_clear_history(self) -> Dict[str, Any]:
        if not _RUN_LOCK.acquire(blocking=False):
            return dict(success=False, message="任务执行中，请稍后再清理")
        try:
            self.save_data("history", [])
            self.save_data("stats", {})
            return dict(success=True, message="已清空历史与统计")
        finally:
            _RUN_LOCK.release()

    def api_clear_cooldown(self):
        if not _RUN_LOCK.acquire(blocking=False):
            return dict(success=False, message="任务执行中，请稍后重置")
        try:
            with self.ledger.tx() as db:
                db.execute("DELETE FROM backoff")
            self.save_data("cooldown", {})
            self.save_data("scan_cursors", {})
            return dict(success=True, message="冷却及巡检游标已重置")
        finally:
            _RUN_LOCK.release()

    def get_form(self) -> Tuple[Optional[List[dict]], Dict[str, Any]]:
        self._refresh_library_records()
        lib_options = sorted(
            {
                str(r.get("name") or "").strip()
                for r in self._library_records
                if isinstance(r, dict) and str(r.get("name") or "").strip()
            }
        )
        defaults: Dict[str, Any] = {
            "enabled": False,
            "mediaservers": [],
            "meta_refresh_enabled": False,
            "meta_refresh_scope": "recent",
            "meta_refresh_days": 3,
            "meta_refresh_mode": "missing",
            "meta_refresh_interval": 24,
            "meta_refresh_cron": "",
            "meta_refresh_libraries": [],
            "exclude_libraries": [],
            "item_types": list(core.VALID_ITEM_TYPES),
            "smart_missing_check": True,
            "missing_check_fields": list(core.DEFAULT_CHECK_FIELDS),
            "refresh_placeholder_episode_title": True,
            "auto_emby_episode": False,
            "wait_zh_overview": False,
            "cooldown_days": 7,
            "event_refresh_enabled": True,
            "event_refresh_delay": 15,
            "max_items_per_lib": 500,
            "request_interval_ms": 200,
            "meta_refresh_notify": True,
            "notify_on_empty": False,
            "meta_refresh_run_once": False,
            "tg_bot_token": "",
            "tg_chat_id": "",
            "proxy": "",
            "use_system_proxy": False,
        }
        defaults.update(
            target_ids=[],
            library_rules={},
            min_width=800,
            batch_size=40,
            verify_delay=90,
            verify_retries=2,
            daily_digest=False,
            alert_errors=True,
            history_limit=100,
        )
        return ui.build_form(self._server_options(), lib_options, self._library_records), defaults

    def get_page(self) -> List[dict]:
        return ui.build_page(self)

    def _build_meta_refresh_trigger(self) -> Optional[Any]:
        spec = core.parse_schedule_spec(self._meta_refresh_cron, self._meta_refresh_interval)
        if not spec:
            if self._meta_refresh_cron:
                logger.warning(
                    f"【MetaRefresh】定时 Cron 格式无效（{self._meta_refresh_cron}），且未设置有效间隔小时"
                )
            return None
        kind, val = spec
        if kind == "times":
            if len(val) == 1:
                return CronTrigger(hour=val[0][0], minute=val[0][1])
            if len({m for _, m in val}) == 1:
                return CronTrigger(hour=",".join(str(h) for h, _ in val), minute=val[0][1])
            return OrTrigger([CronTrigger(hour=h, minute=m) for h, m in val])
        if kind == "cron":
            try:
                return CronTrigger.from_crontab(val)
            except Exception as err:
                logger.warning(f"【MetaRefresh】CronTrigger 解析失败（{val}） · {type(err).__name__}")
                if self._meta_refresh_interval > 0:
                    return IntervalTrigger(hours=max(1, self._meta_refresh_interval))
                return None
        if kind == "interval":
            return IntervalTrigger(hours=val)
        return None

    def get_service(self) -> List[Dict[str, Any]]:
        services: List[Dict[str, Any]] = []
        if self._enabled and self._meta_refresh_enabled:
            trigger = self._build_meta_refresh_trigger()
            if trigger is not None:
                services.append(
                    {
                        "id": "MetaRefreshTask",
                        "name": "媒体库元数据定时刷新",
                        "trigger": trigger,
                        "func": self.run_meta_refresh,
                        "kwargs": {"trigger_source": "定时任务"},
                    }
                )
        if self._enabled:
            services.append(
                dict(
                    id="MetaRefreshQueue",
                    name="入库队列与补全复核",
                    trigger=CronTrigger(minute="*"),
                    func=self._tick,
                )
            )
            if self._daily and self._meta_refresh_notify:
                services.append(
                    dict(
                        id="MetaRefreshDigest",
                        name="媒体库补全日报",
                        trigger=CronTrigger(hour=22, minute=30),
                        func=self._digest,
                    )
                )
        return services

    @staticmethod
    def _is_post_ok(resp: Any) -> bool:
        if resp is None:
            return False
        status = getattr(resp, "status_code", None)
        if status is not None:
            try:
                return 200 <= int(status) < 300
            except (TypeError, ValueError):
                return False
        return bool(resp)

    def run_meta_refresh(self, trigger_source="定时任务"):
        if not self._enabled or self._stop.is_set():
            return
        if self.ledger.get("paused"):
            self.ledger.set("requested", trigger_source)
            return
        if not _RUN_LOCK.acquire(blocking=False):
            self.ledger.set("requested", trigger_source)
            return
        try:
            self._scan_epoch = self._epoch
            self._scan(trigger_source)
        finally:
            _RUN_LOCK.release()

    def _wake(self, delay):
        with self._lock:
            if self._stop.is_set():
                return
            if self._timer and self._timer.is_alive():
                self._timer.cancel()
            self._timer = threading.Timer(delay, self._tick)
            self._timer.daemon = True
            self._timer.start()

    @eventmanager.register(EventType.TransferComplete)
    def on_transfer_complete(self, event: Event):
        if not self._enabled or not self._event_refresh_enabled or self._stop.is_set():
            return
        q = rules.event_query(getattr(event, "event_data", None))
        if q:
            self.ledger.event(rules.digest(q), q, self._event_refresh_delay)
            self._wake(self._event_refresh_delay + 0.1)

    def _run_event_refresh(self, query):
        if self._enabled and _RUN_LOCK.acquire(blocking=False):
            try:
                self._scan_epoch = self._epoch
                self._scan("入库事件", queries=[query])
            finally:
                _RUN_LOCK.release()

    def _tick(self):
        if self._stop.is_set() or not self._enabled or not _RUN_LOCK.acquire(blocking=False):
            return
        try:
            db = self.ledger
            self._scan_epoch = self._epoch
            if db.ready(verify=True):
                self._verify(self._services())
            if db.get("paused") or self._stop.is_set():
                return
            events = db.due_events() if self._event_refresh_enabled else []
            if events:
                matched = self._scan("入库事件", queries=[json.loads(e["payload"]) for e in events])
                for e in events:
                    db.finish_event(e, e["id"] not in matched)
            requested = db.get("requested")
            retry = db.get("retry")
            if self._scan_epoch != self._epoch:
                return
            if not events and (requested or retry and retry["due"] <= time.time()):
                db.set("requested", None)
                self._scan(requested or "异常重查")
            elif not events and db.ready():
                cooldown = core.prune_cooldown_map(
                    self.get_data("cooldown"), time.time(), self._cooldown_days * 8
                )
                run = dict(refreshed=0, failed=0)
                self._submit(self._services(), run, cooldown)
                self.save_data("cooldown", cooldown)
                if run["refreshed"] or run["failed"]:
                    self._history(
                        dict(
                            run,
                            time=timestamp(),
                            trigger="处理队列",
                            mode="逐项",
                            status="partial" if run["failed"] else "success",
                            summary=f"已提交 {run['refreshed']} 项，失败 {run['failed']} 项",
                        )
                    )
        finally:
            self._progress = ""
            _RUN_LOCK.release()

    def _plex_run(self, name):
        service = self._services().get(name)
        ok = False
        try:
            if service and service.type == "plex":
                ok = service.instance.refresh_root_library() is not False
        finally:
            self._history(
                dict(
                    time=timestamp(),
                    trigger="Plex 手动整库",
                    mode="根媒体库",
                    refreshed=int(ok),
                    failed=int(not ok),
                    status="success" if ok else "failed",
                    summary="已请求服务器刷新" if ok else "无法提交刷新",
                )
            )

    def _history(self, run):
        compact = {k: v for k, v in run.items() if k not in ("libraries", "labels")}
        if compact.get("errors"):
            compact["errors"] = compact["errors"][:8]
        self.save_data("history", ([compact] + (self.get_data("history") or []))[: self._retention])
        stats = self.get_data("stats") or {}
        for k in ("refreshed", "failed", "skipped", "scanned", "runs"):
            key = "total_" + k
            stats[key] = int(stats.get(key) or 0) + (1 if k == "runs" else run.get(k, 0))
        stats["last_run_at"] = run["time"]
        self.save_data("stats", stats)
        if run.get("audit"):
            return
        if run.get("libraries") is not None and run["trigger"] != "入库事件":
            prev = self.ledger.get("retry") or {}
            count = prev.get("count", 0) + 1 if run["trigger"] == "异常重查" else 1
            retry = (
                dict(count=count, due=time.time() + 300 * count) if run.get("errors") and count <= 2 else None
            )
            self.ledger.set("retry", retry)
        if self._meta_refresh_notify and (
            self._notify_on_empty or run["refreshed"] or self._alert and run["failed"]
        ):
            lines = [run["trigger"] + " · " + run["summary"]] + run.get("errors", [])[:5]
            lines.extend(core.group_item_summary(run.get("labels") or [], limit=8))
            self._send_notification(lines)

    def _digest(self):
        today = timestamp()[:10]
        entries = [r for r in self.get_data("history") or [] if r.get("time", "").startswith(today)]
        counts = self.ledger.counts()
        self._send_notification(
            [
                f"今日执行 {len(entries)} 次，提交 {sum(e.get('refreshed', 0) for e in entries)} 项",
                f"当前待复核 {counts.get('verify', 0) + counts.get('uncertain', 0)} 项，待确认 {counts.get('review', 0)} 项",
            ]
        )

    def _resolve_proxies(self) -> Optional[Dict[str, str]]:
        if self._use_system_proxy:
            try:
                from app.runtime.settings import get_runtime_setting

                return core.normalize_proxy_url(get_runtime_setting("PROXY_HOST"))
            except Exception:
                return None
        return core.normalize_proxy_url(self._proxy)

    def _send_notification(self, sections: List[str]) -> None:
        try:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            divider = "━━━━━━━━━━━━━━"
            body = f"{divider}\n" + f"\n{divider}\n".join(sections) + f"\n{divider}\n⏱ {now_str}"
            sent_tg = False
            if self._tg_bot_token and self._tg_chat_id:
                try:
                    import requests as _req

                    tg_text = core.truncate_telegram_text(f"🔄 元数据刷新报告\n{body}")
                    resp = _req.post(
                        f"https://api.telegram.org/bot{self._tg_bot_token}/sendMessage",
                        json={"chat_id": self._tg_chat_id, "text": tg_text},
                        proxies=self._resolve_proxies(),
                        timeout=20,
                    )
                    if resp.status_code == 200 and resp.json().get("ok"):
                        sent_tg = True
                    else:
                        logger.warning(
                            f"【MetaRefresh】TG 通知返回异常（{resp.status_code}），回退到 MP 通知"
                        )
                except Exception as tg_err:
                    logger.warning(
                        f"【MetaRefresh】TG 通知发送失败（{type(tg_err).__name__}），回退到 MP 通知"
                    )

            if not sent_tg:
                self.post_message(
                    mtype=_MsgType.MediaServer,
                    title="🔄 元数据刷新完成",
                    text=body,
                    image=self.plugin_icon,
                )
        except Exception as err:
            logger.warning(f"【MetaRefresh】发送元数据刷新通知失败 · {type(err).__name__}")

    def _server_options(self) -> List[Dict[str, str]]:
        try:
            return [
                {"title": config.name, "value": config.name}
                for config in MediaServerHelper().get_configs().values()
            ]
        except Exception as error:
            logger.debug(f"读取媒体服务器配置失败 · {type(error).__name__}")
            return []

    def _services(self, channel: Optional[str] = None) -> dict:
        try:
            return (
                MediaServerHelper().get_services(
                    type_filter=channel,
                    name_filters=self._mediaservers or None,
                )
                or {}
            )
        except Exception as error:
            logger.debug(f"读取媒体服务器实例失败 · {type(error).__name__}")
            return {}

    def _discover_libraries(self) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        services = self._services()
        self._plex = [n for n, s in services.items() if s.type == "plex"]
        for server_name, service_info in services.items():
            try:
                instance = service_info.instance
                libraries = connect(instance)
                virtual_libraries = []
                for method_name in ("get_emby_virtual_folders", "get_jellyfin_virtual_folders"):
                    method = getattr(instance, method_name, None)
                    if callable(method):
                        try:
                            virtual_libraries = method() or []
                        except Exception:
                            # A failed path lookup must not hide a valid user library list.
                            virtual_libraries = []
                        break
            except Exception as error:
                logger.debug(f"读取 {server_name} 媒体库失败 · {type(error).__name__}")
                continue
            records.extend(core.build_library_records(server_name, libraries, virtual_libraries))
        return records

    def _refresh_library_records(self) -> None:
        try:
            records = self._discover_libraries()
            if isinstance(records, list):
                self._library_records = records
        except Exception as error:
            logger.debug(f"读取具体媒体库失败 · {type(error).__name__}")

    def stop_service(self):
        self._stop.set()
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
