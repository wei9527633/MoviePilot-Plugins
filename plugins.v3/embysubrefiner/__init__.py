"""MoviePilot v3. Favorite monitoring and delivery run on the NAS."""

import contextlib, hashlib, json, threading, time
from apscheduler.triggers.interval import IntervalTrigger
from app.plugins import _PluginBase
from app.helper.mediaserver import MediaServerHelper
from app.modules.filemanager.storages.u115 import U115Pan
from app.log import logger
from . import studio as st


class EmbySubRefiner(_PluginBase):
    plugin_name = "精翻字幕助手"
    plugin_desc = "收藏影片自动制作中文字幕，支持双语校对、115 直连与 OneStrm 交付。"
    plugin_icon = "https://raw.githubusercontent.com/wei9527633/MoviePilot-Plugins/main/icons/embysubrefiner-v2.png"
    plugin_version = "2.1.3"
    plugin_author = "wei9527633"
    author_url = "https://github.com/wei9527633/MoviePilot-Plugins"
    plugin_config_prefix = "embysubrefiner_"
    plugin_order = 16
    auth_level = 1

    def __init__(self):
        super().__init__()
        self.stop = threading.Event()
        self.cfg = st.options({})
        self.store = st.Store()
        self.problem = ""
        self.last = 0
        self.favorites = {}
        self.last_worker = 0
        self.health = {}

    def init_plugin(self, config=None):
        self.stop.set()
        self.stop = threading.Event()
        self.cfg = st.options(config or {})
        self.client = st.Client(st.HOME, self.cfg, self.login, self.token)
        self.engine = st.Pipeline(self.store, self.client, self.stop, self.finished)
        self.problem = ""
        self.last = self.last_worker = 0
        self.favorites = {}
        self.health = {}
        if self.get_state():
            self.tick()

    def get_state(self):
        return bool(self.cfg["enabled"] and self.cfg["users"] and self.cfg["server"])

    @staticmethod
    def get_command():
        return []

    @staticmethod
    def get_render_mode():
        return "vue", "ui"

    def get_form(self):
        return [
            dict(
                component="VAlert",
                props=dict(type="info", text="请使用精翻字幕的设置页选择 Emby 账号。"),
            )
        ], dict(st.DEFAULT)

    def get_page(self):
        return [
            dict(component="VAlert", props=dict(text="请刷新页面加载精翻字幕工作台。"))
        ]

    def get_service(self):
        if not self.get_state():
            return []
        return [
            dict(
                id="EmbySubRefinerStudio",
                name="精翻字幕 · 收藏及任务进度",
                trigger=IntervalTrigger(seconds=10),
                func=self.tick,
                kwargs={},
            )
        ]

    def stop_service(self):
        self.stop.set()

    def finished(self, title, count):
        with contextlib.suppress(Exception):
            from app.schemas.types import NotificationType

            self.post_message(
                mtype=NotificationType.MediaServer,
                title="精翻完成 · " + title,
                text=f"已核对 {count} 条中文字幕。",
            )

    def servers(self):
        return {
            k: v
            for k, v in (MediaServerHelper().get_services() or {}).items()
            if str(getattr(v, "type", "")).lower() == "emby"
        }

    def login(self, name):
        service = self.servers().get(name)
        st.require(service is not None, "请选择可用的 Emby 服务")
        inst = service.instance
        host = str(inst._host).rstrip("/")
        if "://" not in host:
            host = "http://" + host
        return host, str(inst._apikey)

    @staticmethod
    def token():
        return U115Pan().access_token

    def accounts(self, server: str = ""):
        servers = list(self.servers())
        chosen = server or self.cfg["server"] or next(iter(servers), "")
        users = []
        if chosen in servers:
            users = self.client.call("users", options=dict(self.cfg, server=chosen))[
                "users"
            ]
        return dict(servers=servers, users=users, server=chosen)

    def scan(self, stop):
        with st.exclusive(st.HOME / "scan.lock") as acquired:
            if not acquired or stop.is_set():
                return
            cfg = self.cfg
            try:
                found = {}
                for user in cfg["users"]:
                    refs = self.client.call("favorites", query=user)["favorites"]
                    allowed = []
                    for ref in refs:
                        try:
                            st.local(ref, cfg)
                        except st.Hold:
                            continue
                        allowed.append(ref)
                    if stop.is_set():
                        return
                    host, _ = self.login(cfg["server"])
                    scope = json.dumps([host, user, cfg["paths"], cfg["embyRoot"]])
                    self.store.scan(scope, allowed, cfg)
                    for r in allowed:
                        found.setdefault(st.identity(r), (r, scope))
                self.favorites = found
                self.problem = ""
                self.last = time.time()
            except Exception as e:
                self.problem = (
                    str(e)
                    if isinstance(e, (st.Later, st.Hold))
                    else "无法读取收藏 · " + type(e).__name__
                )
                logger.warning("精翻字幕 · 收藏查询未完成 (%s)" % type(e).__name__)

    def tick(self):
        if self.stop.is_set() or not self.get_state():
            return
        if time.time() - self.last >= self.cfg["interval"] * 60:
            threading.Thread(target=self.scan, args=(self.stop,), daemon=True).start()
        threading.Thread(target=self.engine.tick, daemon=True).start()

    def api_scan(self):
        if not self.get_state():
            return dict(error="请先开启收藏监听")
        self.last = 0
        self.tick()
        return dict(message="已安排检查收藏")

    def overview(self):
        if time.time() - self.last_worker > 8:
            try:
                self.health = self.client.check()
            except Exception:
                self.health = {}
            self.last_worker = time.time()
        jobs = []
        for j in reversed(self.store.all()):
            rec = {
                k: j[k]
                for k in (
                    "id",
                    "step",
                    "progress",
                    "created",
                    "started",
                    "finished",
                    "hold",
                    "next",
                    "note",
                    "stage",
                    "count",
                    "message",
                    "review",
                    "translated",
                    "heard",
                    "duration",
                    "cancel",
                    "imported",
                )
                if k in j
            }
            rec.update(
                title=j["ref"]["name"],
                label=st.LABELS[j["step"]],
                hasText=(st.HOME / "projects" / j["id"] / "chs.srt").is_file(),
            )
            rec["language"] = j["opt"]["language"]
            if j["step"] == "archived":
                rec["label"] = {
                    "success": "旧版完成",
                    "partial": "旧版部分完成",
                    "failed": "旧版失败",
                }.get(j.get("legacy"), "旧版记录")
            if j["step"] == "infer":
                rec["label"] = (
                    "MOSS" if rec["language"] == "ja" else "Whisper"
                ) + " 听写"
            st.delivery_display(rec)
            jobs.append(rec)
        return dict(
            version=self.plugin_version,
            enabled=self.get_state(),
            problem=self.problem,
            last=self.last,
            jobs=jobs,
            online=bool(self.health),
            engineVersion=self.health.get("engine_version", ""),
            busy=self.health.get("busy", False),
            accounts=len(self.cfg["users"]),
            favorites=[
                dict(key=k, title=r["name"]) for k, (r, _) in self.favorites.items()
            ],
        )

    def picture(self, uid: str):
        from fastapi import Response

        try:
            raw = st.thumb(self.store.one(uid))
        except Exception:
            raw = b""
        return Response(
            raw,
            status_code=200 if raw else 204,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=180"},
        )

    def action(self, uid: str, action: str):
        if not self.get_state():
            return dict(error="监听已关闭")
        if action == "enqueue":
            if uid not in self.favorites:
                return dict(error="收藏已变化，请重新扫描")
            ref, scope = self.favorites[uid]
            n = self.store.scan(scope, [ref], self.cfg, uid)
            if not n:
                return dict(error="此片已在队列")
        else:
            j = self.store.one(uid)
            if j["step"] not in st.STEPS:
                return dict(error="任务已结束")
            if action == "cancel" and j["step"] in (
                "queued",
                "extract",
                "send",
                "infer",
            ):
                if not self.store.cancel(uid):
                    return dict(error="任务已开始交付，取消未执行")
            elif action == "retry" and (j.get("hold") or j.get("next", 0) > 0):
                self.store.update(
                    uid, hold=False, attempts=0, next=0, redo=True, note=""
                )
            else:
                return dict(error="当前步骤不允许该操作")
        self.tick()
        return dict(message="操作已提交")

    def review(self, uid: str):
        j = self.store.one(uid)
        folder = st.HOME / "projects" / j["id"]

        def read(name):
            p = folder / name
            return p.read_text(encoding="utf-8-sig") if p.is_file() else ""

        zh = read("chs.srt")
        if not zh:
            return dict(error="暂无双语字幕")
        older = read("before.srt")
        if not older:
            for prev in reversed(self.store.all()):
                if (
                    prev["id"] == uid
                    or prev["ref"]["name"] != j["ref"]["name"]
                    or prev["created"] >= j["created"]
                ):
                    continue
                prior = folder.parent / prev["id"] / "chs.srt"
                if prior.is_file():
                    older = prior.read_text()
                    break
        try:
            rows = st.compare(
                read("ja.srt"),
                read("draft.srt") or zh,
                zh if read("draft.srt") else older,
            )
        except st.Hold as e:
            return dict(error=str(e))
        return dict(
            rows=rows,
            language=j["opt"]["language"],
            title=j["ref"]["name"],
            draft=bool(read("draft.srt")),
            revision=hashlib.sha256((read("draft.srt") or zh).encode()).hexdigest(),
        )

    def edit(self, body: dict):
        uid = body.get("id", "")
        j = self.store.one(uid)
        if j["step"] != "done":
            return dict(error="请等待任务完成")
        folder = st.HOME / "projects" / uid
        with st.exclusive(folder / "edit.lock") as ok:
            if not ok:
                return dict(error="正在保存")
            data = self.review(uid)
            if data.get("revision") != body.get("revision"):
                return dict(error="版本已更新，请刷新后重试")
            rows = data["rows"]
            for key, value in body["changes"].items():
                i = int(key) - 1
                if (
                    i < 0
                    or i >= len(rows)
                    or not isinstance(value, str)
                    or not 0 < len(value.strip()) <= 500
                    or "\n" in value
                    or "\r" in value
                ):
                    return dict(error="请填写有效的单行字幕")
                rows[i]["zh"] = value.strip()
            text = "\n\n".join(f"{r['i']}\n{r['span']}\n{r['zh']}" for r in rows) + "\n"
            st.atomic(folder / "draft.srt", text)
        return dict(message="草稿已保存，片库字幕保持原样")

    def setup(self, body: dict):
        from . import companion
        from .connectors import onestrm

        op = body.get("action")
        try:
            if op in ("check", "prepare"):
                result = companion.status(st.HOME, op == "prepare")
                if result["runtime"] != "working":
                    result["cloud"] = False
                    with contextlib.suppress(Exception):
                        result["cloud"] = bool(self.token())
                return result
            if op not in ("hook", "pair") or not isinstance(body.get("value"), str):
                return dict(error="请输入有效内容。")
            with st.exclusive(st.HOME / "pipeline.lock") as ok:
                if not ok or any(j["step"] in st.STEPS for j in self.store.all()):
                    return dict(error="请先完成或取消队列中的任务，再更换连接。")
                value = body["value"].strip()
                if op == "pair":
                    url = companion.pair(st.HOME, value)
                    self.last_worker = 0
                    return dict(
                        paired=url, message="配对成功，请保存设置以使用该 Mac。"
                    )
                try:
                    onestrm.endpoint(value)
                    if len(value) > 2048 or any(ord(c) < 32 for c in value):
                        raise ValueError()
                except Exception:
                    return dict(
                        error="请输入含 token 的 OneStrm 快速扫描地址，不要填写目录。"
                    )
                companion.secret(st.HOME, "onestrm.url", value)
                return dict(hook=True, message="已保存 OneStrm 地址。")
        except companion.SetupError as exc:
            return dict(error=str(exc))
        except Exception:
            return dict(error="连接失败，请检查局域网、防火墙及插件数据目录权限。")

    def get_api(self):
        from fastapi import Depends
        from app.api.dependencies.auth import get_current_active_superuser

        return [
            dict(
                path="/" + name,
                endpoint=func,
                methods=[method],
                auth="bear",
                dependencies=[Depends(get_current_active_superuser)]
                if name == "setup"
                else [],
                summary=title,
                description=title,
            )
            for name, func, method, title in (
                ("setup", self.setup, "POST", "配对 Mac 与初始化网盘组件"),
                ("overview", self.overview, "GET", "进度、队列与历史"),
                ("accounts", self.accounts, "GET", "Emby 账号"),
                ("picture", self.picture, "GET", "任务缩略图"),
                ("review", self.review, "GET", "双语校对"),
                ("scan", self.api_scan, "POST", "立即检查收藏"),
                ("action", self.action, "POST", "任务操作"),
                ("edit", self.edit, "POST", "保存校对稿"),
            )
        ]
