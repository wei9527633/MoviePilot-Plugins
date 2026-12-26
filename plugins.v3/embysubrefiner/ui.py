"""MoviePilot v3 Vuetify JSON configuration form and dashboard UI for EmbySubRefiner."""

from __future__ import annotations

from typing import Any, Dict, List

MUTED = "opacity:.68;font-size:12px;line-height:1.6;"
STATUS_COLORS = {
    "success": "#2ea87b",
    "done": "#2ea87b",
    "error": "#e46e73",
    "failed": "#e46e73",
    "queued": "#8492a6",
    "extracting": "#3b82f6",
    "transcribing": "#3b82f6",
    "translating": "#8b5cf6",
    "uploading": "#10b981",
    "moving": "#f59e0b",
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


def build_form(server_options: List[Dict[str, str]], status_summary: Dict[str, Any] | None = None) -> List[dict]:
    """Build MoviePilot v3 configuration form styled after JavOrganizer (top bar + vertical VTabs + VWindow)."""
    summary = dict(status_summary or {})
    enabled = bool(summary.get("enabled", False))
    worker_ok = bool(summary.get("worker_ok", False))
    worker_backend = str(summary.get("whisper_backend") or "").strip()
    queue_cnt = int(summary.get("queue_count", 0) or 0)
    pending_115_cnt = int(summary.get("pending_115_count", 0) or 0)

    whisper_items = [
        {"title": "small（速度快 · 约 25 分钟/部）", "value": "small"},
        {"title": "large-v3-turbo（推荐 · 日语精度与速度最均衡）", "value": "large-v3-turbo"},
        {"title": "medium（传统高精度档位，约 45–50 分钟/部）", "value": "medium"},
        {"title": "large-v3（最高精度，适合 GPU 算力机）", "value": "large-v3"},
    ]

    lang_items = [
        {"title": "日语（默认 · 适合日剧 / 岛国 AV / 动漫）", "value": "ja"},
        {"title": "自动检测语言（适合美剧 / 韩剧 / 混合库）", "value": "auto"},
        {"title": "英语（en）", "value": "en"},
        {"title": "韩语（ko）", "value": "ko"},
    ]

    # Top global status chips bar
    top_chips: List[Dict[str, Any]] = [
        _node(
            "VChip",
            text="运行中" if enabled else "已停用",
            color="success" if enabled else "default",
            size="small",
            variant="tonal",
        ),
        _node(
            "VChip",
            text=(
                f"算力端在线（{'Metal GPU' if worker_backend == 'whispercpp' else (worker_backend or '在线')}）"
                if worker_ok
                else "算力端离线（自动排队）"
            ),
            color="success" if worker_ok else "warning",
            size="small",
            variant="tonal",
        ),
    ]
    if queue_cnt > 0:
        top_chips.append(
            _node("VChip", text=f"排队中: {queue_cnt} 部", color="info", size="small", variant="tonal")
        )
    if pending_115_cnt > 0:
        top_chips.append(
            _node("VChip", text=f"115 待补传: {pending_115_cnt} 个", color="warning", size="small", variant="tonal")
        )

    top_bar = _node(
        "VCard",
        variant="outlined",
        rounded="lg",
        **{"class": "pa-3 mb-3"},
        content=[
            _node(
                "div",
                **{"class": "d-flex align-center justify-space-between flex-wrap ga-2"},
                content=[
                    _node(
                        "div",
                        **{"class": "d-flex align-center flex-wrap ga-2"},
                        content=[
                            _node("VIcon", icon="mdi-subtitles-outline", color="primary", size="small"),
                            *top_chips,
                        ],
                    ),
                    _node(
                        "span",
                        text="修改设置后点击右下角「保存」立即生效",
                        **{"class": "text-caption text-medium-emphasis"},
                    ),
                ],
            )
        ],
    )

    nav_tabs = [
        ("basic_tab", "基础与收藏", "mdi-heart-cog-outline"),
        ("worker_tab", "算力与模型", "mdi-chip"),
        ("translate_tab", "翻译与词典", "mdi-translate-variant"),
        ("storage_tab", "115 与目录迁移", "mdi-cloud-sync-outline"),
        ("manual_tab", "手动精翻", "mdi-playlist-play"),
    ]

    basic_section = _section(
        "基础与 Emby 收藏轮询",
        "监听 Emby 收藏（❤️）影片并自动入队精翻；不改动 Emby 插件本体。",
        [
            _col(_switch("enabled", "启用插件", "开启收藏轮询与字幕精翻任务总开关"), md=6),
            _col(_switch("notify_enabled", "发送完成通知", "精翻入库或失败时通过 MoviePilot 通知渠道推送"), md=6),
            _col(
                _node(
                    "VSelect",
                    model="mediaservers",
                    label="Emby 服务器（留空使用全部 Emby）",
                    items=server_options,
                    multiple=True,
                    chips=True,
                    closableChips=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="poll_interval_min",
                    label="收藏轮询间隔（分钟）",
                    type="number",
                    hint="默认 3 分钟检查一次收藏列表",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="watch_users",
                    label="监听 Emby 账号（留空监听全部）",
                    placeholder="例如：user1,user2",
                    hint="多个账号用英文逗号分隔；留空监听该 Emby 下所有账号收藏",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="path_prefix_filter",
                    label="监听路径前缀过滤（留空全库生效）",
                    placeholder="例如：/media/movies",
                    hint="多个前缀用逗号分隔；仅匹配 Emby 路径以此开头的收藏影片",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(_switch("unfavorite_after_done", "精翻完成后自动取消收藏", "关闭则保留收藏并内部记录已处理，防止重复跑"), md=6),
            _col(_switch("add_sub_badge", "自动补打「中字」角标", "复用 JavOrganizer 样式与字体，优先基于 fanart 重绘无重叠"), md=6),
            _col(
                _switch(
                    "prefetch_audio",
                    "预抽音轨流水线（推荐）",
                    "队列 ≥2 部时提前抽取下一部 WAV，不增加 115 并发压力",
                ),
                md=6,
            ),
        ],
    )

    asr_labels = summary.get("asr_labels") or {}
    ready = "quad" in (summary.get("asr_modes") or [])
    availability = "多路环境已就绪" if ready else "尚未检测到多路环境，请检查 Worker 连接和安装"
    quiet_hint = ("低声补漏已就绪，耗时较长，可能误补短句" if "quiet" in (summary.get("asr_modes") or [])
                  else "使用低声补漏需更新 Worker 并安装 SenseVoice")
    review_hint = "自动复核已就绪" if summary.get("review_ready") else "尚未检测到复核模型，保留精翻底稿"
    if summary.get("dialogue_review_ready"):
        review_hint = "多路对白复核已就绪，已启用独立声学评分与低置信保护"
    elif summary.get("scene_review_ready"):
        review_hint = "整段对白自动复核已就绪，更新 Worker 可启用多路对白复核"
    elif summary.get("review_ready"):
        review_hint += "，请更新 Worker 以启用整段对白检查"
    worker_section = _section(
        "算力 Worker 与听写方案",
        "将抽取的 16kHz 音频发送至局域网算力机（如 Mac），依次完成听写与 LLM 精翻。",
        [
            _col(
                _node(
                    "VTextField",
                    model="worker_url",
                    label="字幕精翻 Worker 地址",
                    placeholder="http://192.168.x.x:8081",
                    hint="局域网 IP 自动直连绕过代理；离线时群晖自动排队等待上线",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VSelect",
                    model="asr_mode",
                    label="日语听写方案",
                    items=[{"title": label, "value": mode} for mode, label in asr_labels.items()],
                    hint=f"{availability}。{quiet_hint}。自动检测及其他语言使用原版 Whisper。",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VCombobox",
                    model="whisper_model",
                    label="Whisper 听写模型（预设或自定义模型 ID）",
                    items=[it["value"] for it in whisper_items],
                    hint="可选预设 small / large-v3-turbo / medium / large-v3，或直接输入任意 faster-whisper 模型名",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VSelect",
                    model="source_language",
                    label="音轨源语言",
                    items=lang_items,
                    hint="日文库推荐固定「日语」最准；混合影视库选「自动检测语言」",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="vad_threshold",
                    label="Whisper VAD 静音过滤阈值（0.0–0.9）",
                    type="number",
                    step="0.05",
                    hint="默认 0（推荐关闭，防止轻声/耳语台词被误切）；仅普通影视剧建议填 0.15–0.35",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _switch(
                    "audio_normalize",
                    "Whisper 动态增益归一化",
                    "仅增强 Whisper 主听，其他模型和局部复听都使用未增强原音。",
                ),
                md=6,
            ),
            _col(
                _switch(
                    "auto_review",
                    "日语低声补漏 · 自动复核（实验）",
                    f"{review_hint}。仅本地精翻并重新听写时生效。核对原声、问答、人称与否定。证据充分时可扩展短句时间或合并相邻两条，耗时增加，仍可能误改。",
                ),
                md=12,
            ),
            _col(
                _switch(
                    "enable_checkpoint",
                    "启用阶段断点缓存（推荐）",
                    "Worker 按分块与批次落盘，断电/休眠重启后自动续跑，完成后自动清理（保留 72 小时）",
                ),
                md=6,
            ),
            _col(
                _switch(
                    "keep_ja_srt",
                    "保留原文 .ja.srt 缓存（插件本地）",
                    "精翻完成后将原文听写稿保存到插件缓存目录（不污染 Emby 与 115），按下方天数自动清理，方便免听写重翻",
                ),
                md=6,
            ),
            _col(
                _switch(
                    "reuse_ja_srt",
                    "仅重翻中文（复用 .ja.srt 缓存）",
                    "优先复用当前方案缓存，原版 Whisper 也可读取影片同目录的 .ja.srt。命中后跳过所有听写，未命中则重新听写。",
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="ja_cache_days",
                    label=".ja.srt 缓存保留天数",
                    type="number",
                    hint="默认保留 30 天自动清理；填 0 表示永久保留",
                    persistentHint=True,
                ),
                md=6,
            ),
        ],
    )

    custom_llm_section = _section(
        "自定义翻译 API（可选）",
        "留空则使用算力端默认本地模型（如 Sakura-GalTransl-14B-v3.8）；填写后直接调用指定 OpenAI 兼容接口。",
        [
            _col(
                _node(
                    "VTextField",
                    model="translate_api_url",
                    label="自定义翻译 API 地址",
                    placeholder="http://192.168.x.x:11434/v1 或 https://api.deepseek.com/v1",
                    hint="兼容 Ollama / vLLM / Sakura / DeepSeek / OpenAI 等接口",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="translate_model",
                    label="自定义翻译模型名",
                    placeholder="例如：Sakura-GalTransl-14B-v3.8 / deepseek-chat / qwen2.5:14b",
                    hint="留空则使用 Worker 默认模型名",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="translate_api_key",
                    label="自定义翻译 API Key（可选）",
                    placeholder="局域网本地模型（如 Ollama / Sakura）可留空",
                    hint="明文方便核对，仅保存在本地 MoviePilot 数据库",
                    persistentHint=True,
                    autocomplete="off",
                    clearable=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="translate_proxy",
                    label="外部翻译 API 代理（可选）",
                    placeholder="例如：http://127.0.0.1:7890",
                    hint="仅访问外网 API（如 OpenAI / DeepSeek）时生效；局域网地址永远直连",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
        ],
    )

    translate_section = _section(
        "翻译策略与术语词典",
        "控制批次大小、双向滑动上下文窗口、失败重试及自动复用术语表与女优译名。",
        [
            _col(
                _node(
                    "VTextField",
                    model="batch_size",
                    label="每批翻译行数",
                    type="number",
                    hint="默认 18，显存小或易串行可调至 8–12",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="context_window",
                    label="双向滑动上下文行数",
                    type="number",
                    hint="同时参考前 N 句与后 N 句，默认 3（0 为关闭）",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="max_retries",
                    label="LLM 失败重试次数",
                    type="number",
                    hint="指数退避重试，默认 3 次",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(_switch("use_glossary", "启用术语表与词典（推荐）", "复用 JavOrganizer 词典，从 NFO 原始标题、简介及演员名单恢复日中姓名对照，仅向翻译模型提供台词命中的词条。"), md=6),
            _col(
                _node(
                    "VTextarea",
                    model="custom_glossary",
                    label="自定义补充术语表（可选）",
                    placeholder="每行一条，支持：\n日文原文=中文译文\n日文原文->中文译文 #备注",
                    rows=4,
                    hint="优先级高于内置词典；留空则仅使用自动词典",
                    persistentHint=True,
                ),
                md=12,
            ),
        ],
    )

    storage_section = _section(
        "115 回传与风控",
        "精翻完成后将 .chs.srt 回传至 115 与本地目录，内置上传间隔与 403 自动熔断保护。",
        [
            _col(
                _node(
                    "VTextField",
                    model="u115_storage_name",
                    label="115 存储名称",
                    placeholder="u115",
                    hint="对应 MoviePilot 存储配置中的 115 存储标识",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="cloud115_upload_delay",
                    label="115 文件上传间隔（秒）",
                    type="number",
                    step="0.5",
                    hint="参考 JavOrganizer 防风控策略，默认 1.0 秒（删旧后冷却 1.5 秒）",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="cloud115_retry_cooldown_min",
                    label="115 失败待补传自动重试间隔（分钟）",
                    type="number",
                    hint="遇 403 / 风控拦截自动熔断并入待补传队列；设 0 表示仅手动补传",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(_switch("backup_old_sub", "覆盖前备份旧字幕", "原目录已有同名 .chs.srt 时先备份为 .bak 再写入新字幕"), md=6),
        ],
    )

    path_move_section = _section(
        "路径映射与整目录迁移",
        "保持 Emby / MP 容器 / 115 网盘路径前缀一致；配置迁移目标目录后同步整目录搬迁 NFO/封面/剧照并刷新 Emby。",
        [
            _col(
                _node(
                    "VTextField",
                    model="emby_path_prefix",
                    label="Emby 路径前缀",
                    placeholder="/media",
                    hint="Emby 媒体库内看到的根目录前缀",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="local_path_prefix",
                    label="MP 容器本地路径前缀",
                    placeholder="/media",
                    hint="MoviePilot 容器内挂载的本地根目录前缀",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="cloud115_path_prefix",
                    label="115 网盘路径前缀",
                    placeholder="/media",
                    hint="115 网盘内对应的根目录前缀",
                    persistentHint=True,
                ),
                md=6,
            ),
            _col(
                _node(
                    "VTextField",
                    model="move_target_dir",
                    label="精翻后迁移目标目录（留空则原地入库不移动）",
                    placeholder="例如：/media/refined_subs",
                    hint="整目录迁移（视频 + .chs.srt + NFO + 封面 + extrafanart），不改变 pickcode",
                    persistentHint=True,
                    clearable=True,
                ),
                md=6,
            ),
        ],
    )

    manual_section = _section(
        "手动指定路径精翻（可选）",
        "无需在 Emby 点收藏，直接填入 MP 容器内的影片文件或文件夹路径即可入队精翻。",
        [
            _col(
                _node(
                    "VTextarea",
                    model="manual_paths",
                    label="媒体文件或目录路径（每行一个）",
                    placeholder="/media/movies/MovieA/MovieA.strm\n/media/movies/FolderB",
                    rows=4,
                    hint="支持 .strm 或常规视频文件/目录（最多递归 3 层，同目录有 .strm 时优先使用）",
                    persistentHint=True,
                ),
                md=12,
            ),
            _col(
                _switch("manual_run_once", "保存后立即将上述路径加入精翻队列", "触发一次后会自动复位关闭"),
                md=12,
            ),
        ],
    )

    tab_contents: Dict[str, List[Dict[str, Any]]] = {
        "basic_tab": [basic_section],
        "worker_tab": [worker_section, custom_llm_section],
        "translate_tab": [translate_section],
        "storage_tab": [storage_section, path_move_section],
        "manual_tab": [manual_section],
    }

    main_layout = _node(
        "VRow",
        align="start",
        content=[
            _node(
                "VCol",
                cols=12,
                md=3,
                content=[
                    _node(
                        "VCard",
                        variant="outlined",
                        rounded="lg",
                        **{"class": "pa-3"},
                        content=[
                            _node(
                                "div",
                                text="设置导航",
                                **{"class": "text-caption text-medium-emphasis font-weight-medium px-3 pb-2"},
                            ),
                            _node(
                                "VTabs",
                                model="_tabs",
                                direction="vertical",
                                color="primary",
                                density="comfortable",
                                hideSlider=True,
                                content=[
                                    _node(
                                        "VTab",
                                        value=val,
                                        prependIcon=icon,
                                        rounded="lg",
                                        text=title,
                                        style="letter-spacing: normal;",
                                        **{"class": "justify-start mb-1 text-none"},
                                    )
                                    for val, title, icon in nav_tabs
                                ],
                            ),
                        ],
                    )
                ],
            ),
            _node(
                "VCol",
                cols=12,
                md=9,
                content=[
                    _node(
                        "VWindow",
                        model="_tabs",
                        content=[
                            _node("VWindowItem", value=val, content=tab_contents[val])
                            for val, _, _ in nav_tabs
                        ],
                    )
                ],
            ),
        ],
    )

    return [
        {
            "component": "VForm",
            "content": [top_bar, main_layout],
        }
    ]


def _mode_text(mode, model):
    labels = {"quiet": "低声补漏（实验）", "quad": "四路", "triple": "三路", "gap": "保留原版", "dual": "双路 · 日语 Qwen",
              "moss": "双路 · MOSS", "qwen": "通用 Qwen"}
    if mode in ("qwen", "dual", "moss"):
        return labels[mode]
    return f"{labels.get(mode, 'Whisper')} · {model}"


def build_page(plugin: Any) -> List[dict]:
    """Build live status dashboard page for EmbySubRefiner."""
    health = plugin.ping_worker_quick()
    worker_ok = bool(health.get("ok"))
    worker_chip_text = "Worker 在线" if worker_ok else "Worker 离线（自动排队）"
    worker_chip_color = "success" if worker_ok else "warning"
    sakura_text = "Sakura 运行中" if health.get("sakura_running") else "Sakura 休眠（按需拉起）"

    queue_items: List[Dict[str, Any]] = plugin.get_queue_snapshot()
    history_items: List[Dict[str, Any]] = plugin.get_history_snapshot()
    pending_115: List[Dict[str, Any]] = (
        plugin.get_pending_115_snapshot() if hasattr(plugin, "get_pending_115_snapshot") else []
    )
    cur_job = plugin.get_current_job_snapshot()

    done_count = sum(1 for h in history_items if h.get("status") == "success")

    stat_cards = _node(
        "VRow",
        style="margin-bottom:12px;",
        content=[
            _col(
                _node(
                    "VCard",
                    variant="tonal",
                    content=[
                        _node(
                            "VCardText",
                            content=[
                                _node("div", text="算力节点状态", style=MUTED),
                                _node(
                                    "VChip",
                                    text=worker_chip_text,
                                    color=worker_chip_color,
                                    size="small",
                                    style="margin-top:6px;",
                                ),
                                _node("div", text=sakura_text, style=MUTED + "margin-top:4px;"),
                            ],
                        )
                    ],
                ),
                md=3,
            ),
            _col(
                _node(
                    "VCard",
                    variant="tonal",
                    content=[
                        _node(
                            "VCardText",
                            content=[
                                _node("div", text="当前听写方案", style=MUTED),
                                _node("div", text=_mode_text(plugin.asr_mode, plugin.whisper_model), style="font-size:20px;font-weight:700;margin-top:4px;"),
                            ],
                        )
                    ],
                ),
                md=3,
            ),
            _col(
                _node(
                    "VCard",
                    variant="tonal",
                    content=[
                        _node(
                            "VCardText",
                            content=[
                                _node("div", text="待精翻队列", style=MUTED),
                                _node("div", text=f"{len(queue_items)} 部", style="font-size:20px;font-weight:700;margin-top:4px;"),
                            ],
                        )
                    ],
                ),
                md=3,
            ),
            _col(
                _node(
                    "VCard",
                    variant="tonal",
                    content=[
                        _node(
                            "VCardText",
                            content=[
                                _node("div", text="累计完成", style=MUTED),
                                _node("div", text=f"{done_count} 部", style="font-size:20px;font-weight:700;margin-top:4px;"),
                            ],
                        )
                    ],
                ),
                md=3,
            ),
        ],
    )

    actions = _node(
        "div",
        style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px;",
        content=[
            _node(
                "VBtn",
                text="立即扫描 Emby 收藏",
                color="primary",
                variant="elevated",
                size="small",
                events={
                    "click": {
                        "api": "plugin/EmbySubRefiner/scan_now",
                        "method": "post",
                    }
                },
            ),
            _node(
                "VBtn",
                text="手动路径入队",
                color="success",
                variant="tonal",
                size="small",
                events={
                    "click": {
                        "api": "plugin/EmbySubRefiner/run_manual",
                        "method": "post",
                    }
                },
            ),
            _node(
                "VBtn",
                text="检测 Worker 连接",
                color="info",
                variant="tonal",
                size="small",
                events={
                    "click": {
                        "api": "plugin/EmbySubRefiner/ping_worker",
                        "method": "get",
                    }
                },
            ),
            _node(
                "VBtn",
                text=f"补传 115 失败文件 ({len(pending_115)})",
                color="warning",
                variant="tonal",
                size="small",
                events={
                    "click": {
                        "api": "plugin/EmbySubRefiner/retry_pending_115",
                        "method": "post",
                    }
                },
            ),
            _node(
                "VBtn",
                text="清空历史记录",
                color="secondary",
                variant="outlined",
                size="small",
                events={
                    "click": {
                        "api": "plugin/EmbySubRefiner/clear_history",
                        "method": "post",
                    }
                },
            ),
        ],
    )

    children: List[dict] = [stat_cards, actions]

    if pending_115:
        children.append(
            _node(
                "VAlert",
                type="warning",
                variant="tonal",
                style="margin-bottom:14px;",
                text=f"当前有 {len(pending_115)} 个 115 云端文件待补传（本地已生效不影响 Emby 播放），冷却结束后会自动低速补传，也可点击上方按钮手动触发。",
            )
        )

    if cur_job:
        prog = int(cur_job.get("progress") or 0)
        children.append(
            _node(
                "VCard",
                variant="outlined",
                style="margin-bottom:14px;border-color:rgba(59,130,246,0.45);",
                content=[
                    _node(
                        "VCardText",
                        content=[
                            _node(
                                "div",
                                text=f"正在处理：{cur_job.get('title') or cur_job.get('number') or '未知影片'}",
                                style="font-size:15px;font-weight:600;margin-bottom:6px;",
                            ),
                            _node(
                                "VProgressLinear",
                                modelValue=prog,
                                color="primary",
                                height=10,
                                rounded=True,
                                style="margin-bottom:6px;",
                            ),
                            _node(
                                "div",
                                text=f"{cur_job.get('stage') or '处理中'} · {prog}% · 方案 {_mode_text(cur_job.get('asr_mode'), cur_job.get('whisper_model') or plugin.whisper_model)}",
                                style=MUTED,
                            ),
                        ],
                    )
                ],
            )
        )

    if queue_items:
        q_rows = [
            _node(
                "tr",
                content=[
                    _node("td", text=str(q.get("title") or q.get("name") or "-")),
                    _node("td", text=str(q.get("user_name") or "-")),
                    _node("td", text=str(q.get("status") or "queued")),
                    _node("td", text=str(q.get("enqueued_at") or "-")),
                ],
            )
            for q in queue_items[:20]
        ]
        children.append(
            _node(
                "VCard",
                variant="outlined",
                style="margin-bottom:14px;",
                content=[
                    _node(
                        "VCardText",
                        content=[
                            _node("div", text=f"待处理队列（{len(queue_items)}）", style="font-size:15px;font-weight:600;margin-bottom:8px;"),
                            _node(
                                "VTable",
                                density="compact",
                                content=[
                                    _node(
                                        "thead",
                                        content=[
                                            _node(
                                                "tr",
                                                content=[
                                                    _node("th", text="影片"),
                                                    _node("th", text="收藏账号"),
                                                    _node("th", text="状态"),
                                                    _node("th", text="入队时间"),
                                                ],
                                            )
                                        ],
                                    ),
                                    _node("tbody", content=q_rows),
                                ],
                            ),
                        ],
                    )
                ],
            )
        )

    if history_items:
        h_rows = []
        for h in history_items[:30]:
            st = str(h.get("status") or "")
            color = STATUS_COLORS.get(st, "#8492a6")
            h_rows.append(
                _node(
                    "tr",
                    content=[
                        _node("td", text=str(h.get("title") or "-")),
                        _node("td", text="缓存重翻" if h.get("retranslated") else _mode_text(h.get("asr_mode"), h.get("whisper_model") or "-")),
                        _node("td", text=f"{h.get('segments', 0)} 条 " + review_text(h.get("review"))),
                        _node("td", text=f"{h.get('elapsed_sec', 0)}s"),
                        _node("td", text=str(h.get("dest_dir") or "原地入库")),
                        _node(
                            "td",
                            content=[
                                _node(
                                    "VChip",
                                    text="成功" if st == "success" else ("失败" if st == "failed" else st),
                                    size="x-small",
                                    color=color,
                                )
                            ],
                        ),
                    ],
                )
            )
        children.append(
            _node(
                "VCard",
                variant="outlined",
                content=[
                    _node(
                        "VCardText",
                        content=[
                            _node("div", text="最近精翻记录", style="font-size:15px;font-weight:600;margin-bottom:8px;"),
                            _node(
                                "VTable",
                                density="compact",
                                content=[
                                    _node(
                                        "thead",
                                        content=[
                                            _node(
                                                "tr",
                                                content=[
                                                    _node("th", text="影片"),
                                                    _node("th", text="模型"),
                                                    _node("th", text="字幕数"),
                                                    _node("th", text="总耗时"),
                                                    _node("th", text="最终目录"),
                                                    _node("th", text="结果"),
                                                ],
                                            )
                                        ],
                                    ),
                                    _node("tbody", content=h_rows),
                                ],
                            ),
                        ],
                    )
                ],
            )
        )
    else:
        children.append(
            _node(
                "VAlert",
                type="info",
                variant="tonal",
                text="暂无精翻记录。在 Emby 中对任意目标影片点 ❤️ 收藏即可自动进入队列。",
            )
        )

    return children


def review_text(result):
    if not result:
        return ""
    state = result.get("state")
    if state == "done":
        note = f"自动复核 {result['checked']} 处，修改 {result['changed']} 处，保留 {result['held']} 个提案的原句"
        if result.get("scene") == "done":
            return note + f"。其中整段对白补查 {result['scene_checked']} 处，修改 {result['scene_changed']} 处，合并 {result['merged']} 组"
        if result.get("scene") == "fallback":
            return note + "。整段检查未完成，已保留首轮复核结果"
        return note
    reason = {"custom_model": "自定义翻译服务", "external_llm": "本机模型被占用",
              "unavailable": "Worker 或模型未就绪"}.get(state, "复核未完成")
    return f"{reason}，保留精翻底稿"
