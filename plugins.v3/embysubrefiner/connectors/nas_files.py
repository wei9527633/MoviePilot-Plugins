"""Verified local cleanup for the MoviePilot media mount."""

import hashlib
import json
import re
import stat
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


class Hold(Exception):
    pass


def check(ok, reason):
    if not ok:
        raise Hold(reason)


def digest(path):
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_size > 0, "文件为空、链接或类型异常")
    sha = hashlib.sha1()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(131072), b""):
            sha.update(data)
    check(path.stat().st_mtime_ns == st.st_mtime_ns, "核验时文件发生变化")
    return sha.hexdigest().upper()


def same_movie(path, source):
    check(path.lstat().st_size <= 65536, "STRM 文件异常")
    url = urlsplit(path.read_text(encoding="utf-8-sig").strip())
    codes = [
        v.strip().lower()
        for k, vs in parse_qs(url.query).items()
        if k.lower() in ("pickcode", "pick_code", "pc")
        for v in vs
    ]
    check(
        len(codes) == 1 and hashlib.sha256(codes[0].encode()).hexdigest() == source,
        "STRM 原片标识不匹配",
    )


def clean(root, plan):
    root = Path(root)
    old, new = (root / plan[key] for key in ("old", "new"))
    stem = plan["stem"]
    check(
        root.is_absolute()
        and root != Path("/")
        and root.resolve() == root
        and old != new
        and old.name == new.name
        and stem not in ("", ".", "..")
        and Path(stem).name == stem,
        "影片目录异常",
    )
    for d in (old, new):
        check(
            root in d.parents
            and d.resolve() == d
            and ".." not in d.parts
            and not d.is_symlink()
            and (not d.exists() or d.is_dir()),
            "目录越界或包含链接",
        )
    check(old not in new.parents and new not in old.parents, "迁移目录相互包含")
    art = set(plan["images"])
    expected, prior = plan["files"], plan["prior"]
    video, nfo, subtitle = stem + ".strm", stem + ".nfo", stem + ".chs.srt"
    check(
        art
        and set(expected) == art | {nfo, subtitle}
        and all(
            Path(k).suffix.lower()
            in {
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
            and Path(k).parent in {Path("."), Path("extrafanart")}
            for k in art
        ),
        "缺少图片、NFO 或字幕核验信息",
    )

    def confirm_destination():
        check(new.is_dir() and new.resolve() == new, "等待新目录")
        for key, sha in expected.items():
            path = new / key
            check(
                new in path.parents
                and path.resolve() == path
                and path.is_file()
                and digest(path) == sha,
                "等待新目录中的 NFO、图片和字幕与 115 一致",
            )
        path = new / video
        check(path.is_file() and not path.is_symlink(), "等待新 STRM")
        same_movie(path, plan["source"])

    def inventory():
        check(old.is_dir() and old.resolve() == old, "旧目录发生变化")
        result = {}
        entries = list(old.iterdir())
        extra = old / "extrafanart"
        if extra in entries:
            check(not extra.is_symlink() and extra.is_dir(), "剧照目录异常")
            entries.remove(extra)
            entries += list(extra.iterdir())
        for path in entries:
            check(
                path.resolve() == path and path.is_file(),
                "旧目录含链接、子目录或未知条目",
            )
            key = str(path.relative_to(old))
            check(key in expected or key == video, "旧目录含未迁移的文件")
            value = digest(path)
            if key == video:
                same_movie(path, plan["source"])
            elif key != subtitle:
                check(
                    value in (expected[key], prior.get(key)),
                    "旧目录有不同版本的图片或 NFO",
                )
            result[key] = value
        check(video in result, "旧目录缺少可核实的 STRM")
        return result, extra.is_dir()

    def cleanup_download():
        # OneStrm may also download the temporary old SRT. Never glob backups.
        temp = plan.get("temporary")
        if not temp or not plan.get("remove"):
            return
        name = temp["name"]
        check(
            re.fullmatch(r"backup-[a-f0-9]{16}\.srt", name)
            and temp["sha1"] == prior.get(subtitle)
            and temp["sha1"] != expected[subtitle],
            "临时字幕记录异常",
        )
        copy = new / name
        if not copy.exists() and not copy.is_symlink():
            return
        check(
            copy.resolve() == copy and digest(copy) == temp["sha1"],
            "下载的旧字幕已变化，暂停清理",
        )
        copy.unlink()

    confirm_destination()
    if not old.exists():
        cleanup_download()
        return "旧目录已不存在"
    records, has_extra = inventory()
    if not plan.get("remove"):
        return "只读核验通过"
    confirm_destination()
    check(inventory() == (records, has_extra), "清理前目录发生变化")
    cleanup_download()
    # Do not recursively delete. Leave the STRM in place until the last step.
    for key in sorted(records, key=lambda k: k == video):
        if key == video and has_extra:
            (old / "extrafanart").rmdir()
        path = old / key
        check(
            path.resolve() == path and digest(path) == records[key],
            "清理时文件发生变化",
        )
        path.unlink()
    old.rmdir()
    return "已清理群晖旧目录"


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        print(json.dumps({"ok": clean(request["root"], request["plan"])}))
    except Hold as error:
        print(json.dumps({"hold": str(error)}))
    except Exception:
        print(json.dumps({"hold": "群晖文件访问失败，请核对权限与目录"}))
