"""Durable favorite snapshots, single-film pipeline, and sidecar review."""

from __future__ import annotations
import contextlib, fcntl, hashlib, io, json, os, re, shutil, sqlite3, subprocess, time, uuid, wave
from pathlib import Path
from urllib.parse import urlsplit
import requests
import ipaddress

HOME = Path("/config/embysubrefiner-v2")
CONNECT = Path(__file__).resolve().parent / "connectors" / "cloud.py"
STEPS = ["queued", "extract", "send", "infer", "deliver", "notify", "verify"]
LABELS = dict(
    queued="等待制作",
    extract="本地优先取音",
    send="发送音轨",
    infer="正在听写",
    deliver="回传 115",
    notify="通知 OneStrm",
    verify="核验片库",
    done="已完成",
    cancelled="已取消",
    archived="旧版记录",
)
MODES = {"ja": "studio_moss", "en": "whisper", "ko": "whisper", "auto": "whisper"}
DEFAULT = dict(
    language="ja",
    review=True,
    normalize=True,
    enabled=False,
    server="",
    users=[],
    worker_url="",
    paths="",
    interval=1,
    embyRoot="/媒体库",
    localRoot="/媒体库",
    cloudRoot="/媒体库",
    moveTo="",
    upload=False,
    badge=True,
    cleanupOld=False,
    unstar=False,
    delay=2,
    cooldown=30,
    batch=18,
    context=3,
    retries=3,
    keep=False,
    notify=True,
)


def delivery_display(record):
    """Keep historical favorite checks separate from the verified delivery."""
    if (
        record.get("step") == "done"
        and record.get("note") == "字幕已交付。无法确认收藏与原片一致，保留收藏。"
    ):
        detail = "交付时未能确认 Emby 收藏条目对应这部影片，已跳过自动取消收藏。"
        record["note"] = "字幕已同步至 Emby。"
        record["message"] = " · ".join(filter(None, (record.get("message"), detail)))


def options(cfg):
    c = {k: cfg.get(k, v) for k, v in DEFAULT.items()}
    for k, lo, hi in [
        ("interval", 1, 60),
        ("delay", 1, 30),
        ("cooldown", 10, 1440),
        ("batch", 1, 30),
        ("context", 0, 10),
        ("retries", 1, 5),
    ]:
        try:
            c[k] = max(lo, min(hi, int(c[k])))
        except (TypeError, ValueError):
            c[k] = DEFAULT[k]
    require(
        isinstance(c["users"], list)
        and all(isinstance(u, str) and u for u in c["users"]),
        "请选择有效的 Emby 账号",
    )
    require(c["language"] in MODES, "请选择原声语言")
    c.update(refresh=True, oneStrm=c["upload"], mirror=False)
    return c


class Hold(Exception):
    pass


class Later(Exception):
    pass


class Stop(Exception):
    pass


def require(ok, why):
    if not ok:
        raise Hold(why)


def atomic(p, data):
    tmp = p.with_name("." + uuid.uuid4().hex)
    try:
        tmp.write_text(data, encoding="utf-8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def exclusive(path):
    with path.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def identity(ref):
    return hashlib.sha256(
        json.dumps([ref["host"], ref["id"], ref["path"]]).encode()
    ).hexdigest()


def local(ref, opt):
    root = Path(opt["localRoot"])
    source = Path(ref["path"])
    base = Path(opt["embyRoot"])
    require(
        root.is_absolute()
        and len(root.parts) > 1
        and base.is_absolute()
        and len(base.parts) > 1
        and root.resolve() == root
        and source.is_relative_to(base)
        and ".." not in source.parts
        and source.stem == ref["name"]
        and source.suffix.lower() == ".strm",
        "影片路径超出媒体库或不是 STRM",
    )
    media = root / source.relative_to(base)
    require(media.resolve() == media, "影片路径含链接")
    return media


def sweep_audio(root, jobs, now):
    """Called under pipeline.lock. Unknown or resumable projects stay untouched."""
    marker = root / ".audio-sweep"
    if marker.exists() and now - marker.stat().st_mtime < 86400:
        return
    for row in jobs:
        uid = row["id"]
        if (row.get("step") not in ("done", "cancelled") or row.get("hold")
                or row.get("opt", {}).get("keep", True) or not re.fullmatch("[a-f0-9]{32}", uid)):
            continue
        for wav in (root / "replay" / (uid + ".wav"), root / "projects" / uid / "fetch.wav"):
            if (wav.is_file() and wav.resolve() == wav and wav.stat().st_mtime < now - 86400):
                wav.unlink(missing_ok=True)
    marker.touch()


class Store:
    def __init__(self, root=HOME):
        self.root = root
        root.mkdir(mode=0o700, exist_ok=True, parents=True)
        with self.db() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS snapshots(scope TEXT PRIMARY KEY,items TEXT NOT NULL);""")

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(self.root / "studio.sqlite", timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def one(self, uid):
        with self.db() as db:
            row = db.execute("SELECT data FROM jobs WHERE id=?", (uid,)).fetchone()
            require(row, "项目不存在")
            return json.loads(row[0])

    def all(self):
        with self.db() as db:
            return [
                json.loads(x[0])
                for x in db.execute("SELECT data FROM jobs ORDER BY rowid")
            ]

    def update(self, uid, **changes):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = json.loads(
                db.execute("SELECT data FROM jobs WHERE id=?", (uid,)).fetchone()[0]
            )
            if changes.get("step") == "deliver" and row.get("cancel"):
                raise InterruptedError()
            row.update(changes, updated=time.time())
            db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(row), uid))
            return row

    def cancel(self, uid):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            j = json.loads(
                db.execute("SELECT data FROM jobs WHERE id=?", (uid,)).fetchone()[0]
            )
            if j["step"] not in ("queued", "extract", "send", "infer"):
                return False
            j.update(cancel=True, hold=False, next=0)
            db.execute("UPDATE jobs SET data=? WHERE id=?", (json.dumps(j), uid))
            return True

    def scan(self, scope, refs, opt, explicit=""):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT items FROM snapshots WHERE scope=?", (scope,)
            ).fetchone()
            before = set(json.loads(previous[0])) if previous else None
            items = {identity(r): r for r in refs}
            if not explicit:
                db.execute(
                    "INSERT OR REPLACE INTO snapshots VALUES(?,?)",
                    (scope, json.dumps(list(items))),
                )
            occupied = {
                identity(j["ref"])
                for (data,) in db.execute("SELECT data FROM jobs")
                if (j := json.loads(data))["step"] in STEPS
            }
            count = 0
            for key, ref in items.items():
                if (
                    key in occupied
                    or (explicit and explicit != key)
                    or (not explicit and (before is None or key in before))
                ):
                    continue
                uid = uuid.uuid4().hex
                j = dict(
                    id=uid,
                    ref=ref,
                    opt=opt,
                    step="queued",
                    created=time.time(),
                    progress=0,
                    note="",
                    next=0,
                    attempts=0,
                )
                db.execute("INSERT INTO jobs VALUES(?,?)", (uid, json.dumps(j)))
                count += 1
            return count


def parse(text):
    rows = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip("\ufeff \n")):
        lines = block.splitlines()
        require(len(lines) >= 3 and lines[0].isdigit(), "字幕块不完整")
        marks = re.fullmatch(
            r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})\s+-->\s+(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})",
            lines[1],
        )
        require(marks, "字幕时间格式不正确")
        n = list(map(int, marks.groups()))
        a, b = [
            sum(k * v for k, v in zip(n[i : i + 4], [3600000, 60000, 1000, 1]))
            for i in (0, 4)
        ]
        value = " ".join(lines[2:]).strip()
        require(
            value and a < b and (not rows or rows[-1]["b"] <= a),
            "空字幕、时间倒置或重叠",
        )
        rows.append(dict(a=a, b=b, span=lines[1], text=value))
    return rows


def compare(ja, zh, old=""):
    source, translated = parse(ja), parse(zh)
    require(len(source) == len(translated) > 0, "两条字幕数量不一致")
    prior = []
    if old:
        try:
            prior = parse(old)
        except Hold:
            prior = []
    k = 0
    for i, (a, b) in enumerate(zip(source, translated)):
        require((a["a"], a["b"]) == (b["a"], b["b"]), "原文与译文时间不一致")
        while k < len(prior) and prior[k]["b"] <= a["a"]:
            k += 1
        m = k
        while m < len(prior) and prior[m]["a"] < a["b"]:
            m += 1
        prev = " ".join(x["text"] for x in prior[k:m])
        jp, t = a["text"], b["text"]
        flags = []
        if "听不清" in t or re.search("[ぁ-んァ-ヶ가-힣�]", t):
            flags.append("听辨")
        if ("部長" in jp and "社长" in t) or ("社長" in jp and "部长" in t):
            flags.append("职称")
        if re.search("やめて|ません|ないで|なくて|ダメ", jp) and not re.search(
            "别|要|没|不|停|住|禁止|够", t
        ):
            flags.append("否定")
        if ("俺のこと" in jp or "私のこと" in jp) and "你" in t and "我" not in t:
            flags.append("人称")
        if len(jp) >= 10 and len(t) <= 2 or len(t) > max(20, len(jp) * 3):
            flags.append("长度")
        if (
            i
            and translated[i - 1]["text"] == t
            and source[i - 1]["text"] != jp
            and len(t) > 4
        ):
            flags.append("重复")
        a.update(
            i=i + 1, zh=t, old=prev, changed=bool(prior) and t != prev, flags=flags
        )
    return source


def thumb(job):
    from PIL import Image, ImageOps

    if not job["ref"].get("path"):
        return b""
    folder = local(job["ref"], job["opt"]).parent
    paths = [folder]
    if job.get("scanPath"):
        opt = job["opt"]
        paths.insert(
            0,
            Path(opt["localRoot"])
            / Path(job["scanPath"]).relative_to(opt["cloudRoot"]),
        )
    for path in paths:
        if ".." in path.parts or path.resolve() != path:
            continue
        for suffix in (
            "-thumb.jpg",
            "-poster.jpg",
            "-fanart.jpg",
            "-thumb.webp",
            "-poster.png",
        ):
            img = path / (job["ref"]["name"] + suffix)
            try:
                if (
                    not img.is_file()
                    or img.is_symlink()
                    or img.stat().st_size > 32 * 1024**2
                ):
                    continue
                with Image.open(img) as im:
                    if im.width * im.height > 40000000:
                        continue
                    im.thumbnail((480, 300))
                    out = io.BytesIO()
                    ImageOps.exif_transpose(im).convert("RGB").save(
                        out, "JPEG", quality=70, optimize=True
                    )
                    if out.tell() < 150000:
                        return out.getvalue()
            except (ValueError, OSError, Image.DecompressionBombError):
                pass
    return b""


class Client:
    def __init__(self, root, config, login, token):
        self.root = root
        self.cfg = config
        self.login = login
        self.token = token
        self.session = requests.Session()
        self.session.trust_env = False

    def worker(self, path="health", method="GET", **kw):
        base = self.cfg["worker_url"].rstrip("/")
        u = urlsplit(base)
        require(
            u.scheme in ("http", "https")
            and u.hostname
            and not u.username
            and not u.password
            and not u.path
            and not u.query
            and not u.fragment,
            "请配置 Worker 地址",
        )
        if u.scheme == "http":
            try:
                private = ipaddress.ip_address(u.hostname).is_private
            except ValueError:
                private = u.hostname == "localhost" or u.hostname.endswith(".local")
            require(private, "请使用局域网 Worker 地址或 HTTPS")
        headers = kw.pop("headers", {})
        private = self.root / "private"
        config = private / "mac.json"
        paired = json.loads(config.read_text()) if config.is_file() else {}
        if paired.get("url") == base:
            from . import companion

            try:
                r = companion.send(paired, path, method, headers=headers, **kw)
            except companion.SetupError as exc:
                raise Hold(str(exc)) from None
        else:
            require(u.port != 18081 or not paired, "配对地址已变更，请重新配对 Mac")
            if path != "health":
                require((private / "worker.key").is_file(), "请在制作引擎中配对 Mac")
                headers["Authorization"] = (
                    "Bearer " + (private / "worker.key").read_text().strip()
                )
            r = self.session.request(
                method,
                base + "/" + path,
                headers=headers,
                timeout=(4, 45),
                allow_redirects=False,
                **kw,
            )
        if r.status_code == 413:
            raise Hold("音轨超过传输上限")
        if r.status_code in (401, 403):
            raise Hold("Worker 配对信息不一致")
        if r.status_code not in (200, 202):
            raise Later("Worker 暂时不可用，稍后继续")
        return r.json()

    def check(self, lang=None):
        h = self.worker()
        if h.get("protocol") != 2 or MODES[lang or self.cfg["language"]] not in h.get(
            "asr_modes", []
        ):
            raise Later("等待所选语言的引擎就绪")
        return h

    def call(self, op, **kw):
        opt = kw.pop("options", self.cfg)
        q = dict(op=op, options=opt, kind="115", **kw)
        if op in ("favorites", "users", "validate", "deliver", "verifyScan"):
            q["host"], q["emby"] = self.login(opt["server"])
            if op in ("favorites", "users", "validate", "verifyScan"):
                q["kind"] = "Emby"
        if op in ("resolve", "fetch", "deliver", "verifyScan"):
            q["cloud"] = self.token()
            require(q["cloud"], "请在 MoviePilot 更新 115 授权")
        if op in ("deliver", "notifyScan"):
            require(
                (self.root / "private/onestrm.url").is_file(),
                "请先在片库交付中保存 OneStrm 地址",
            )
            q["hook"] = (self.root / "private/onestrm.url").read_text().strip()
        if op == "fetch":
            q["ffmpeg"] = shutil.which("ffmpeg") or ""
        proc = subprocess.run(
            [self.root / "runtime/bin/python", "-IBW", "ignore", CONNECT],
            input=json.dumps(q).encode(),
            capture_output=True,
            timeout=5400 if op == "fetch" else 480,
        )
        if proc.returncode or not proc.stdout:
            raise Later("网盘组件异常，请核对运行环境")
        reply = json.loads(proc.stdout)
        if reply.get("expired"):
            raise Later("等待 MoviePilot 更新 115 授权")
        if reply.get("error"):
            msg = reply["error"][:180]
            if reply.get("pausedUntil") or any(
                x in msg
                for x in (
                    "连接",
                    "超时",
                    "等待",
                    "失败",
                    "未确认",
                    "未接收",
                    "暂停至",
                    "受限",
                )
            ):
                raise Later(msg)
            raise Hold(msg)
        return reply


class Pipeline:
    def __init__(self, store, client, stop, notify):
        self.store, self.client, self.stop, self.notify = store, client, stop, notify

    def tick(self):
        with exclusive(self.store.root / "pipeline.lock") as acquired:
            if not acquired:
                return
            jobs = self.store.all()
            with contextlib.suppress(OSError):
                sweep_audio(self.store.root, jobs, time.time())
            # Keep one film in the compute slot even when it is waiting for a retry.
            slot = next(
                (
                    x["id"]
                    for x in jobs
                    if x["step"] in ("extract", "send", "infer") and not x.get("hold")
                ),
                None,
            )
            for j in jobs:
                if (
                    slot
                    and j["step"] in ("queued", "extract", "send", "infer")
                    and slot != j["id"]
                    and not j.get("cancel")
                ):
                    continue
                if (
                    j["step"] not in STEPS
                    or j.get("hold")
                    or j.get("next", 0) > time.time()
                ):
                    continue
                if self.stop.is_set():
                    break
                self.advance(j)
                if j["step"] in ("extract", "send", "queued", "infer"):
                    break

    def advance(self, j):
        uid = j["id"]
        folder = self.store.root / "projects" / uid
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        audio = self.store.root / "replay"
        audio.mkdir(mode=0o700, exist_ok=True)
        wav = audio / (uid + ".wav")
        srt = folder / "chs.srt"
        opt, ref = j["opt"], j["ref"]
        endpoint = "jobs/" + uid
        w = self.client.worker

        def cloud(op, **kw):
            return self.client.call(op, options=opt, **kw)

        def patch(**kw):
            j.update(self.store.update(uid, **kw))

        def step(key, percent, note="", **kw):
            patch(
                step=key,
                progress=percent,
                next=0,
                attempts=0,
                note=note,
                stage="",
                **kw,
            )

        def check():
            if self.stop.is_set():
                raise Stop()
            if self.store.one(uid).get("cancel"):
                raise InterruptedError()

        def complete(msg, favorite_warning=""):
            step(
                "done",
                100,
                message=msg,
                finished=time.time(),
                note=("字幕已交付。" + favorite_warning) if favorite_warning else "",
            )
            if not opt["keep"]:
                wav.unlink(missing_ok=True)
            if opt["notify"]:
                self.notify(ref["name"], j["count"])

        try:
            check()
            media = local(ref, opt)
            if j["step"] in STEPS:
                require(
                    opt["users"] and ref["user"] in self.client.cfg["users"],
                    "收藏账号范围已变化，暂停交付",
                )
                for key in (
                    "paths",
                    "worker_url",
                    "server",
                    "embyRoot",
                    "localRoot",
                    "cloudRoot",
                    "moveTo",
                    "upload",
                    "cleanupOld",
                    "badge",
                    "unstar",
                ):
                    require(
                        opt[key] == self.client.cfg[key], "交付设置已变化，暂停处理"
                    )
            if j["step"] in ("queued", "extract", "send"):
                if self.client.check(opt["language"])["busy"]:
                    raise Later("等待 Mac 完成当前影片")
                if j["step"] == "queued":
                    cloud("validate", ref=ref)
                    items = cloud("resolve", query=ref["name"], ref=ref)["items"]
                    require(len(items) == 1, "115 匹配不唯一")
                    step("extract", 2, film=items[0], started=time.time())
                check()
                if j["step"] == "extract":
                    temp = folder / "fetch.wav"
                    if not wav.exists():
                        temp.unlink(missing_ok=True)
                        cloud("fetch", item=j["film"], dest=str(temp))
                        os.replace(temp, wav)
                    with wave.open(str(wav), "rb") as track:
                        require(track.getparams()[:3] == (1, 2, 16000), "音轨格式错误")
                        duration = track.getnframes() / 16000
                    require(
                        0.1 <= duration and wav.stat().st_size <= 4 * 1024**3,
                        "音轨为空或超出 Worker 限制",
                    )
                    h = hashlib.sha256()
                    with wav.open("rb") as f:
                        for b in iter(lambda: f.read(8 * 1024**2), b""):
                            h.update(b)
                    nfo = media.with_suffix(".nfo")
                    terms = (
                        cloud("context", nfo=str(nfo))["meta"].get("glossary", [])
                        if nfo.is_file() and not nfo.is_symlink()
                        else []
                    )
                    meta = dict(
                        asr_mode=MODES[opt["language"]],
                        source_language=opt["language"],
                        normalize=opt["normalize"],
                        review=opt["review"],
                        digest=h.hexdigest(),
                        size=wav.stat().st_size,
                        batch=opt["batch"],
                        context=opt["context"],
                        retries=opt["retries"],
                        glossary=terms,
                    )
                    step("send", 9, meta=meta, duration=duration)
                check()
                state = w(endpoint)
                if state["status"] == "receiving":
                    total = j["meta"]["size"]
                    require(
                        wav.is_file() and wav.stat().st_size == total,
                        "待提交音轨不完整",
                    )
                    offset = state["offset"]
                    require(0 <= offset <= total, "上传位置异常")
                    with wav.open("rb") as src:
                        src.seek(offset)
                        while offset < total:
                            check()
                            buf = src.read(8 * 1024**2)
                            r = w(
                                endpoint,
                                "PUT",
                                data=buf,
                                headers={
                                    "X-Offset": str(offset),
                                    "X-SHA256": hashlib.sha256(buf).hexdigest(),
                                },
                            )
                            require(
                                buf and r["offset"] == offset + len(buf),
                                "音频分块未确认",
                            )
                            offset = r["offset"]
                            patch(progress=9 + int(6 * offset / total))
                    w(endpoint + "/start", "POST", json=j["meta"])
                step("infer", 15)
            check()
            if j["step"] == "infer":
                r = w(endpoint)
                if r["status"] == "receiving":
                    step("send", 9)
                    return
                if r["status"] == "error" and (
                    j.get("redo") or j.get("engineRetries", 0) < opt["retries"]
                ):
                    if not j.get("redo") and not j.get("retryScheduled"):
                        patch(
                            retryScheduled=True,
                            next=time.time() + 30,
                            note="制作中断，稍后自动从断点恢复",
                        )
                        return
                    w(endpoint + "/retry", "POST", json=j["meta"])
                    patch(
                        redo=False,
                        retryScheduled=False,
                        engineRetries=j.get("engineRetries", 0) + 1,
                    )
                    return
                if r["status"] == "running":
                    patch(
                        progress=15 + int(0.70 * r.get("progress", 0)),
                        stage=r.get("stage", ""),
                        attempts=0,
                        note="",
                        next=0,
                    )
                    return
                require(
                    r["status"] == "done"
                    and r.get("job_id") == uid
                    and r.get("asr_mode") == j["meta"]["asr_mode"],
                    "制作中止，请检查 Mac 后重试",
                )
                rows = compare(r["jp_srt_text"], r["srt_text"])
                require(
                    rows[-1]["b"] <= j["duration"] * 1000 + 1000, "字幕超过音轨长度"
                )
                atomic(folder / "ja.srt", r["jp_srt_text"])
                atomic(srt, r["srt_text"])
                check()
                step(
                    "deliver",
                    86,
                    subtitleHash=hashlib.sha256(srt.read_bytes()).hexdigest(),
                    count=len(rows),
                    review=r.get("review", {}),
                    heard=r["asr_sec"],
                    translated=r["translate_sec"],
                )
                with contextlib.suppress(Exception):
                    w(endpoint + "/ack", "POST")
            check()
            if j["step"] in ("deliver", "notify", "verify"):
                require(
                    srt.is_file()
                    and hashlib.sha256(srt.read_bytes()).hexdigest()
                    == j["subtitleHash"],
                    "成品校验失败，未回传",
                )
            if j["step"] == "deliver":
                if not opt["upload"]:
                    return complete("已保存到插件项目")
                r = cloud("deliver", ref=ref, item=j["film"], src=str(srt))
                step("notify", 93, scanProof=r["scanProof"], scanPath=r["scanPath"])
            check()
            if j["step"] == "notify":
                cloud("notifyScan", query=j["scanPath"], ref=ref)
                step("verify", 96)
                patch(next=time.time() + 70, note="已通知 OneStrm，等待入库")
                return
            if j["step"] == "verify":
                r = cloud(
                    "verifyScan",
                    ref=ref,
                    item=j["film"],
                    query=j["scanPath"],
                    scanProof=j["scanProof"],
                    src=str(srt),
                )
                complete(r["message"], r.get("favoriteWarning", ""))
        except Stop:
            return
        except InterruptedError:
            if j["step"] in ("send", "infer"):
                try:
                    require(
                        opt["worker_url"] == self.client.cfg["worker_url"],
                        "请恢复原 Worker 地址后取消",
                    )
                    w(endpoint + "/cancel", "POST")
                except Exception:
                    patch(note="等待 Mac 确认取消", next=time.time() + 30)
                    return
            step("cancelled", 0, finished=time.time(), cancel=False)
            for p in (wav, folder / "fetch.wav"):
                p.unlink(missing_ok=True)
        except Hold as e:
            patch(hold=True, note=str(e))
        except Exception as exc:
            if j["step"] == "done":
                return
            n = j.get("attempts", 0) + 1
            offline = (
                isinstance(exc, requests.RequestException)
                or isinstance(exc, Later)
                and str(exc).startswith("等待")
            )
            delay = 60 if j["step"] == "verify" else min(300, 15 * 2 ** min(5, n - 1))
            note = (
                str(exc)
                if isinstance(exc, Later)
                else (
                    "Mac 暂未连接，自动等待"
                    if offline
                    else "请检查连接或运行环境 · " + type(exc).__name__
                )
            )
            patch(
                note=note,
                next=time.time() + delay,
                attempts=n,
                hold=n >= 10 and (not offline or j["step"] == "verify"),
            )
