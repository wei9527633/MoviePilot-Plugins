"""MoviePilot v3 原生 Vuetify JSON 配置表单与运行看板。"""

from __future__ import annotations

from typing import Any, Dict, List

MUTED = "opacity:.68;font-size:12px;line-height:1.6;"
STATUS_COLORS = {
    "success": "#2ea87b",
    "partial": "#d9a74b",
    "failed": "#e46e73",
    "skipped": "#8492a6",
}


def _node(component: str, content: Any = None, text: Any = None, **props: Any) -> Dict[str, Any]:
    res: Dict[str, Any] = {"component": component}
    if content is not None:
        res["content"] = content
    if text is not None:
        res["text"] = str(text)
    if props:
        res["props"] = props
    return res


def _col(child: Dict[str, Any], md: int = 6) -> Dict[str, Any]:
    return _node("VCol", content=[child], cols=12, md=md)


def _switch(model: str, label: str, hint: str = "") -> Dict[str, Any]:
    props: Dict[str, Any] = {"model": model, "label": label, "color": "primary"}
    if hint:
        props["hint"] = hint
        props["persistentHint"] = True
    return _node("VSwitch", **props)


def _section(title: str, subtitle: str, cols: List[Dict[str, Any]]) -> Dict[str, Any]:
    return _node(
        "VCard",
        variant="outlined",
        style="margin-bottom:14px;",
        content=[
            _node(
                "VCardText",
                content=[
                    _node("div", text=title, style="font-size:15px;font-weight:600;margin-bottom:2px;"),
                    _node("div", text=subtitle, style=MUTED + "margin-bottom:14px;"),
                    _node("VRow", content=cols),
                ],
            )
        ],
    )


def build_form(server_options: List[Dict[str, str]], library_options: List[str]) -> List[dict]:
    """构建插件配置表单（MP v3 原生 Schema）。"""
    scope_items = [
        {"title": "仅最新入库（按天数，不扫全库）（推荐）", "value": "recent"},
        {"title": "全库轻量缺项巡检（游标分批，推荐大库）", "value": "missing_scan"},
        {"title": "全部媒体库（扫描所选库）", "value": "library"},
    ]
    mode_items = [
        {"title": "仅补全缺失元数据与图片（推荐）", "value": "missing"},
        {"title": "强制全量覆盖元数据与图片", "value": "full"},
    ]
    type_items = [
        {"title": "电影 (Movie)", "value": "Movie"},
        {"title": "剧集 (Series)", "value": "Series"},
        {"title": "单集 (Episode)", "value": "Episode"},
    ]
    check_field_items = [
        {"title": "封面图 (Primary)", "value": "primary"},
        {"title": "背景图 (Backdrop，仅电影/剧集)", "value": "backdrop"},
        {"title": "简介 (Overview)", "value": "overview"},
        {"title": "外部ID (TMDB/IMDB 等，仅电影/剧集)", "value": "provider_ids"},
    ]

    basic_section = _section(
        "基础与定时调度",
        "控制插件总开关、定时刷新频率与保存后立即触发。",
        [
            _col(_switch("enabled", "启用插件", "开启媒体库元数据定时与按需刷新总开关"), md=4),
            _col(_switch("meta_refresh_enabled", "启用定时元数据刷新", "按指定时间/Cron 或间隔小时自动执行"), md=4),
            _col(_switch("meta_refresh_run_once", "保存后立即执行一次", "点击保存后在后台立即运行一轮刷新"), md=4),
            _col(
                _node(
                    "VTextField",
                    model="meta_refresh_cron",
                    label="定时执行时间 / Cron（可选）",
                    placeholder="例如：03:00 或 03:00,15:00 或 0 3 * * *",
                    hint="支持 HH:MM 多时间点或 5 位 Cron；留空则按下方间隔小时执行",
                    persistentHint=True,
                    clearable=True,
                ),
                md=8,
            ),
            _col(
                _node(
                    "VTextField",
                    model="meta_refresh_interval",
                    label="定时刷新间隔（小时）",
                    type="number",
                    hint="仅在 Cron 留空时生效，填 0 表示关闭间隔定时",
                    persistentHint=True,
                ),
                md=4,
            ),
        ],
    )

    strategy_section = _section(
        "刷新范围与智能策略",
        "支持自动分页拉取、父子剧集去重、缺失预检跳过完整条目与请求节流。",
        [
            _col(
                _node(
                    "VSelect",
                    model="meta_refresh_scope",
                    label="刷新范围",
                    items=scope_items,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="meta_refresh_days",
                    label="最新入库天数（仅 recent 模式）",
                    type="number",
                    hint="自动分页拉取最近 N 天入库条目，突破单页 200 条限制",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VSelect",
                    model="meta_refresh_mode",
                    label="元数据刷新模式",
                    items=mode_items,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VSelect",
                    model="item_types",
                    label="条目类型过滤（recent 模式）",
                    items=type_items,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                ),
                md=6,
            ),
            _col(
                _switch(
                    "smart_missing_check",
                    "智能缺失预检（推荐）",
                    "仅补全模式下先逐条检查缺失再做父子去重，避免完整剧集误跳过缺失单集",
                ),
                md=12,
            ),
            _col(
                _node(
                    "VSelect",
                    model="missing_check_fields",
                    label="缺失检查维度（智能预检开启时生效）",
                    items=check_field_items,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                ),
                md=8,
            ),
            _col(
                _node(
                    "VTextField",
                    model="cooldown_days",
                    label="缺项刷新冷却天数",
                    type="number",
                    hint="刷过仍缺失的条目在此天数内不再重复刷，填 0 关闭",
                    persistentHint=True,
                ),
                md=4,
            ),
            _col(
                _switch(
                    "refresh_placeholder_episode_title",
                    "单集占位标题自动更新（推荐）",
                    "检测到单集标题仍为 第X集 / Episode X / EP05 / 纯数字 时，仅覆写文字元数据不动图，TMDB 更新正式标题后自动补齐",
                ),
                md=12,
            ),
            _col(
                _switch(
                    "event_refresh_enabled",
                    "入库事件实时增量刷新（推荐）",
                    "监听 TransferComplete 入库事件，延迟几秒精准匹配并刷新新入库条目（摆脱 DateCreated 不准）",
                ),
                md=8,
            ),
            _col(
                _node(
                    "VTextField",
                    model="event_refresh_delay",
                    label="入库事件延迟（秒）",
                    type="number",
                    hint="等待媒体服务器完成入库扫盘后再查，默认 15 秒",
                    persistentHint=True,
                ),
                md=4,
            ),
            _col(
                _node(
                    "VTextField",
                    model="max_items_per_lib",
                    label="单库/单次查询上限",
                    type="number",
                    hint="recent 截断或 missing_scan 每轮扫描条数，默认 500",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="request_interval_ms",
                    label="刷新请求间隔（毫秒）",
                    type="number",
                    hint="逐条触发刷新间的节流停顿，默认 200ms，避免并发打满媒体服务器",
                    persistentHint=True,
                ),
                md=6,
            ),
        ],
    )

    target_section = _section(
        "媒体服务器与媒体库筛选",
        "支持指定目标服务器，以及媒体库白名单/黑名单精准过滤。",
        [
            _col(
                _node(
                    "VSelect",
                    model="mediaservers",
                    label="目标媒体服务器（留空作用于全部）",
                    items=server_options,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                    clearable=True,
                ),
                md=12,
            ),
            _col(
                _node(
                    "VCombobox",
                    model="meta_refresh_libraries",
                    label="指定媒体库白名单（可选）",
                    items=library_options,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                    clearable=True,
                    hint="留空则作用于所选服务器的全部媒体库",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VCombobox",
                    model="exclude_libraries",
                    label="排除媒体库黑名单（可选）",
                    items=library_options,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                    clearable=True,
                    hint="例如排除 18+、临时目录或无需刮削的媒体库",
                    persistentHint=True,
                ),
                md=6,
            ),
        ],
    )

    notify_section = _section(
        "通知与代理设置",
        "默认通过 MoviePilot 全局消息渠道推送；填写 TG 机器人信息后优先直连 TG，失败自动回退 MP 通知。",
        [
            _col(_switch("meta_refresh_notify", "刷新完成发送通知", "推送刷新汇总与剧集聚合明细"), md=6),
            _col(_switch("notify_on_empty", "无条目刷新时也通知", "开启后即使 0 项被刷新也推送静默巡检报告"), md=6),
            _col(_switch("use_system_proxy", "使用系统代理", "TG 通知使用 MoviePilot 全局 PROXY_HOST"), md=6),
            _col(
                _node(
                    "VTextField",
                    model="proxy",
                    label="自定义代理（可选）",
                    placeholder="http://127.0.0.1:7890",
                    clearable=True,
                    hint="开启「使用系统代理」时忽略此项",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="tg_bot_token",
                    label="TG 机器人 Token（可选）",
                    placeholder="123456:ABC-DEF...",
                    type="password",
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="tg_chat_id",
                    label="TG Chat ID（可选）",
                    placeholder="例如：123456789 或 -100...",
                    clearable=True,
                ),
                md=6,
            ),
        ],
    )

    return [
        _node(
            "VForm",
            content=[
                _node(
                    "VAlert",
                    type="info",
                    variant="tonal",
                    style="margin-bottom:14px;",
                    text="提示：「仅补全缺失」已采用 FullRefresh + ReplaceAll=false 真正联网补缺；「全库轻量缺项巡检」按游标分批扫大库且不触发全库扫盘；开启「入库事件实时增量」可摆脱 DateCreated 时间戳不准的问题。",
                ),
                basic_section,
                strategy_section,
                target_section,
                notify_section,
            ],
        )
    ]


def _stat_card(title: str, value: Any, subtitle: str = "", tone: str = "") -> Dict[str, Any]:
    val_style = "font-size:22px;font-weight:700;margin:4px 0;font-variant-numeric:tabular-nums;"
    if tone:
        val_style += f"color:{tone};"
    return _col(
        _node(
            "VCard",
            variant="outlined",
            content=[
                _node(
                    "VCardText",
                    content=[
                        _node("div", text=title, style=MUTED),
                        _node("div", text=str(value), style=val_style),
                        _node("div", text=subtitle, style=MUTED) if subtitle else _node("span"),
                    ],
                )
            ],
        ),
        md=3,
    )


def build_page(plugin: Any) -> List[dict]:
    """构建运行状态与历史记录看板。"""
    stats = plugin.get_data("stats") or {}
    history = plugin.get_data("history") or []
    if not isinstance(history, list):
        history = []

    enabled = bool(getattr(plugin, "_enabled", False))
    sched_enabled = bool(getattr(plugin, "_meta_refresh_enabled", False))
    state_text = "运行中" if (enabled and sched_enabled) else ("仅手动" if enabled else "已停用")
    state_tone = STATUS_COLORS["success"] if enabled else STATUS_COLORS["skipped"]
    cron_str = str(getattr(plugin, "_meta_refresh_cron", "") or "").strip()
    interval_h = int(getattr(plugin, "_meta_refresh_interval", 0) or 0)
    sched_desc = f"定时：{cron_str}" if cron_str else (f"每 {interval_h} 小时" if interval_h > 0 else "未设自动定时")

    cooldown_data = plugin.get_data("cooldown")
    cooldown_count = len(cooldown_data) if isinstance(cooldown_data, dict) else 0
    cards = _node(
        "VRow",
        style="margin-bottom:14px;",
        content=[
            _stat_card("插件状态", state_text, sched_desc, tone=state_tone),
            _stat_card("累计执行次数", stats.get("total_runs", 0), f"最近：{stats.get('last_run_at', '暂无')}"),
            _stat_card("累计触发刷新", stats.get("total_refreshed", 0), "已向媒体服务器提交刷新", tone=STATUS_COLORS["success"]),
            _stat_card(
                "智能跳过 / 失败",
                f"{stats.get('total_skipped', 0)} / {stats.get('total_failed', 0)}",
                f"冷却缓存：{cooldown_count} 项",
            ),
        ],
    )

    run_btn = _node(
        "VBtn",
        text="立即执行一次刷新",
        color="primary",
        variant="flat",
        prepend_icon="mdi-refresh",
        events={"click": {"api": "plugin/MetaRefresh/run_now", "method": "POST", "params": {}}},
    )
    clear_cooldown_btn = _node(
        "VBtn",
        text="清空冷却与游标",
        variant="outlined",
        prepend_icon="mdi-cached",
        events={"click": {"api": "plugin/MetaRefresh/clear_cooldown", "method": "POST", "params": {}}},
    )
    clear_btn = _node(
        "VBtn",
        text="清空历史记录",
        variant="outlined",
        prepend_icon="mdi-delete-outline",
        events={"click": {"api": "plugin/MetaRefresh/clear_history", "method": "POST", "params": {}}},
    )
    actions = _node(
        "div",
        style="display:flex;align-items:center;gap:10px;margin-bottom:16px;flex-wrap:wrap;",
        content=[run_btn, clear_cooldown_btn, clear_btn],
    )

    headers = ["执行时间", "触发方式", "范围 / 模式", "刷新 / 跳过 / 失败", "耗时", "状态与摘要"]
    rows: List[Dict[str, Any]] = []
    for entry in history[:20]:
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "success")
        status_label = {
            "success": "成功",
            "partial": "部分失败",
            "failed": "失败",
            "skipped": "无待刷新",
        }.get(status, status)
        color = STATUS_COLORS.get(status, STATUS_COLORS["skipped"])
        count_text = f"{entry.get('refreshed', 0)} / {entry.get('skipped', 0)} / {entry.get('failed', 0)}"
        rows.append(
            _node(
                "tr",
                content=[
                    _node("td", text=entry.get("time", "—"), style="padding:10px 12px;white-space:nowrap;font-size:13px;"),
                    _node("td", text=entry.get("trigger", "—"), style="padding:10px 12px;white-space:nowrap;font-size:13px;"),
                    _node("td", text=entry.get("mode", "—"), style="padding:10px 12px;white-space:nowrap;font-size:13px;"),
                    _node("td", text=count_text, style="padding:10px 12px;white-space:nowrap;font-size:13px;font-variant-numeric:tabular-nums;"),
                    _node("td", text=f"{entry.get('duration_s', 0)}s", style="padding:10px 12px;white-space:nowrap;font-size:13px;"),
                    _node(
                        "td",
                        style="padding:10px 12px;font-size:13px;",
                        content=[
                            _node("span", text=status_label, style=f"color:{color};font-weight:600;margin-right:8px;"),
                            _node("span", text=entry.get("summary", ""), style=MUTED),
                        ],
                    ),
                ],
            )
        )

    if not rows:
        rows.append(
            _node(
                "tr",
                content=[
                    _node(
                        "td",
                        text="暂无刷新记录，点击上方「立即执行一次刷新」即可开始。",
                        colspan=len(headers),
                        style="padding:28px;text-align:center;opacity:.65;",
                    )
                ],
            )
        )

    table = _node(
        "VCard",
        variant="outlined",
        content=[
            _node(
                "div",
                style="overflow-x:auto;",
                content=[
                    _node(
                        "table",
                        style="width:100%;border-collapse:collapse;",
                        content=[
                            _node(
                                "thead",
                                content=[
                                    _node(
                                        "tr",
                                        content=[
                                            _node(
                                                "th",
                                                text=h,
                                                style="padding:11px 12px;text-align:left;font-size:12px;opacity:.7;border-bottom:1px solid rgba(var(--v-theme-on-surface),.1);",
                                            )
                                            for h in headers
                                        ],
                                    )
                                ],
                            ),
                            _node("tbody", content=rows),
                        ],
                    )
                ],
            )
        ],
    )

    return [_node("VContainer", fluid=True, style="padding:6px 0;", content=[cards, actions, table])]
