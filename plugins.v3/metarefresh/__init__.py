"""MoviePilot v3 媒体库元数据刷新插件（MetaRefresh）。"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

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

from . import core, ui

_RUN_LOCK = threading.Lock()
_STOP_EVENT = threading.Event()


class MetaRefresh(_PluginBase):
    """Emby / Jellyfin / Plex 媒体库元数据智能定时刷新插件。"""

    plugin_name = "媒体库元数据刷新"
    plugin_desc = "定时或按需刷新 Emby / Jellyfin / Plex 媒体库元数据，支持自动分页、父子级去重、智能缺失预检、请求节流与可视化运行看板。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/metarefresh.png"
    plugin_version = "1.0.0"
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
        self._max_items_per_lib = 500
        self._request_interval_ms = 200
        self._meta_refresh_notify = True
        self._notify_on_empty = False
        self._tg_bot_token = ""
        self._tg_chat_id = ""
        self._proxy = ""
        self._use_system_proxy = False
        self._library_records: List[Dict[str, Any]] = []

    def init_plugin(self, config: Optional[dict] = None) -> None:
        _STOP_EVENT.clear()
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
            self._max_items_per_lib = max(1, min(5000, int(config.get("max_items_per_lib") or 500)))
            self._request_interval_ms = max(0, min(10000, int(config.get("request_interval_ms") or 200)))
            self._meta_refresh_notify = bool(config.get("meta_refresh_notify", True))
            self._notify_on_empty = bool(config.get("notify_on_empty", False))
            self._tg_bot_token = str(config.get("tg_bot_token") or "").strip()
            self._tg_chat_id = str(config.get("tg_chat_id") or "").strip()
            self._proxy = str(config.get("proxy") or "").strip()
            self._use_system_proxy = bool(config.get("use_system_proxy", False))

        self._refresh_library_records()
        if self._enabled and config.get("meta_refresh_run_once"):
            saved_config = dict(config)
            saved_config["meta_refresh_run_once"] = False
            self.update_config(saved_config)
            threading.Thread(
                target=self.run_meta_refresh,
                kwargs={"trigger_source": "保存立即执行"},
                daemon=True,
            ).start()

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/run_now",
                "endpoint": self.api_run_now,
                "methods": ["POST"],
                "summary": "立即执行一次元数据刷新",
                "description": "在后台触发一轮媒体库元数据刷新",
            },
            {
                "path": "/clear_history",
                "endpoint": self.api_clear_history,
                "methods": ["POST"],
                "summary": "清空元数据刷新历史",
                "description": "清空运行历史与累计统计数据",
            },
        ]

    def api_run_now(self) -> Dict[str, Any]:
        if not self._enabled:
            return {"success": False, "message": "插件未启用，请先在设置中启用插件"}
        if _RUN_LOCK.locked():
            return {"success": False, "message": "已有刷新任务正在执行中，请稍候"}
        threading.Thread(
            target=self.run_meta_refresh,
            kwargs={"trigger_source": "面板手动触发"},
            daemon=True,
        ).start()
        return {"success": True, "message": "已提交后台元数据刷新任务"}

    def api_clear_history(self) -> Dict[str, Any]:
        self.save_data("history", [])
        self.save_data("stats", {})
        return {"success": True, "message": "已清空运行历史与统计"}

    def get_form(self) -> Tuple[Optional[List[dict]], Dict[str, Any]]:
        lib_options = sorted(
            {
                str(r.get("name") or "").strip()
                for r in (self._library_records or self._discover_libraries())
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
        return ui.build_form(self._server_options(), lib_options), defaults

    def get_page(self) -> List[dict]:
        return ui.build_page(self)

    def _build_meta_refresh_trigger(self) -> Optional[Any]:
        spec = core.parse_schedule_spec(self._meta_refresh_cron, self._meta_refresh_interval)
        if not spec:
            if self._meta_refresh_cron:
                logger.warning(f"【MetaRefresh】定时 Cron 格式无效（{self._meta_refresh_cron}），且未设置有效间隔小时")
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
                logger.warning(f"【MetaRefresh】CronTrigger 解析失败（{val}）：{err}")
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
                services.append({
                    "id": "MetaRefreshTask",
                    "name": "媒体库元数据定时刷新",
                    "trigger": trigger,
                    "func": self.run_meta_refresh,
                    "kwargs": {"trigger_source": "定时任务"},
                })
        return services

    @staticmethod
    def _extract_json(resp: Any) -> Optional[Dict[str, Any]]:
        if resp is None:
            return None
        if isinstance(resp, dict):
            return resp
        json_fn = getattr(resp, "json", None)
        if callable(json_fn):
            try:
                data = json_fn()
                return data if isinstance(data, dict) else None
            except Exception:
                return None
        return None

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

    def _collect_recent_items(
        self,
        inst: Any,
        cutoff: datetime,
        parent_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """自动分页拉取最近 N 天入库条目，直到超出 cutoff 或达到上限。"""
        page_size = 200
        start_index = 0
        max_items = max(1, int(self._max_items_per_lib or 500))
        include_types = ",".join(self._item_types or list(core.VALID_ITEM_TYPES))
        collected: List[Dict[str, Any]] = []

        while len(collected) < max_items and not _STOP_EVENT.is_set():
            limit = min(page_size, max_items - len(collected))
            url = (
                f"[HOST]Items?SortBy=DateCreated&SortOrder=Descending&Recursive=true"
                f"&IncludeItemTypes={include_types}"
                f"&Fields=DateCreated,SeriesName,SeriesId,ParentIndexNumber,IndexNumber,Overview,ImageTags,ProviderIds"
                f"&StartIndex={start_index}&Limit={limit}&api_key=[APIKEY]"
            )
            if parent_id:
                url += f"&ParentId={parent_id}"
            data = self._extract_json(inst.get_data(url=url))
            if not data:
                break
            items = data.get("Items") or []
            if not items:
                break

            reached_cutoff = False
            for item in items:
                if not isinstance(item, dict) or not item.get("Id"):
                    continue
                created = core.parse_iso_datetime(item.get("DateCreated"))
                if created is not None and created < cutoff:
                    reached_cutoff = True
                    break
                collected.append(item)

            if reached_cutoff or len(items) < limit:
                break
            start_index += len(items)

        return collected

    def run_meta_refresh(self, trigger_source: str = "定时任务") -> None:
        """执行媒体库元数据刷新（带防重入锁、父子去重、智能缺失预检与节流）。"""
        if not self._enabled:
            return
        if not _RUN_LOCK.acquire(blocking=False):
            logger.info(f"【MetaRefresh】上一次刷新任务仍在运行中，跳过本次触发（{trigger_source}）")
            return

        _STOP_EVENT.clear()
        start_ts = time.monotonic()
        total_refreshed = 0
        total_skipped = 0
        total_failed = 0
        notify_sections: List[str] = []

        try:
            services = self._services()
            if not services:
                return

            scope = self._meta_refresh_scope
            days = max(1, int(self._meta_refresh_days or 3))
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            full_mode = self._meta_refresh_mode == "full"
            mode_str = "FullRefresh" if full_mode else "Default"
            rep_str = "true" if full_mode else "false"
            mode_label = "强制全量覆盖" if full_mode else "仅补全缺失"
            use_smart_check = (not full_mode) and self._smart_missing_check
            interval_s = max(0.0, float(self._request_interval_ms or 0) / 1000.0)
            has_lib_filter = bool(
                core.parse_name_set(self._meta_refresh_libraries)
                or core.parse_name_set(self._exclude_libraries)
            )

            for name, service in services.items():
                if _STOP_EVENT.is_set():
                    break
                inst = service.instance
                try:
                    if service.type in ("emby", "jellyfin") and hasattr(inst, "post_data"):
                        libs = inst.get_librarys() or []
                        matched = core.filter_libraries(
                            libs,
                            include_libs=self._meta_refresh_libraries,
                            exclude_libs=self._exclude_libraries,
                        )
                        if has_lib_filter and not matched:
                            continue

                        if scope == "recent" and hasattr(inst, "get_data"):
                            raw_items: List[Dict[str, Any]] = []
                            parent_ids = [lib_id for lib_id, _ in matched] if has_lib_filter else [None]
                            for pid in parent_ids:
                                if _STOP_EVENT.is_set():
                                    break
                                raw_items.extend(self._collect_recent_items(inst, cutoff, parent_id=pid))

                            deduped_items = core.deduplicate_recent_items(raw_items)
                            to_refresh: List[Dict[str, Any]] = []
                            srv_skipped = 0
                            for item in deduped_items:
                                if use_smart_check and not core.check_item_missing_metadata(item):
                                    srv_skipped += 1
                                    continue
                                to_refresh.append(item)

                            srv_refreshed = 0
                            srv_failed = 0
                            refreshed_labels: List[str] = []
                            for idx, item in enumerate(to_refresh):
                                if _STOP_EVENT.is_set():
                                    break
                                item_id = item["Id"]
                                rec_str = "true" if item.get("recursive") else "false"
                                url = (
                                    f"[HOST]Items/{item_id}/Refresh?Recursive={rec_str}"
                                    f"&MetadataRefreshMode={mode_str}&ImageRefreshMode={mode_str}"
                                    f"&ReplaceAllMetadata={rep_str}&ReplaceAllImages={rep_str}&api_key=[APIKEY]"
                                )
                                resp = inst.post_data(url=url)
                                if self._is_post_ok(resp):
                                    srv_refreshed += 1
                                    refreshed_labels.append(item.get("_label") or str(item_id))
                                else:
                                    srv_failed += 1
                                    logger.warning(f"【MetaRefresh】刷新 {name} 条目失败：{item.get('_label') or item_id}")
                                if interval_s > 0 and idx < len(to_refresh) - 1:
                                    _STOP_EVENT.wait(interval_s)

                            total_refreshed += srv_refreshed
                            total_skipped += srv_skipped
                            total_failed += srv_failed
                            logger.info(
                                f"【MetaRefresh】{name} 最近 {days} 天扫描完成：触发 {srv_refreshed} 项，"
                                f"跳过完整 {srv_skipped} 项，失败 {srv_failed} 项 (mode={self._meta_refresh_mode})"
                            )
                            if refreshed_labels or srv_failed > 0 or self._notify_on_empty:
                                lib_text = "、".join(ln for _, ln in matched) if has_lib_filter and matched else "全部媒体库"
                                detail_lines = core.group_item_summary(refreshed_labels, limit=10)
                                lines = [
                                    f"🖥 服务器：{name}",
                                    f"📚 媒体库：{lib_text}",
                                    f"⚙️ 模式：最近 {days} 天 · {mode_label}",
                                    f"📊 结果：刷新 {srv_refreshed} 项 · 跳过完整 {srv_skipped} 项"
                                    + (f" · 失败 {srv_failed} 项" if srv_failed else ""),
                                ]
                                if detail_lines:
                                    lines.append("🎬 刷新明细：")
                                    lines.extend(detail_lines)
                                notify_sections.append("\n".join(lines))
                            continue

                        if matched:
                            lib_names: List[str] = []
                            srv_refreshed = 0
                            srv_failed = 0
                            for idx, (lib_id, lib_name) in enumerate(matched):
                                if _STOP_EVENT.is_set():
                                    break
                                url = (
                                    f"[HOST]Items/{lib_id}/Refresh?Recursive=true"
                                    f"&MetadataRefreshMode={mode_str}&ImageRefreshMode={mode_str}"
                                    f"&ReplaceAllMetadata={rep_str}&ReplaceAllImages={rep_str}&api_key=[APIKEY]"
                                )
                                if self._is_post_ok(inst.post_data(url=url)):
                                    srv_refreshed += 1
                                    lib_names.append(lib_name)
                                else:
                                    srv_failed += 1
                                    logger.warning(f"【MetaRefresh】触发 {name}「{lib_name}」全库刷新失败")
                                if interval_s > 0 and idx < len(matched) - 1:
                                    _STOP_EVENT.wait(interval_s)
                            total_refreshed += srv_refreshed
                            total_failed += srv_failed
                            if lib_names or srv_failed > 0:
                                notify_sections.append("\n".join([
                                    f"🖥 服务器：{name}",
                                    f"📚 媒体库：{'、'.join(lib_names) or '无'}",
                                    f"⚙️ 模式：全部媒体库 · {mode_label}",
                                    f"📊 结果：已触发 {srv_refreshed} 个库" + (f" · 失败 {srv_failed} 个" if srv_failed else ""),
                                ]))
                            continue

                    # Plex 或兜底根库刷新
                    if hasattr(inst, "refresh_root_library"):
                        inst.refresh_root_library()
                        total_refreshed += 1
                        logger.info(f"【MetaRefresh】已触发 {name} 根媒体库刷新")
                        notify_sections.append(f"🖥 服务器：{name}\n⚙️ 模式：根媒体库刷新")
                except Exception as err:
                    total_failed += 1
                    logger.warning(f"【MetaRefresh】触发 {name} 元数据刷新异常：{err}")
        finally:
            duration_s = round(time.monotonic() - start_ts, 1)
            self._record_run_history(
                trigger_source=trigger_source,
                refreshed=total_refreshed,
                skipped=total_skipped,
                failed=total_failed,
                duration_s=duration_s,
            )
            _RUN_LOCK.release()

        if self._meta_refresh_notify and (notify_sections or self._notify_on_empty):
            if not notify_sections:
                notify_sections.append("ℹ️ 本次巡检未发现需要补全元数据的条目。")
            self._send_notification(notify_sections)

    def _record_run_history(
        self,
        trigger_source: str,
        refreshed: int,
        skipped: int,
        failed: int,
        duration_s: float,
    ) -> None:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if failed > 0 and refreshed == 0:
            status = "failed"
        elif failed > 0:
            status = "partial"
        elif refreshed == 0:
            status = "skipped"
        else:
            status = "success"

        scope_label = f"近{self._meta_refresh_days}天" if self._meta_refresh_scope == "recent" else "全库"
        mode_label = "全量" if self._meta_refresh_mode == "full" else "补缺"
        summary = f"触发 {refreshed} 项，跳过 {skipped} 项" + (f"，失败 {failed} 项" if failed else "")

        history = self.get_data("history") or []
        if not isinstance(history, list):
            history = []
        history.insert(0, {
            "time": now_str,
            "trigger": trigger_source,
            "mode": f"{scope_label} · {mode_label}",
            "refreshed": refreshed,
            "skipped": skipped,
            "failed": failed,
            "duration_s": duration_s,
            "status": status,
            "summary": summary,
        })
        self.save_data("history", history[:20])

        stats = self.get_data("stats") or {}
        if not isinstance(stats, dict):
            stats = {}
        stats["total_runs"] = int(stats.get("total_runs") or 0) + 1
        stats["total_refreshed"] = int(stats.get("total_refreshed") or 0) + refreshed
        stats["total_skipped"] = int(stats.get("total_skipped") or 0) + skipped
        stats["total_failed"] = int(stats.get("total_failed") or 0) + failed
        stats["last_run_at"] = now_str
        self.save_data("stats", stats)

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
                    tg_text = core.truncate_telegram_text(f"🔄 元数据刷新完成\n{body}")
                    resp = _req.post(
                        f"https://api.telegram.org/bot{self._tg_bot_token}/sendMessage",
                        json={"chat_id": self._tg_chat_id, "text": tg_text},
                        proxies=self._resolve_proxies(),
                        timeout=20,
                    )
                    if resp.status_code == 200 and resp.json().get("ok"):
                        sent_tg = True
                    else:
                        logger.warning(f"【MetaRefresh】TG 通知返回异常（{resp.status_code}），回退到 MP 通知")
                except Exception as tg_err:
                    logger.warning(f"【MetaRefresh】TG 通知发送失败（{tg_err}），回退到 MP 通知")

            if not sent_tg:
                self.post_message(
                    mtype=_MsgType.MediaServer,
                    title="🔄 元数据刷新完成",
                    text=body,
                    image=self.plugin_icon,
                )
        except Exception as err:
            logger.warning(f"【MetaRefresh】发送元数据刷新通知失败：{err}")

    def _server_options(self) -> List[Dict[str, str]]:
        try:
            return [
                {"title": config.name, "value": config.name}
                for config in MediaServerHelper().get_configs().values()
            ]
        except Exception as error:
            logger.debug(f"读取媒体服务器配置失败：{error}")
            return []

    def _services(self, channel: Optional[str] = None) -> dict:
        try:
            return MediaServerHelper().get_services(
                type_filter=channel,
                name_filters=self._mediaservers or None,
            ) or {}
        except Exception as error:
            logger.debug(f"读取媒体服务器实例失败：{error}")
            return {}

    def _discover_libraries(self) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        for server_name, service_info in self._services().items():
            try:
                instance = service_info.instance
                libraries = instance.get_librarys() or []
                virtual_libraries = []
                for method_name in ("get_emby_virtual_folders", "get_jellyfin_virtual_folders"):
                    method = getattr(instance, method_name, None)
                    if callable(method):
                        virtual_libraries = method() or []
                        break
            except Exception as error:
                logger.debug(f"读取 {server_name} 媒体库失败：{error}")
                continue
            records.extend(core.build_library_records(server_name, libraries, virtual_libraries))
        return records

    def _refresh_library_records(self) -> None:
        try:
            records = self._discover_libraries()
            if isinstance(records, list):
                self._library_records = records
        except Exception as error:
            logger.debug(f"读取具体媒体库失败：{error}")

    def stop_service(self) -> None:
        _STOP_EVENT.set()
