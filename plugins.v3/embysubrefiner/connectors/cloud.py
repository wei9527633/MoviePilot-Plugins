"""One-shot connector. Credentials via stdin, never command arguments or logs."""

import contextlib, hashlib, json, os, re, secrets, shutil, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import features
import flow115
import onestrm
import migration
from urllib.parse import urlsplit, quote


class Problem(Exception):
    pass


def require(ok, text):
    if not ok:
        raise Problem(text)


def session():
    import requests

    s = requests.Session()
    s.trust_env = False
    return s


def emby(q):
    host = q["host"].strip().rstrip("/")
    u = urlsplit(host)
    require(
        u.scheme in ("http", "https")
        and u.hostname
        and not (u.username or u.password or u.query or u.fragment),
        "请填写 Emby 服务地址",
    )
    import ipaddress

    if u.scheme == "http":
        try:
            private = ipaddress.ip_address(u.hostname).is_private
        except ValueError:
            private = u.hostname == "localhost" or u.hostname.endswith(".local")
        require(private, "远程 Emby 请用 HTTPS")
    if not host.endswith("/emby"):
        host += "/emby"
    key = q["emby"].strip()
    require(key, "请填写 Emby 访问令牌或 API Key")
    headers = {"X-Emby-Token": key}
    http = session()

    def get(route, params, stream=False):
        r = http.get(
            host + "/" + route,
            params=params,
            headers=headers,
            stream=stream,
            allow_redirects=False,
            timeout=(8, 60),
        )
        require(
            r.status_code == 200,
            "Emby 请求失败（%d）。请检查授权或改从 115 取片。" % r.status_code,
        )
        return r

    if q["op"] == "users":
        return features.accounts(get)
    if q["op"] == "favorites":
        return features.favorites(
            get, q["query"], features.parse_csv_or_lines(q["options"]["paths"]), host
        )
    if q["op"] in ("update", "validate", "verifyScan"):
        ref = q["ref"]
        require(host == ref["host"], "Emby 地址变更，请重新连接原服务器")
        uid = quote(ref["user"], safe="")
        fid = quote(ref["id"], safe="")
        require(
            uid and fid and uid not in (".", "..") and fid not in (".", ".."),
            "项目标识无效",
        )
        opts = q["options"]
        before = Path(ref["path"]).parent
        dest = q.get("moved")

        def request(method, route, body=None):
            r = http.request(
                method,
                host + "/" + route,
                json=body,
                headers=headers,
                allow_redirects=False,
                timeout=(8, 40),
            )
            require(
                r.status_code in (200, 202, 204),
                "Emby 更新未确认（%d）" % r.status_code,
            )

        if q["op"] == "verifyScan":
            return onestrm.verify(q, get, request)
        if not dest:
            current = get(f"Users/{uid}/Items/{fid}", {"Fields": "Path"}).json()
            require(
                current.get("Path", "").replace(chr(92), "/") == ref["path"],
                "Emby 文件已变更，停止更新",
            )
        if q["op"] == "validate":
            require(
                current.get("UserData", {}).get("IsFavorite") is True,
                "影片已取消收藏，自动同步已暂停",
            )
            return []
        if opts["refresh"] or dest:
            if dest:
                request(
                    "POST",
                    "Library/Media/Updated",
                    {
                        "Updates": [
                            dict(Path=str(before), UpdateType="Deleted"),
                            dict(Path=dest, UpdateType="Created"),
                        ]
                    },
                )
            else:
                request(
                    "POST",
                    f"Items/{fid}/Refresh?Recursive=false&MetadataRefreshMode=Default&ImageRefreshMode=Default&ReplaceAllMetadata=false&ReplaceAllImages=false",
                )
        if (
            opts["unstar"]
            and not dest
            and current.get("UserData", {}).get("IsFavorite")
        ):
            request("DELETE", f"Users/{uid}/FavoriteItems/{fid}")
        return []
    if q["op"] == "search":
        items = get(
            "Items",
            dict(
                Recursive="true",
                IncludeItemTypes="Movie,Episode,Video",
                SearchTerm=q["query"],
                Fields="Path,MediaSources,MediaStreams",
                Limit=50,
                SortBy="DateCreated",
                SortOrder="Descending",
            ),
        ).json()["Items"]
        hits = []
        for x in items:
            media = x.get("MediaSources") or []
            for m in media:
                tracks = [t for t in m.get("MediaStreams", []) if t["Type"] == "Audio"]
                aud = next(
                    (t for t in tracks if t.get("Language") in ("jpn", "ja")),
                    tracks[0] if tracks else None,
                )
                if not aud:
                    continue
                name = Path(x.get("Path") or "").stem
                if not name:
                    continue
                hits.append(
                    dict(
                        kind="Emby",
                        id=str(x["Id"]),
                        ms=str(m["Id"]),
                        title=x["Name"],
                        name=name,
                        seconds=int(x.get("RunTimeTicks", 0) // 10000000),
                        audio=aud["Index"],
                        host=host,
                    )
                )
        return hits
    x = q["item"]
    require(host == x["host"], "影片来自不同的 Emby 服务器")
    with get(
        "Audio/" + quote(x["id"], safe="") + "/stream.mp3",
        dict(
            MediaSourceId=x["ms"],
            AudioStreamIndex=x["audio"],
            AudioCodec="mp3",
            AudioSampleRate=16000,
            AudioChannels=1,
            MaxAudioChannels=1,
            AudioBitRate=96000,
            Static="false",
        ),
        True,
    ) as r:
        require(
            r.headers.get("content-type", "").lower().startswith("audio/"),
            "Emby 未返回音轨，已停止",
        )
        save(r, Path(q["dest"]), max(256 * 1024**2, (x["seconds"] + 60) * 32000))
    return []


def save(r, path, limit):
    n = 0
    with path.open("xb") as f:
        for block in r.iter_content(256 * 1024):
            n += len(block)
            require(n <= limit, "超过预计容量，已停止")
            if n % (32 * 1024 * 1024) < len(block):
                require(
                    shutil.disk_usage(path.parent).free > 1024**3, "剩余空间不足 1 GB"
                )
            f.write(block)
    require(n > 0, "没有下载到内容")
    return n


def cloud_client(q):
    from p115client import P115Client, P115OpenClient

    raw = q.get("cloud", "").strip()
    require(raw and "\n" not in raw and "\r" not in raw, "请在连接设置里填写 115 授权")
    if q.get("cookie"):
        require(
            all(k + "=" in raw for k in ["UID", "CID", "SEID"]),
            "Cookie 缺少 UID、CID 或 SEID",
        )
        client = P115Client(raw, console_qrcode=False)
    else:
        client = P115OpenClient(access_token=raw, console_qrcode=False)
    return flow115.Controlled(client, q["_gate"])


def records(resp):
    from p115client import normalize_attr

    require(resp.get("state") or resp.get("code") == 0, "115 授权失效或请求受限")
    rows = resp.get("data")
    if isinstance(rows, dict):
        rows = rows.get("list", rows.get("data"))
    require(isinstance(rows, list), "无法读取 115 返回的目录")
    return [normalize_attr(r, simple=True) for r in rows]


def search(c, term, exact=False):
    require(term.strip(), "请先输入片名或番号")
    response = c.fs_search(
        dict(search_value=term.strip(), aid=1, cid=0, type=4, limit=80, offset=0),
        timeout=18,
    )
    rows = records(response)
    if exact:
        data = response.get("data")
        count = response.get(
            "count", data.get("count") if isinstance(data, dict) else None
        )
        require(
            len(rows) < 80 and (count is None or int(count) == len(rows)),
            "115 搜索未完整返回，请手动确认影片",
        )
    return [
        dict(
            kind="115",
            id=str(v["id"]),
            ms=str(v["parent_id"]),
            title=v["name"],
            name=Path(v["name"]).stem,
            size=int(v["size"]),
            sha=v["sha1"].upper(),
        )
        for v in rows
        if not v["is_dir"] and v.get("sha1")
    ]


def listing(c, folder):
    items = {}
    total = None
    while True:
        offset = len(items)
        resp = c.fs_files(
            dict(cid=folder, cur=1, limit=500, offset=offset, show_dir=1), timeout=20
        )
        rows = records(resp)
        data = resp.get("data")
        count = resp.get("count", data.get("count") if isinstance(data, dict) else None)
        if count is not None:
            count = int(count)
            require(total is None or count == total, "分页时目录内容已变化，暂停回传")
            total = count
        for f in rows:
            require(str(f["parent_id"]) == str(folder), "115 返回目录不匹配")
            require(f["name"] not in items, "发现重名或重复分页，已停止")
            items[f["name"]] = f
        if total is not None:
            require(len(items) <= total, "115 目录计数不匹配，暂停回传")
            if len(items) == total:
                return items
            require(rows, "目录列表不完整，暂停回传")
        elif len(rows) < 500:
            return items
        else:
            require(len(items) < 5000, "115 未返回大目录总数，无法排除重名文件")


def locate(c, item):
    entries = listing(c, item["ms"])
    video = entries.get(item["title"])
    require(
        video
        and str(video["id"]) == item["id"]
        and video["sha1"].upper() == item["sha"]
        and int(video["size"]) == item["size"],
        "影片已变更或移动，请重新搜索",
    )
    return video, entries


def local_track(item, history=Path("/config/plugins/JavOrganizer/history.db")):
    """Return a verified open descriptor, even if qB unlinks the source during extraction."""
    import sqlite3, stat
    if not history.is_file() or not item.get("sha1") or not str(item.get("id", "")):
        return None
    try:
        with contextlib.closing(sqlite3.connect(history.as_uri() + "?mode=ro", uri=True)) as conn:
            candidates = conn.execute(
                "SELECT DISTINCT src_path FROM organize_history WHERE status='成功' "
                "AND entry_type IN ('qB整理','馒头升级') AND dest_path LIKE ? ORDER BY id DESC LIMIT 8",
                ("%/" + item["name"],),
            ).fetchall()
        for (name,) in candidates:
            path = Path(name)
            if (not path.is_absolute() or path.resolve() != path or not path.is_file()
                    or path.stat().st_size != int(item["size"])):
                continue
            with path.open("rb") as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode):
                    continue
                digest = hashlib.sha1()
                for chunk in iter(lambda: source.read(4 * 1024**2), b""):
                    digest.update(chunk)
                if (digest.hexdigest().upper() == item["sha1"].upper()
                        and os.fstat(source.fileno()).st_mtime_ns == before.st_mtime_ns):
                    return os.dup(source.fileno())
    except (OSError, sqlite3.Error, KeyError, ValueError):
        pass
    return None


def stream_track(c, item, out, ffmpeg, seconds=None, language="ja"):
    """Seekable loopback bridge. Neither cloud credentials nor signed URLs enter argv."""
    size = int(item["size"])
    require(size > 0 and Path(ffmpeg).is_file(), "缺少 FFmpeg 或远程文件大小")
    local_fd = local_track(item)
    try:
        return read_track(c, item, out, ffmpeg, seconds, language, local_fd)
    finally:
        if local_fd is not None:
            os.close(local_fd)


def read_track(c, item, out, ffmpeg, seconds, language, local_fd):
    import http.server, threading, subprocess, signal, re, wave, requests

    size = int(item["size"])
    if local_fd is None:
        agent = "SubtitleStudio/2.0"
        link = c.download_url(item["pickcode"], user_agent=agent, timeout=22)
        address = str(link)
        require(urlsplit(address).scheme in ("http", "https"), "无法获取 115 下载链接")
        headers = {"User-Agent": agent, "Accept-Encoding": "identity"}
        for k, v in getattr(link, "headers", {}).items():
            if k.lower() in ("user-agent", "cookie"):
                headers[k] = v
    route = "/" + secrets.token_urlsafe(32)
    stats = {"bytes": 0, "requests": 0, "local": local_fd is not None}
    gate = c.gate if isinstance(c, flow115.Controlled) else None

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.serve(False)

        def do_GET(self):
            self.serve(True)

        def serve(self, body):
            if self.path != route:
                return self.send_error(404)
            rg = self.headers.get("Range", "")
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", rg)
            if rg and not m:
                return self.send_error(416)
            a, b = (
                (int(m[1]), min(int(m[2] or size - 1), size - 1))
                if m
                else (0, size - 1)
            )
            if not 0 <= a <= b < size:
                return self.send_error(416)
            self.send_response(206 if rg else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(b - a + 1))
            if rg:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.end_headers()
            if not body:
                return
            if local_fd is not None:
                while a <= b:
                    chunk = os.pread(local_fd, min(256 * 1024, b - a + 1), a)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    a += len(chunk)
                return
            # Resume only at the first byte not yet forwarded to FFmpeg.
            with session() as http:
                for attempt in range(3):
                    if attempt:
                        time.sleep(2 ** (attempt - 1))
                    h = dict(headers)
                    if rg or a:
                        h["Range"] = f"bytes={a}-{b}"
                    if gate:
                        try:
                            gate.wait()
                        except flow115.Paused:
                            self.close_connection = True
                            return
                    stats["requests"] += 1
                    try:
                        with http.get(
                            address, headers=h, stream=True, timeout=(10, 18)
                        ) as r:
                            if gate:
                                gate.http(r)
                            if r.status_code in (408, 500, 502, 503, 504):
                                continue
                            if r.status_code == 206:
                                if (
                                    r.headers.get("Content-Range")
                                    != f"bytes {a}-{b}/{size}"
                                ):
                                    break
                            elif not (
                                a == 0 and b == size - 1 and r.status_code == 200
                            ):
                                break
                            if (
                                r.headers.get("Content-Encoding", "identity")
                                != "identity"
                            ):
                                break
                            for chunk in r.iter_content(128 * 1024):
                                if len(chunk) > b - a + 1:
                                    return
                                stats["bytes"] += len(chunk)
                                self.wfile.write(chunk)
                                a += len(chunk)
                                if a > b:
                                    return
                    except flow115.Paused:
                        self.close_connection = True
                        return
                    except requests.RequestException:
                        continue
                    except OSError:
                        return  # FFmpeg sought to another offset or quit
                self.close_connection = True

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, *a):
            pass

    with Server(("127.0.0.1", 0), Handler) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        target = f"http://127.0.0.1:{server.server_port}" + route
        # Inspect tracks without saving the media or exposing a signed URL to a process.
        probe = Path(ffmpeg).with_name("ffprobe")
        track = "0:a:0"
        duration = 0
        env = {"PATH": "/usr/bin:/bin", "NO_PROXY": "127.0.0.1"}
        if probe.is_file():
            check = subprocess.run(
                [
                    str(probe),
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "http,tcp",
                    "-rw_timeout",
                    "75000000",
                    "-select_streams",
                    "a",
                    "-show_entries",
                    "format=duration:stream=index,duration:stream_tags=language",
                    "-of",
                    "json",
                    target,
                ],
                env=env,
                capture_output=True,
                timeout=120,
            )
            if gate:
                gate.check()
            require(
                check.returncode == 0, "无法读取影片音轨信息，请检查授权或网络"
            )
            info = json.loads(check.stdout)
            tracks = info.get("streams", [])
            require(tracks, "影片没有可读取的音轨")
            preferred = next(
                (
                    x
                    for x in tracks
                    if x.get("tags", {}).get("language", "").lower()
                    in {
                        "ja": ("ja", "jpn"),
                        "en": ("en", "eng"),
                        "ko": ("ko", "kor"),
                    }.get(language, ())
                ),
                tracks[0],
            )
            track = "0:" + str(int(preferred["index"]))
            duration = float(
                preferred.get("duration") or info.get("format", {}).get("duration") or 0
            )
            if seconds:
                duration = min(duration, seconds)
            require(
                shutil.disk_usage(out.parent).free > duration * 64000 + 1024**3,
                "预计音轨及其副本会占满磁盘，已停止",
            )
        cmd = [
            ffmpeg,
            "-v",
            "error",
            "-xerror",
            "-nostdin",
            "-n",
            "-protocol_whitelist",
            "http,tcp",
            "-rw_timeout",
            "75000000",
            "-i",
            target,
            "-map",
            track,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
        ]
        if seconds:
            cmd += ["-t", str(seconds)]
        cmd += ["-f", "wav", str(out)]
        proc = None

        def stop(*_):
            if proc and proc.poll() is None:
                proc.terminate()
            raise SystemExit(1)

        prev = signal.signal(signal.SIGTERM, stop)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            while proc.poll() is None:
                time.sleep(0.4)
                if gate:
                    gate.check()
                require(
                    shutil.disk_usage(out.parent).free > 1024**3,
                    "可用磁盘空间不足，已停止取音",
                )
            if gate:
                gate.check()
            require(
                proc.returncode == 0,
                "取音失败。请检查授权、访问限制或音轨，未提交不完整文件。",
            )
        finally:
            signal.signal(signal.SIGTERM, prev)
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            server.shutdown()
    with wave.open(str(out)) as f:
        require(
            f.getparams()[:3] == (1, 2, 16000) and f.getnframes() > 0, "音频格式异常"
        )
        if duration:
            require(
                f.getnframes() / 16000 >= duration - max(1.0, duration * 0.001),
                "音轨短于预期，已停止提交，请检查网络或片源",
            )
    require(
        shutil.disk_usage(out.parent).free > out.stat().st_size + 512 * 1024**2,
        "空间不足，暂不提交音轨",
    )
    return stats


def pending_srt(directory, item):
    key = hashlib.sha256(
        json.dumps([item["ms"], item["id"], item["sha"]]).encode()
    ).hexdigest()
    return Path(directory) / ("delivery-" + key + ".json")


def save_stage(path, sid, target, old, up):
    def identity(row):
        return {k: row[k] for k in ("id", "size", "sha1")}

    record = dict(sid=sid, target=target, old=identity(old), up=identity(up))
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record))
    os.replace(temp, path)


def recover_stage(c, item, entries, src, ticket):
    """Resume only a recorded subtitle transaction, before moving the film."""
    data = json.loads(ticket.read_text())
    sid, old, up = data["sid"], data["old"], data["up"]
    target = item["name"] + ".chs.srt"
    body = src.read_bytes()
    require(
        re.fullmatch("[0-9a-f]{16}", sid)
        and target == data["target"]
        and b"-->" in body
        and 0 < len(body) <= 32 * 1024**2
        and int(up["size"]) == len(body)
        and up["sha1"].upper() == hashlib.sha1(body).hexdigest().upper()
        and str(up["id"]) != str(old["id"]),
        "中断的字幕交付与当前任务不符",
    )
    backup, stage = "backup-" + sid + ".srt", "upload-" + sid + ".srt"

    def matches(name, row):
        entry = entries.get(name)
        return (
            entry
            and not entry["is_dir"]
            and all(entry[k] == row[k] for k in ("id", "sha1", "size"))
        )

    if matches(target, old) and backup not in entries and matches(stage, up):
        # Original was restored by the last attempt. Keep it in place until
        # publish() verifies the stage again.
        return sid
    if matches(target, up) and stage not in entries and backup not in entries:
        require(
            all(str(r["id"]) != str(old["id"]) for r in entries.values()),
            "旧字幕编号已变更，停止恢复",
        )
        return None
    require(matches(backup, old), "旧字幕暂存记录不符，停止恢复")
    if target not in entries and matches(stage, up):
        c.fs_rename((old["id"], target), timeout=20)
        for delay in (1, 2, 4):
            time.sleep(delay)
            _, entries = locate(c, item)
            if matches(target, old) and backup not in entries and matches(stage, up):
                return sid
        raise Problem("旧字幕恢复未确认，暂停回传")
    require(matches(target, up) and stage not in entries, "中断后字幕已变更，停止恢复")
    return None


def discard_replaced_srt(c, item, src, ticket):
    """Only the old ID from the verified swap, before any move or scan."""
    data = json.loads(ticket.read_text())
    target, sid = data["target"], data["sid"]
    old, up = data["old"], data["up"]
    body = src.read_bytes()
    require(
        re.fullmatch("[0-9a-f]{16}", sid)
        and target == item["name"] + ".chs.srt"
        and b"-->" in body
        and 0 < len(body) <= 32 * 1024**2
        and len(body) == int(up["size"])
        and hashlib.sha1(body).hexdigest().upper() == up["sha1"].upper()
        and old["sha1"].upper() != up["sha1"].upper()
        and str(old["id"]) != str(up["id"]),
        "新旧字幕校验失败，保留旧字幕",
    )
    backup = "backup-" + sid + ".srt"

    def pending():
        _, entries = locate(c, item)

        def matches(name, row):
            record = entries.get(name)
            return (
                record
                and not record["is_dir"]
                and all(record[k] == row[k] for k in ("id", "size", "sha1"))
            )

        require(matches(target, up), "新版字幕已变更，暂停交付")
        if backup in entries:
            require(matches(backup, old), "旧字幕已变更，停止清理")
            return True
        require(
            all(str(row["id"]) != str(old["id"]) for row in entries.values()),
            "旧字幕已改名，暂停清理",
        )
        return False

    if pending():
        c.fs_delete(int(old["id"]), timeout=20)
        for delay in (1, 2, 4):
            time.sleep(delay)
            if not pending():
                break
        else:
            raise Problem("旧字幕删除未确认，未通知 OneStrm")
    ticket.unlink()


def publish(
    c,
    item,
    src,
    accessory=None,
    expected=None,
    temporary=None,
    ticket=None,
    resume=None,
):
    """Keep the original under a non-matching rollback name. Never delete cloud data."""
    _, items = locate(c, item)
    target = Path(item["title"]).stem + ".chs.srt"
    if accessory:
        stem = Path(item["title"]).stem
        require(
            accessory in (stem + ".nfo", stem + "-poster.jpg", stem + "-thumb.jpg"),
            "附件名不匹配",
        )
        target = accessory
    old = items.get(target)
    body = src.read_bytes()
    require(
        (accessory or b"-->" in body) and 0 < len(body) <= 32 * 1024**2,
        "待上传文件无效",
    )
    digest = hashlib.sha1(body).hexdigest().upper()
    if old:
        require(not old["is_dir"] and old.get("sha1"), "无法核对旧字幕，停止回传")
        if old["sha1"].upper() == digest and int(old["size"]) == len(body):
            return "云端已存在相同字幕，无需重复上传"
    if expected is not None:
        require(
            (old or {}).get("sha1", "").upper() == expected, "附件已有更新，停止覆盖"
        )
    sid = resume or secrets.token_hex(8)
    backup = "backup-" + sid + Path(target).suffix
    stage = "upload-" + sid + Path(target).suffix
    folder = item["ms"]
    require(backup not in items, "备份名冲突")
    if resume:
        record = json.loads(ticket.read_text())
        require(
            resume == record["sid"]
            and old
            and stage in items
            and all(
                items[name][key] == record[row][key]
                for name, row in ((target, "old"), (stage, "up"))
                for key in ("id", "size", "sha1")
            ),
            "恢复前字幕已变化",
        )
    else:
        require(stage not in items, "临时文件冲突")

    def poll(pred):
        for delay in (1, 2, 4):
            time.sleep(delay)
            _, now = locate(c, item)
            if pred(now):
                return now
        raise Problem("115 未确认变更，请检查目录后再试")

    def same(now, name, f):
        return all(now.get(name, {}).get(k) == f[k] for k in ("id", "size", "sha1"))

    # A timeout may mean the reply was lost after the upload succeeded.
    # Reconcile this exact random name before any retry. Never retry a move.
    now = items
    for attempt in range(2):
        if resume:
            break
        try:
            c.upload_file(file=str(src), pid=int(folder), filename=stage, timeout=60)
        except (flow115.Paused, flow115.LoginExpired):
            raise
        except Exception as exc:
            reason, transient = flow115.upload_failure(exc)
            for delay in (1, 2, 4):
                time.sleep(delay)
                _, now = locate(c, item)
                if stage in now:
                    break
            if stage not in now:
                unchanged = same(now, target, old) if old else target not in now
                if transient and not attempt and unchanged and backup not in now:
                    continue
                raise Problem(
                    f"115 上传未确认 · {target}（{reason}），未替换该文件"
                ) from None
        else:
            now = poll(
                lambda m: stage in m and m[stage].get("sha1", "").upper() == digest
            )
        break
    require(
        not now[stage].get("is_dir")
        and now[stage].get("sha1", "").upper() == digest
        and backup not in now,
        "115 暂存内容不符或备份名冲突，停止回传",
    )
    up = now[stage]
    require(
        int(up["size"]) == len(body) and (not old or up["id"] != old["id"]),
        "临时字幕校验失败",
    )
    require(
        same(now, target, old) if old else target not in now, "云端字幕已变化，停止覆盖"
    )
    if ticket is not None and old:
        save_stage(ticket, sid, target, old, up)
    try:
        if old:
            c.fs_rename((old["id"], backup), timeout=20)
            poll(lambda m: same(m, backup, old) and target not in m)
            time.sleep(0.5)  # At least 1.5s including the first verification poll.
        c.fs_rename((up["id"], target), timeout=20)
        now = poll(lambda m: same(m, target, up) and stage not in m)
        require(now[target]["sha1"].upper() == digest, "正式字幕哈希不一致")
    except flow115.Paused as exc:
        # No extra 115 calls during a circuit break. Keep the verified backup.
        raise Problem(str(exc) + "。请核对 " + target + " 和 " + backup) from None
    except Exception:
        if old:
            now = listing(c, folder)
            if target not in now and same(now, backup, old):
                c.fs_rename((old["id"], target), timeout=20)
                poll(lambda m: same(m, target, old))
        raise Problem("回传结果待核对，请检查 115 中的 " + target + " 和 " + backup)
    if temporary is not None and old:
        temporary.update(name=backup, id=str(old["id"]), sha1=old["sha1"].upper())
        return "已核验新字幕，正在核对旧字幕"
    return "已核验 " + target + ("，原件保留为 " + backup if old else "")


def ancestry(c, folder):
    response = c.fs_files(dict(cid=folder, cur=1, limit=1, offset=0), timeout=20)
    parts = response.get("path") or []
    require(parts and str(parts[-1]["cid"]) == str(folder), "无法核对 115 路径")
    require(
        all(
            "/" not in part["name"] and part["name"] not in (".", "..")
            for part in parts[1:]
        ),
        "目录名异常",
    )
    return Path("/").joinpath(*(part["name"] for part in parts[1:]))


def resolve(c, q):
    name = q["query"]
    require(name and Path(name).name == name, "Emby 缺少可匹配的文件名")
    ref = q.get("ref")
    opts = q.get("options", {})
    mapped = None
    if ref and opts.get("embyRoot") and opts.get("cloudRoot"):
        origin = Path(ref["path"])
        root = Path(opts["embyRoot"])
        cloud = Path(opts["cloudRoot"])
        if origin.is_relative_to(root) and cloud.is_absolute() and root.is_absolute():
            mapped = cloud / origin.parent.relative_to(root)
    if mapped:
        suggestions = search(c, name)
        guesses = {
            x["ms"] for x in suggestions if x["name"].casefold() == name.casefold()
        }
        folder = next(
            (i for i in sorted(guesses)[:4] if ancestry(c, i) == mapped), None
        )
        if not folder:
            folder = folder_id(c, str(mapped))
        matches = []
        for f in listing(c, folder).values():
            p = Path(f["name"])
            if (
                not f["is_dir"]
                and f.get("sha1")
                and p.suffix.lower() in features._MEDIA_VIDEO_EXTS | {".m4v", ".webm"}
                and p.stem.casefold() == name.casefold()
            ):
                matches.append(
                    dict(
                        kind="115",
                        id=str(f["id"]),
                        ms=folder,
                        title=p.name,
                        name=p.stem,
                        size=int(f["size"]),
                        sha=f["sha1"].upper(),
                    )
                )
    else:
        matches = [
            f for f in search(c, name, True) if f["name"].casefold() == name.casefold()
        ]
    require(len(matches) == 1, "115 未找到唯一同名影片，请手动确认")
    return matches


def folder_id(c, path, make=False):
    require(
        path.startswith("/") and ".." not in Path(path).parts, "请填写 115 绝对路径"
    )
    folder = "0"
    for name in Path(path).parts[1:]:
        entry = listing(c, folder).get(name)
        if not entry and make:
            c.fs_mkdir(name, pid=int(folder), timeout=20)
            entry = listing(c, folder).get(name)
        require(entry and entry["is_dir"], "115 路径不存在或不是目录")
        folder = str(entry["id"])
    return folder


def get_asset(c, entry, out):
    require(
        not entry["is_dir"] and 0 < int(entry["size"]) <= 32 * 1024**2, "附件过大或为空"
    )
    link = c.download_url(
        entry["pickcode"], user_agent="SubtitleStudio/2.0", timeout=20
    )
    headers = {"User-Agent": "SubtitleStudio/2.0"}
    headers.update(
        {
            k: v
            for k, v in getattr(link, "headers", {}).items()
            if k.lower() in ("cookie", "user-agent")
        }
    )
    if isinstance(c, flow115.Controlled):
        c.gate.wait()
    with (
        session() as http,
        http.get(str(link), headers=headers, stream=True, timeout=(10, 30)) as r,
    ):
        if isinstance(c, flow115.Controlled):
            c.gate.http(r)
        require(r.status_code == 200, "读取 115 附件失败")
        save(r, out, int(entry["size"]))
    require(
        hashlib.sha1(out.read_bytes()).hexdigest().upper() == entry["sha1"].upper(),
        "附件校验失败",
    )


def install_file(src, target):
    import uuid

    require(not target.is_symlink(), "目标不能是符号链接")
    if target.exists():
        require(target.is_file(), "目标不是文件")
        if (
            target.stat().st_size == src.stat().st_size
            and target.read_bytes() == src.read_bytes()
        ):
            return
        backup = target.with_name(target.name + "." + uuid.uuid4().hex + ".bak")
        shutil.copy2(target, backup)
    tmp = target.with_name(".studio-" + uuid.uuid4().hex)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def check_single_film(c, item, entries):
    """Allow the standard flat artwork folder only after checking its contents."""
    for name, entry in entries.items():
        if entry["is_dir"]:
            require(name.casefold() == "extrafanart", "只允许移动单片目录")
            art = listing(c, entry["id"])
            require(
                all(
                    not f["is_dir"]
                    and Path(n).suffix.lower() in {".jpg", ".jpeg", ".webp", ".png"}
                    for n, f in art.items()
                ),
                "extrafanart 包含其他文件或子目录，停止迁移",
            )
        elif Path(name).suffix.lower() in features._MEDIA_VIDEO_EXTS | {".strm"}:
            require(name == item["title"], "只允许移动单片目录")


def deliver(q):
    import tempfile

    opts, ref, item = q["options"], q["ref"], q["item"]
    require(
        item["kind"] == "115"
        and item["name"].casefold() == ref["name"].casefold()
        and item["name"] == Path(item["title"]).stem,
        "原片名称不符",
    )
    require(
        "/" not in item["title"]
        and ref["name"] == Path(ref["path"]).stem
        and ref["name"] not in ("", ".", ".."),
        "路径不合法",
    )
    use_scan = opts.get("oneStrm") is True
    if use_scan:
        require(opts["upload"] and not opts["mirror"], "OneStrm 模式只使用 115 回传。")
        onestrm.endpoint(q.get("hook", ""))
        scan_path = onestrm.expected(ref, opts)
    verify_mirror = bool(opts.get("mirror")) and bool(
        opts.get("unstar") and opts.get("moveTo", "").strip()
    )
    if verify_mirror:
        scan_path = onestrm.expected(ref, opts)
    require(use_scan and opts["upload"] and not opts["mirror"], "必须使用 OneStrm 交付")
    journal = Path(q["src"]).parent / "move.json"
    if journal.is_file():
        record = json.loads(journal.read_text())
        require(
            record["item"] == item
            and record["path"] == str(scan_path)
            and record["digest"]
            == hashlib.sha256(Path(q["src"]).read_bytes()).hexdigest(),
            "交付中断后项目发生变更",
        )
        c = cloud_client(q)
        if ancestry(c, item["ms"]) == scan_path:
            video, now = locate(c, item)
            require(
                now.get(item["name"] + ".chs.srt", {}).get("sha1", "").upper()
                == record["srt"],
                "已迁移目录的字幕核验不符",
            )
            return dict(
                scanPath=str(scan_path),
                scanProof=record["proof"],
                message="已恢复迁移回执",
            )
    emby(dict(q, op="validate"))
    local = features.safe_local(ref, opts) if opts["mirror"] else None
    c = cloud_client(q)
    _, entries = locate(c, item)
    expected = None
    if (
        opts.get("embyRoot")
        and opts.get("cloudRoot")
        and Path(ref["path"]).is_relative_to(opts["embyRoot"])
    ):
        expected = Path(opts["cloudRoot"]) / Path(ref["path"]).parent.relative_to(
            opts["embyRoot"]
        )
        require(ancestry(c, item["ms"]) == expected, "115 目录已变更，停止写入")
    stem = item["name"]
    target = opts["moveTo"].strip()
    # A repeat favorite can already be in the destination. Only accept an
    # exact match against both the mapped Emby path and current 115 ancestry.
    in_place = bool(target and use_scan and expected == scan_path)
    if in_place:
        check_single_film(c, item, entries)
        target = ""
    cleanup = bool(target) and migration.enabled(opts)
    if cleanup:
        migration.connection(q)
    if target:
        require(
            use_scan or (local and opts["upload"] and opts["mirror"]),
            "迁移需选择 OneStrm 或挂载目录。",
        )
        src = Path(ref["path"]).parent
        relative = src.relative_to(opts["embyRoot"])
        cloudroot = Path(opts["cloudRoot"])
        original = cloudroot / relative
        dest = Path(target) / src.name
        require(
            relative.parts
            and dest.is_absolute()
            and dest.is_relative_to(cloudroot)
            and ".." not in dest.parts
            and not dest.is_relative_to(original),
            "迁移范围不合法",
        )
        if local:
            dstlocal = Path(opts["localRoot"]) / dest.relative_to(cloudroot)
            require(
                not dstlocal.exists()
                and not dstlocal.is_symlink()
                and dstlocal.resolve().is_relative_to(
                    Path(opts["localRoot"]).resolve()
                ),
                "目标目录已存在或超出映射范围",
            )
        require(expected == original, "115 文件夹与映射不符")
        check_single_film(c, item, entries)
        if local:
            require(
                not any(
                    p.is_symlink()
                    or p.is_dir()
                    or (
                        p != local
                        and p.suffix.lower() in features._MEDIA_VIDEO_EXTS | {".strm"}
                    )
                    for p in local.parent.iterdir()
                ),
                "本地目录包含其他影片、链接或子目录",
            )
        parent = folder_id(c, str(original.parent)) if local else None
        new = folder_id(c, str(dest.parent), True)
        require(dest.name not in listing(c, new), "115 目标已存在，停止迁移")
    result = []
    # This also applies to a repeated favorite already in the final folder.
    discard_old = migration.enabled(opts)
    temporary = {} if discard_old else None
    ticket = pending_srt(q["_gate"].root, item) if discard_old else None
    if opts["upload"]:
        src = Path(q["src"])
        resume = None
        if ticket and ticket.exists():
            resume = recover_stage(c, item, entries, src, ticket)
            record = json.loads(ticket.read_text())
            if not resume:
                old = record["old"]
                temporary.update(
                    name="backup-" + record["sid"] + ".srt",
                    id=str(old["id"]),
                    sha1=old["sha1"].upper(),
                )
            # Keep the original digest for the final migration proof.
            entries = dict(entries, **{stem + ".chs.srt": record["old"]})
        if temporary:
            result.append("已核对上次交付的字幕")
        else:
            result.append(
                publish(c, item, src, temporary=temporary, ticket=ticket, resume=resume)
            )
        if temporary:
            discard_replaced_srt(c, item, src, ticket)
            result[-1] = "已校验新字幕并清除本次旧字幕"
            temporary.clear()
    if local:
        install_file(Path(q["src"]), local.with_suffix(".chs.srt"))
    expected_images = {}
    if opts["badge"]:
        with tempfile.TemporaryDirectory(dir=Path(q["src"]).parent) as tmp:
            album = Path(tmp) / "assets"
            album.mkdir()
            for suffix in (".nfo", "-poster.jpg", "-thumb.jpg", "-fanart.jpg"):
                name = stem + suffix
                if name in entries:
                    get_asset(c, entries[name], album / name)
                elif local:
                    side = local.with_name(local.stem + suffix)
                    if (
                        side.is_file()
                        and not side.is_symlink()
                        and side.stat().st_size <= 32 * 1024**2
                    ):
                        shutil.copyfile(side, album / name)
            nfo = album / (stem + ".nfo")
            meta = features.parse_nfo_metadata(nfo)
            changed = features.restamp_sub_badge(album, stem, meta)
            if features.ensure_nfo_sub_tag(nfo):
                changed.append(nfo)
            for file in changed:
                if (use_scan or verify_mirror) and file.suffix == ".jpg":
                    expected_images[file.name] = (
                        hashlib.sha1(file.read_bytes()).hexdigest().upper()
                    )
                if opts["upload"]:
                    publish(
                        c,
                        item,
                        file,
                        file.name,
                        entries.get(file.name, {}).get("sha1", "").upper(),
                    )
                if local:
                    install_file(
                        file, local.with_name(local.stem + file.name[len(stem) :])
                    )
            result.append("处理角标及 NFO " + str(len(changed)) + " 项")
    if target:
        if local:
            dstlocal.parent.mkdir(parents=True, exist_ok=True)
        require(
            (not local or not dstlocal.exists())
            and dest.name not in listing(c, new)
            and ancestry(c, item["ms"]) == original,
            "迁移前目录发生变化",
        )
        check_single_film(c, item, locate(c, item)[1])
        video, ready = locate(c, item)
        body = Path(q["src"]).read_bytes()
        sha = hashlib.sha1(body).hexdigest().upper()
        require(
            ready.get(stem + ".chs.srt", {}).get("sha1", "").upper() == sha
            and video.get("pickcode"),
            "迁移前未核实字幕和原片",
        )
        receipt = {"source": onestrm.source_id(video["pickcode"])}
        for name, expected_hash in expected_images.items():
            require(
                ready.get(name, {}).get("sha1", "").upper() == expected_hash,
                "角标图片已变更",
            )
        if opts["badge"]:
            for kind, suffix in onestrm.ART.items():
                if ready.get(stem + suffix, {}).get("sha1"):
                    receipt[kind] = ready[stem + suffix]["sha1"].upper()
        if cleanup:
            receipt["migration"] = migration.proof(
                c, item, ready, listing, entries, temporary
            )
        temp = journal.with_suffix(".tmp")
        temp.write_text(
            json.dumps(
                dict(
                    item=item,
                    path=str(scan_path),
                    proof=receipt,
                    srt=sha,
                    digest=hashlib.sha256(body).hexdigest(),
                )
            )
        )
        os.replace(temp, journal)
        c.fs_move(int(item["ms"]), pid=int(new), timeout=30)
        require(ancestry(c, item["ms"]) == dest, "迁移结果待核对，请检查 115")
        if local:
            try:
                require(not dstlocal.exists(), "同名本地目录冲突")
                local.parent.rename(dstlocal)
            except Exception:
                if original.name not in listing(c, parent):
                    c.fs_move(int(item["ms"]), pid=int(parent), timeout=30)
                raise Problem("本地目录迁移失败，请核对两端路径")
        q["moved"] = str(Path(opts["embyRoot"]) / dest.relative_to(cloudroot))
        result.append("已迁移目录")
    if use_scan or verify_mirror:
        require(
            ancestry(c, item["ms"]) == scan_path,
            "115 最终目录未核实，未发送 OneStrm 通知。",
        )
        video, verified = locate(c, item)
        proof = {}
        if video.get("pickcode"):
            proof["source"] = onestrm.source_id(video["pickcode"])
        for name, expected_hash in expected_images.items():
            require(
                verified.get(name, {}).get("sha1", "").upper() == expected_hash,
                "115 最终目录角标图片未核实。",
            )
        if opts["badge"]:
            for kind, suffix in onestrm.ART.items():
                asset = verified.get(stem + suffix)
                if asset and asset.get("sha1"):
                    proof[kind] = asset["sha1"].upper()
        digest = hashlib.sha1(Path(q["src"]).read_bytes()).hexdigest().upper()
        require(
            verified.get(stem + ".chs.srt", {}).get("sha1", "").upper() == digest,
            "115 最终目录字幕未核实。",
        )
        if cleanup:
            proof["migration"] = migration.proof(
                c, item, verified, listing, entries, temporary
            )
        if verify_mirror:
            emby(dict(q, op="update"))
        return dict(
            message=" · ".join(result), scanPath=str(scan_path), scanProof=proof
        )
    if opts["refresh"] or opts["unstar"] or target:
        emby(dict(q, op="update"))
        result.append("已更新 Emby")
    return dict(message=" · ".join(result) or "已同步")


def run(q):
    op = q["op"]
    if op == "context":
        return dict(meta=features.context(q))
    if op == "notifyScan":
        path = onestrm.expected(q["ref"], q["options"])
        require(str(path) == q["query"], "待通知的影片目录已变更。")
        return onestrm.notify(q["hook"], path, q["options"], session)
    if op == "verifyScan":
        if migration.enabled(q["options"]) and q.get("scanProof", {}).get("migration"):
            # Emby checks the new source, translated SRT and artwork before this callback.
            def complete():
                gate = flow115.Gate(Path("/config/embysubrefiner-v2"), q["options"])
                with gate.lock("write"):
                    gate.check()
                    client = cloud_client(dict(q, _gate=gate))
                    return migration.complete(q, client, sys.modules[__name__])

            return emby(dict(q, _complete=complete))
        return emby(q)
    if q["kind"] == "Emby":
        return {{"users": "users", "favorites": "favorites"}.get(op, "items"): emby(q)}
    gate = flow115.Gate(Path("/config/embysubrefiner-v2"), q.get("options") or {})
    gate.check()
    # Scope the lock to the whole replacement, including backup/verification.
    with (
        gate.lock("write") if op in ("publish", "deliver") else contextlib.nullcontext()
    ):
        gate.check()
        return drive(dict(q, _gate=gate))


def drive(q):
    op = q["op"]
    if op == "deliver":
        return deliver(q)
    c = cloud_client(q)
    if op == "resolve":
        return dict(items=resolve(c, q))
    if q["op"] == "search":
        return dict(items=search(c, q["query"]))
    if q["op"] == "publish":
        opts = q.get("options") or {}
        if opts.get("oneStrm"):
            onestrm.endpoint(q.get("hook", ""))
            parent = onestrm.folder(ancestry(c, q["item"]["ms"]), opts)
        message = publish(c, q["item"], Path(q["src"]))
        if opts.get("oneStrm"):
            require(
                ancestry(c, q["item"]["ms"]) == parent, "回传后目录有变化，暂停通知。"
            )
            try:
                message += (
                    " · " + onestrm.notify(q["hook"], parent, opts, session)["message"]
                )
            except onestrm.SyncError as e:
                raise Problem(
                    "115 已回传。" + str(e) + " 可在原目录重试，同内容会跳过上传。"
                ) from None
        return dict(message=message)
    require(q["op"] == "fetch", "未知操作")
    video, _ = locate(c, q["item"])
    stream_track(
        c,
        video,
        Path(q["dest"]),
        q["ffmpeg"],
        language=q["options"]["language"],
        seconds=q.get("seconds"),
    )
    return dict(items=[])


if __name__ == "__main__":
    with (
        open(os.devnull, "w") as sink,
        contextlib.redirect_stdout(sink),
        contextlib.redirect_stderr(sink),
    ):
        try:
            out = run(json.load(sys.stdin))
        except flow115.Paused as e:
            out = dict(error=str(e), pausedUntil=e.until)
        except flow115.LoginExpired:
            out = dict(expired=True)
        except (Problem, onestrm.SyncError) as e:
            out = dict(error=str(e))
        except Exception as e:
            out = dict(
                error="连接未完成，请检查授权、直链及网络（" + type(e).__name__ + "）"
            )
    print(json.dumps(out, ensure_ascii=False))
