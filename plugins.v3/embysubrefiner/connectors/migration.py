"""Verified OneStrm cleanup following a successful single-folder move."""

import hashlib
import json
from pathlib import Path, PurePosixPath
import re

import onestrm, nas_files

check = onestrm.check

IMAGES = {
    ".jpeg",
    ".jpg",
    ".png",
    ".gif",
    ".bmp",
    ".exif",
    ".heic",
    ".heif",
    ".raw",
    ".svg",
    ".tif",
    ".tiff",
    ".webp",
}


def enabled(options):
    return bool(
        options.get("cleanupOld")
        and options.get("oneStrm")
        and options.get("moveTo", "").strip()
        and options.get("upload")
        and not options.get("mirror")
    )


def connection(q):
    # MoviePilot and OneStrm share the same NAS volume. No SSH / user login file.
    root = Path(q["options"]["localRoot"])
    check(
        root.is_absolute()
        and len(root.parts) > 1
        and root.resolve() == root
        and root.is_dir(),
        "MoviePilot 媒体库未挂载或存在链接",
    )
    return root


def remote(q, plan):
    try:
        return nas_files.clean(connection(q), plan)
    except nas_files.Hold as exc:
        raise onestrm.SyncError(str(exc)) from None
    except OSError:
        raise onestrm.SyncError("群晖文件核验未通过，请检查媒体库权限") from None


def manifest(client, entries, stem, listing):
    files, images = {}, []

    def add(path, row):
        sha = row.get("sha1", "").upper()
        check(
            not row["is_dir"]
            and re.fullmatch(r"[A-F0-9]{40}", sha)
            and ".." not in PurePosixPath(path).parts
            and not path.startswith("/"),
            "115 附件标识异常",
        )
        files[path] = sha
        if PurePosixPath(path).suffix.lower() in IMAGES:
            images.append(path)

    for name, row in entries.items():
        check(PurePosixPath(name).name == name, "附件名异常")
        if row["is_dir"]:
            check(name == "extrafanart", "包含未核验的子目录")
            for filename, image in listing(client, row["id"]).items():
                check(
                    PurePosixPath(filename).name == filename
                    and PurePosixPath(filename).suffix.lower() in IMAGES,
                    "剧照目录异常",
                )
                add(name + "/" + filename, image)
        elif (
            name in (stem + ".nfo", stem + ".chs.srt")
            or PurePosixPath(name).suffix.lower() in IMAGES
        ):
            if not re.fullmatch(r"backup-[a-f0-9]{16}\.[a-z]+", name):
                add(name, row)
    return files, sorted(images)


def proof(client, item, entries, listing, original, temporary):
    files, images = manifest(client, entries, item["name"], listing)
    prior = {name: original[name]["sha1"].upper() for name in files if name in original}
    # A replaced poster or NFO must still have an identical original in 115.
    for name, old in prior.items():
        if name != item["name"] + ".chs.srt" and old != files[name]:
            check(
                any(x.get("sha1", "").upper() == old for x in entries.values()),
                "未找到原版图片或 NFO，暂停清理",
            )
    return json.dumps(
        dict(files=files, images=images, prior=prior, temporary=temporary),
        ensure_ascii=False,
    )


def complete(q, client, drive):
    opts, ref, item, stored = q["options"], q["ref"], q["item"], q["scanProof"]
    check(
        enabled(opts)
        and item["kind"] == "115"
        and stored.get("source")
        and stored.get("migration"),
        "缺少本次迁移的核验信息",
    )
    dest = onestrm.expected(ref, opts)
    root = PurePosixPath(opts["cloudRoot"])
    path = PurePosixPath(ref["path"])
    stem = item["name"]
    check(
        path.name == stem + ".strm"
        and ref["name"] == stem
        and str(dest) == q["query"]
        and drive.ancestry(client, item["ms"]) == dest,
        "待核对的原片路径已变更",
    )
    old = onestrm.folder(root / path.parent.relative_to(opts["embyRoot"]), opts)
    check(old != dest and old.name == dest.name, "迁移路径不一致")
    video, entries = drive.locate(client, item)
    check(
        video.get("pickcode")
        and onestrm.source_id(video["pickcode"]) == stored["source"],
        "原片标识不一致",
    )
    drive.check_single_film(client, item, entries)
    details = json.loads(stored["migration"])
    files, images = manifest(client, entries, stem, drive.listing)
    check(stem + ".nfo" in files and images, "缺少 NFO 或图片，保留旧目录")
    check(
        files == details["files"]
        and images == details["images"]
        and files.get(stem + ".chs.srt")
        == hashlib.sha1(Path(q["src"]).read_bytes()).hexdigest().upper(),
        "115 附件或本机字幕已经变更",
    )
    temporary = details["temporary"]

    def safe_to_discard(current):
        if not temporary:
            return False
        name = temporary["name"]
        check(
            re.fullmatch(r"backup-[a-f0-9]{16}\.(?:rollback|srt)", name)
            and temporary["sha1"] == details["prior"].get(stem + ".chs.srt"),
            "旧字幕临时文件标识不匹配",
        )
        if name not in current:
            check(
                all(str(r["id"]) != temporary["id"] for r in current.values()),
                "旧字幕已改名，暂停清理",
            )
            return False
        row = current[name]
        check(
            not row["is_dir"]
            and str(row["id"]) == temporary["id"]
            and row["sha1"].upper() == temporary["sha1"]
            and str(row["id"]) != str(current[stem + ".chs.srt"]["id"]),
            "临时字幕已变化，暂停清理",
        )
        return True

    safe_to_discard(entries)
    download = temporary if temporary and temporary["name"].endswith(".srt") else None
    note = remote(
        q,
        dict(
            stem=stem,
            source=stored["source"],
            files=files,
            images=images,
            prior=details["prior"],
            temporary=download,
            old=str(old.relative_to(root)),
            new=str(dest.relative_to(root)),
            remove=True,
        ),
    )
    if temporary:
        check(drive.ancestry(client, item["ms"]) == dest, "115 目录已改变")
        _, now = drive.locate(client, item)
        check(
            now.get(stem + ".chs.srt", {}).get("sha1", "").upper()
            == files[stem + ".chs.srt"],
            "新字幕发生变化，临时字幕暂时保留",
        )
        if safe_to_discard(now):
            client.fs_delete(int(temporary["id"]), timeout=20)
            _, after = drive.locate(client, item)
            check(not safe_to_discard(after), "等待 115 确认旧字幕已清除")
    return f"NFO 与 {len(images)} 张图片一致 · {note}"
