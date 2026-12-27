"""OneStrm quick scans and independent Emby sidecar verification."""

import hashlib
import ipaddress
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urlsplit, parse_qs, quote


class SyncError(Exception):
    pass


def check(ok, message):
    if not ok:
        raise SyncError(message)


def endpoint(value):
    u = urlsplit(value.strip())
    check(
        u.hostname
        and u.scheme in ("http", "https")
        and not u.username
        and not u.password
        and not u.fragment
        and u.path.rstrip("/") == "/webhook/quick_scan",
        "请填写 OneStrm 第三方 Webhook 地址。",
    )
    if u.scheme == "http":
        try:
            private = ipaddress.ip_address(u.hostname).is_private
        except ValueError:
            private = u.hostname == "localhost" or u.hostname.endswith(".local")
        check(private, "远程 OneStrm 请使用 HTTPS。")
    query = parse_qs(u.query)
    check(
        set(query) == {"token"}
        and len(query["token"]) == 1
        and query["token"][0].strip(),
        "请使用含口令的 OneStrm 快速扫描地址，不要预填扫描目录。",
    )
    return u._replace(
        query="", fragment="", path="/webhook/quick_scan"
    ).geturl(), query["token"][0]


def folder(path, opts):
    p = PurePosixPath(path)
    root = PurePosixPath(opts["cloudRoot"])
    check(
        root.is_absolute()
        and root.parts[0] == "/"
        and len(root.parts) > 1
        and p.is_relative_to(root)
        and p != root
        and ".." not in p.parts
        and not re.search(r"[\\\x00-\x1f,]", str(p)),
        "只允许通知 115 根目录下的单部影片目录。",
    )
    return p


def expected(ref, opts):
    path = PurePosixPath(ref["path"])
    home = PurePosixPath(opts["embyRoot"])
    check(
        home.is_absolute() and path.is_relative_to(home) and ".." not in path.parts,
        "Emby 影片不在映射根目录内。",
    )
    src = PurePosixPath(opts["cloudRoot"]) / path.parent.relative_to(home)
    folder(src, opts)
    dest = (
        PurePosixPath(opts["moveTo"].strip()) / src.name
        if opts["moveTo"].strip()
        else src
    )
    return folder(dest, opts)


def notify(url, path, opts, session):
    parent = folder(path, opts)
    address, token = endpoint(url)
    try:
        with session() as http:
            response = http.post(
                address,
                params={"token": token},
                json={"paths": [str(parent)]},
                timeout=(6, 15),
                allow_redirects=False,
            )
            check(
                response.status_code in (200, 201, 202, 204),
                "OneStrm 未接收扫描请求（%d），请检查第三方 Webhook。"
                % response.status_code,
            )
            if response.status_code != 204:
                data = response.json()
                check(
                    isinstance(data, dict)
                    and data.get("success") not in (False, 0, "false")
                    and not data.get("error")
                    and data.get("code", 0) in (0, 200, 202, "0", "200", "202")
                    and str(data.get("status", "")).lower()
                    not in ("failed", "error", "fail", "false", "denied")
                    and any(
                        k in data
                        for k in ("success", "code", "status", "message", "msg")
                    ),
                    "OneStrm 未确认扫描任务。",
                )
    except SyncError:
        raise
    except Exception:
        raise SyncError("OneStrm 连接或响应异常，未确认扫描。") from None
    return {
        "message": "OneStrm 已收到目录扫描请求，等待同步。",
        "scanPath": str(parent),
    }


def normalized(text):
    rows = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").lstrip("\ufeff").strip()):
        lines = block.strip().splitlines()
        if lines and lines[0].isdigit():
            lines = lines[1:]
        check(len(lines) >= 2 and "-->" in lines[0], "字幕内容无法核对。")
        times = re.findall(r"(\d+):(\d+):(\d+)[,.](\d{3})", lines[0])
        check(len(times) == 2, "字幕时间码无法核对。")
        rows.append(
            (
                tuple(tuple(map(int, t)) for t in times),
                "".join("".join(lines[1:]).split()),
            )
        )
    check(rows, "没有可核对的字幕。")
    return rows


ART = {"Primary": "-poster.jpg", "Thumb": "-thumb.jpg"}


def source_id(code):
    return hashlib.sha256(str(code).strip().lower().encode()).hexdigest()


def matches_source(media, expected_id):
    if not expected_id:
        return True
    try:
        params = parse_qs(urlsplit(media.get("Path") or "").query)
    except ValueError:
        return False
    return any(
        source_id(v) == expected_id
        for k in ("pickcode", "pick_code", "pc")
        for v in params.get(k, [])
    )


def verify_art(get, fid, newpath, expected_hashes):
    required = [kind for kind in ART if kind in expected_hashes]
    if not required:
        return 0
    prefix = f"Items/{fid}/Images"
    images = get(prefix, {}).json()
    for kind in required:
        expected = newpath.with_name(newpath.stem + ART[kind])
        paths = [
            PurePosixPath((rec.get("Path") or "").replace(chr(92), "/"))
            for rec in images
            if rec.get("ImageType") == kind
        ]
        check(paths == [expected], "等待 Emby 识别最终目录中的海报和缩略图。")
        digest = hashlib.sha1()
        size = 0
        with get(f"{prefix}/{kind}", {}, True) as response:
            for chunk in response.iter_content(65536):
                size += len(chunk)
                check(size <= 32 * 1024**2, "Emby 图片过大，停止校验。")
                digest.update(chunk)
        check(
            size and digest.hexdigest().upper() == expected_hashes[kind].upper(),
            "Emby 图片与 115 不一致，请检查 OneStrm 图片下载范围及更新时覆盖。",
        )
    return len(required)


def refresh_item(request, fid):
    request(
        "POST",
        f"Items/{fid}/Refresh?Recursive=false&MetadataRefreshMode=Default&ImageRefreshMode=Default&ReplaceAllMetadata=false&ReplaceAllImages=false",
    )


def favorite_target(uid, ref, item, newpath, proof, get):
    """Resolve only this account's trigger or its verified successor."""
    source = proof.get("source")
    check(source, "缺少原片标识，保留收藏。")
    original, final = str(ref["id"]), str(item["Id"])
    ids = {original, final}
    check(
        all(re.fullmatch(r"[a-zA-Z0-9_-]+", key) for key in ids),
        "影片标识异常，保留收藏。",
    )
    query = dict(
        Ids=",".join(sorted(ids)),
        Fields="Path,MediaSources",
        EnableUserData="true",
        Recursive="true",
        Limit=2,
    )
    response = get(f"Users/{uid}/Items", query).json()
    rows = response.get("Items", [])
    current = {str(r["Id"]): r for r in rows}
    check(
        len(current) == len(rows) == response.get("TotalRecordCount")
        and current.keys() <= ids
        and final in current,
        "无法核对迁移前后的收藏，保留收藏。",
    )
    for key, row in current.items():
        expected = str(newpath) if key == final else ref["path"]
        check(
            row.get("Path", "").replace(chr(92), "/") == expected
            and isinstance(row.get("UserData", {}).get("IsFavorite"), bool),
            "账号或影片路径变化，保留收藏。",
        )
    # Prefer the original favorite when both entries still exist.
    selected = next(
        (
            key
            for key in (original, final)
            if key in current and current[key]["UserData"]["IsFavorite"]
        ),
        None,
    )
    if not selected:
        return None
    for key in {selected, final}:
        check(
            any(
                matches_source(ms, source)
                for ms in current[key].get("MediaSources") or []
            ),
            "无法确认收藏与原片一致，保留收藏。",
        )
    return selected


def finish_favorite(uid, ref, item, newpath, proof, get, request):
    """Only the optional favorite operation can fail without blocking delivery."""
    try:
        selected = favorite_target(uid, ref, item, newpath, proof, get)
    except SyncError as exc:
        return "", str(exc)
    except Exception:
        # Transport and malformed Emby responses must never authorize deletion.
        return "", "无法读取 Emby 收藏状态，未取消收藏。"
    if selected is None:
        return "触发账号已无此收藏", ""
    try:
        request("DELETE", f"Users/{uid}/FavoriteItems/{selected}")
    except Exception:
        # An ambiguous DELETE must not be replayed against a later favorite.
        return "", "Emby 未确认取消收藏的结果，请在 Emby 中核对。"
    return "已取消触发账号的收藏", ""


def refresh_parent(get, request, uid, path):
    # A path notification alone may not add a new movie to Emby.
    response = get(
        f"Users/{uid}/Items",
        dict(Recursive="true", Path=str(path), Fields="Path", Limit=2),
    ).json()
    rows = response.get("Items", [])
    if len(rows) != 1:
        return
    row = rows[0]
    fid = str(row.get("Id", ""))
    if (
        row.get("Type") == "Folder"
        and row.get("Path") == str(path)
        and re.fullmatch(r"[a-zA-Z0-9_-]+", fid)
    ):
        refresh_item(request, fid)


def verify(q, get, request):
    opts, ref = q["options"], q["ref"]
    dest = expected(ref, opts)
    check(str(dest) == q["query"], "待确认目录与当前设置不同，已停止。")
    newpath = (
        PurePosixPath(opts["embyRoot"])
        / dest.relative_to(opts["cloudRoot"])
        / PurePosixPath(ref["path"]).name
    )
    moved = str(newpath) != ref["path"]
    uid = quote(ref["user"], safe="")
    fid = quote(ref["id"], safe="")
    fields = "Path,MediaSources,MediaStreams"
    if moved:
        result = get(
            f"Users/{uid}/Items",
            dict(
                Recursive="true",
                Path=str(newpath),
                Fields=fields,
                EnableUserData="true",
                Limit=2,
            ),
        ).json()
        found = [
            x
            for x in result.get("Items", [])
            if x.get("Path", "").replace(chr(92), "/") == str(newpath)
        ]
        if not found and opts.get("refresh"):
            request(
                "POST",
                "Library/Media/Updated",
                {"Updates": [dict(Path=str(newpath.parent), UpdateType="Created")]},
            )
            if q.get("_complete"):
                refresh_parent(get, request, uid, newpath.parent.parent)
        check(len(found) == 1, "等待 Emby 识别迁移后的 STRM。")
        item = found[0]
        check(
            re.fullmatch(r"[a-zA-Z0-9_-]+", str(item.get("Id") or "")),
            "Emby 新影片编号异常。",
        )
        fid = quote(str(item["Id"]), safe="")
    else:
        item = get(f"Users/{uid}/Items/{fid}", {"Fields": fields}).json()
        check(
            item.get("Path", "").replace(chr(92), "/") == str(newpath),
            "Emby 影片路径已变更。",
        )
    original = normalized(Path(q["src"]).read_text(encoding="utf-8-sig"))
    proof = q.get("scanProof") or {}
    sources = [
        m
        for m in item.get("MediaSources") or []
        if matches_source(m, proof.get("source"))
    ]
    if proof.get("source") and not sources:
        if opts.get("refresh"):
            refresh_item(request, fid)
        raise SyncError(
            "STRM 尚未指向本次 115 原片，等待 OneStrm 生成或核对同名旧文件。"
        )
    for media in sources:
        mid = quote(str(media.get("Id", "")), safe="")
        if not mid or mid in (".", ".."):
            continue
        for track in media.get("MediaStreams") or []:
            if track.get("Type") != "Subtitle" or not track.get("IsExternal"):
                continue
            if str(track.get("Codec", "")).lower() not in ("srt", "subrip"):
                continue
            idx = track.get("Index")
            if not isinstance(idx, int) or idx < 0:
                continue
            path = track.get("Path") or ""
            if (
                path
                and PurePosixPath(path.replace(chr(92), "/")).name.casefold()
                != (ref["name"] + ".chs.srt").casefold()
            ):
                continue
            try:
                with get(
                    f"Videos/{fid}/{mid}/Subtitles/{idx}/Stream.srt", {}, True
                ) as r:
                    content = bytearray()
                    for chunk in r.iter_content(65536):
                        content.extend(chunk)
                        check(len(content) <= 16 * 1024**2, "Emby 字幕过大。")
                matches = normalized(content.decode("utf-8-sig")) == original
            except (UnicodeError, SyncError):
                continue
            if not matches:
                continue
            try:
                count = verify_art(get, fid, newpath, proof)
            except Exception:
                if opts.get("refresh"):
                    refresh_item(request, fid)
                raise
            result = [f"Emby 已核对 {len(original)} 条中文字幕"]
            if proof.get("source"):
                result.append("STRM 原片匹配")
            if count:
                result.append(f"{count} 张图片一致")
            elif opts.get("badge"):
                result.append("无可核对的角标图片")
            if moved:
                if q.get("_complete"):
                    result.append(q["_complete"]())
                # The old STRM may already have been removed. Refresh its directory
                # even when the stale Emby row cannot pass source verification.
                if q.get("_complete") and opts.get("refresh"):
                    old = PurePosixPath(ref["path"]).parent
                    request(
                        "POST",
                        "Library/Media/Updated",
                        {"Updates": [dict(Path=str(old), UpdateType="Deleted")]},
                    )
                    refresh_parent(get, request, uid, old.parent)
                result.append("已迁移")
            warning = ""
            if opts.get("unstar"):
                note, warning = finish_favorite(
                    uid, ref, item, newpath, proof, get, request
                )
                if note:
                    result.append(note)
            else:
                result.append("保留收藏")
            return dict(message=" · ".join(result), favoriteWarning=warning)
    if opts.get("refresh"):
        refresh_item(request, fid)
    raise SyncError("等待 Emby 读到本次字幕，未取消收藏。")
