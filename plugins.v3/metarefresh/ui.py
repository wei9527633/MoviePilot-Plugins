"""MoviePilot native form schema, also used by the Vue settings window."""

from . import rules


def node(component, children=None, text=None, **props):
    result = dict(component=component, props=props)
    if children is not None:
        result["content"] = children
    if text is not None:
        result["text"] = text
    return result


def build_form(server_options, names, libraries):
    options = [
        dict(title=r["server"] + " · " + r["name"], value=rules.libkey(r["server"], r["id"]))
        for r in libraries
        if r.get("id")
    ]

    def section(title, hint, *items):
        return node(
            "VCard",
            [
                node(
                    "VCardText",
                    [
                        node("h3", text=title),
                        node("p", text=hint, style="margin:4px 0 18px;opacity:.73;"),
                        node(
                            "VRow",
                            [
                                node("VCol", [x], cols=12, md=12 if x["props"].get("multiple") else 6)
                                for x in items
                            ],
                        ),
                    ],
                )
            ],
            variant="outlined",
            style="margin-bottom:12px",
        )

    def field(key, label, hint="", control="VTextField", **kwargs):
        return node(
            control,
            model=key,
            label=label,
            hint=hint,
            persistentHint=bool(hint),
            density="comfortable",
            variant="outlined",
            color="primary",
            **kwargs,
        )

    def switch(key, label, hint=""):
        return field(key, label, hint, "VSwitch")

    def select(key, label, items, multiple=False, hint=""):
        if isinstance(items, dict):
            items = [dict(value=k, title=v) for k, v in items.items()]
        return field(
            key,
            label,
            hint,
            "VSelect",
            items=items,
            multiple=multiple,
            chips=multiple,
            closableChips=multiple,
        )

    def number(key, label, lo, hi, hint=""):
        return field(key, label, hint, type="number", min=lo, max=hi)

    return [
        node(
            "VForm",
            [
                section(
                    "服务器与媒体库",
                    "库名白名单、排除名单和库 ID 同时生效。排除优先，查库失败不会扩大范围。",
                    switch("enabled", "启用插件"),
                    switch("meta_refresh_run_once", "保存后执行一次补缺"),
                    select("mediaservers", "媒体服务器（留空选全部）", server_options, True),
                    select("target_ids", "限定到服务器与库 ID（可选）", options, True),
                    select("meta_refresh_libraries", "库名白名单（留空不限制）", names, True),
                    select("exclude_libraries", "排除库名", names, True),
                ),
                section(
                    "扫描计划",
                    "按最近入库时间检查或按库分批巡检。入库事件优先处理，同一条目合并。",
                    switch("meta_refresh_enabled", "定时检查与补缺"),
                    select(
                        "meta_refresh_scope",
                        "检查范围",
                        dict(
                            recent="最近入库",
                            missing_scan="全库分批巡检",
                            library="全库分批巡检（兼容旧设置）",
                        ),
                    ),
                    field("meta_refresh_cron", "时间点或 Cron", "例如 03:00,15:00 或 0 3 * * *"),
                    number("meta_refresh_interval", "间隔小时", 0, 8760, "未填时间点时生效，0 关闭"),
                    number("meta_refresh_days", "最近入库天数", 1, 3650),
                    number("max_items_per_lib", "单库每轮检查上限", 1, 5000),
                    switch("event_refresh_enabled", "入库事件增量处理"),
                    number("event_refresh_delay", "等待媒体库入库（秒）", 0, 300),
                    select(
                        "item_types",
                        "条目类型",
                        {k: v for k, v in rules.KINDS.items() if k != "Season"},
                        True,
                    ),
                ),
                section(
                    "补全规则",
                    "默认仅补缺失。锁定或锁定状态未知的条目跳过。单集自动替换仅在补全范围为「仅补缺失」时生效。",
                    select("meta_refresh_mode", "自动补全范围", {k: rules.MODES[k] for k in rules.SAFE}),
                    switch("smart_missing_check", "智能缺项预检", "关闭后也会向完整条目发送补缺请求"),
                    switch("refresh_placeholder_episode_title", "检测单集占位标题"),
                    switch(
                        "auto_emby_episode",
                        "Emby 单集自动替换元数据",
                        "只处理检测到缺简介或占位标题的单集。会覆盖手工编辑的文字，保留已有图片。每集至少间隔 24 小时。",
                    ),
                    switch(
                        "wait_zh_overview",
                        "等待 TMDB 简体中文简介",
                        "配合单集自动替换使用。仅缺简介时查到中文才提交，近期扫描会继续跟进入库 90 天内的缺简介单集。占位标题优先处理。",
                    ),
                    number(
                        "min_width", "海报最低宽度（像素）", 100, 5000, "启用低分辨率检查会额外读取图片信息"
                    ),
                    select(
                        "missing_check_fields",
                        "检查字段",
                        rules.FIELDS,
                        True,
                        "季检查会自动纳入季条目。非中文简介、低清封面和演员头像仅提示复查。",
                    ),
                ),
                section(
                    "队列与重试",
                    "每分钟处理一批，先复核再提交。未确认的提交只重新读取，不重复写入。",
                    number("batch_size", "每批最多提交", 1, 500),
                    number("request_interval_ms", "提交间隔（毫秒）", 0, 10000),
                    number("cooldown_days", "同一条目冷却天数", 0, 365, "0 关闭，待复核条目仍会去重"),
                    number("verify_delay", "首次复核等待（秒）", 15, 3600),
                    number("verify_retries", "追加复核次数", 0, 4, "每轮等待时间增加到上轮的 3 倍"),
                ),
                section(
                    "通知与维护",
                    "默认走 MoviePilot 通知，填写 Telegram 配置后优先使用机器人。",
                    switch("meta_refresh_notify", "发送结果通知"),
                    switch("alert_errors", "异常提醒"),
                    switch("notify_on_empty", "无缺项也通知"),
                    switch("daily_digest", "22:30 每日汇总"),
                    number("history_limit", "保留任务记录条数", 20, 500),
                    switch("use_system_proxy", "Telegram 使用系统代理"),
                    field("proxy", "自定义代理", type="password"),
                    field("tg_bot_token", "Telegram Bot Token", type="password"),
                    field("tg_chat_id", "Telegram Chat ID"),
                ),
            ],
        )
    ]


def build_page(plugin):
    report = plugin.ledger.get("report", {})
    return [
        node(
            "VContainer",
            [
                node("h3", text="媒体库元数据刷新"),
                node("p", text=report.get("summary", "暂无检查记录")),
                *[node("p", text=error) for error in report.get("errors", [])],
                *[
                    node("p", text=h.get("time", "") + " · " + h.get("summary", ""))
                    for h in (plugin.get_data("history") or [])[:20]
                ],
            ],
        )
    ]
