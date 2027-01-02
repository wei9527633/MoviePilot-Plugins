"""Reuse verified library assets and limit cleanup to one proven movie at a time."""
import time
import os
from pathlib import Path
import re
import shutil
import tempfile
from xml.etree import ElementTree as ET

from .parser import parse_file
from .subtitles import SUB_EXTS


ART = ("-poster.jpg", "-thumb.jpg", "-fanart.jpg")


DELETE_VERIFIED_DEFAULT = True


def delete_verified(plugin):
    return plugin._config.get("replace_delete_verified", DELETE_VERIFIED_DEFAULT) is True


def reuse(folder, work, stem, parsed, badges, plugin):
    """Prepare local copies only. Old files stay untouched until playback is verified."""
    from PIL import Image
    images = {}
    old = None
    try:
        if not folder or folder.resolve() != folder:
            return images, old
        nfos = list(folder.glob("*.nfo"))
        if len(nfos) != 1:
            return images, old
        nfo = nfos[0]
        if nfo.resolve() != nfo or not 0 < nfo.stat().st_size < 4*1024**2:
            return images, old
        data = ET.parse(nfo)
        if data.findtext("num") != parsed.number:
            return images, old
        previous = parse_file(nfo.stem + ".mp4")
        if not previous or previous.number != parsed.number:
            return images, old
        old = nfo
        previous.has_chinese_sub = previous.has_chinese_sub or any(
            t.text == "中文字幕" for t in data.findall("tag"))
        flags = previous.get_watermark_badges(plugin._config.get("watermark_crack_model", True))
        same = (not plugin._config.get("watermark_enabled", True) or
                (flags == parsed.get_watermark_badges(plugin._config.get("watermark_crack_model", True))
                 and plugin._filter_enabled_badges(flags) == badges))
        def copy(src, dst):
            if src.resolve() != src or not src.is_file() or not 0 < src.stat().st_size < 32*1024**2:
                return
            try:
                with Image.open(src) as img:
                    if img.format != "JPEG":
                        return
                    img.verify()
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                images[dst.name] = dst
            except (OSError, ValueError, SyntaxError):
                return
        for suffix in ART:
            if same or suffix == "-fanart.jpg":
                copy(folder/(nfo.stem+suffix), work/(stem+suffix))
        if plugin._config.get("extrafanart_enabled"):
            for i in range(1, min(12, int(plugin._config.get("extrafanart_max") or 6))+1):
                rel = Path("extrafanart") / f"fanart{i}.jpg"
                copy(folder/rel, work/rel)
    except (OSError, ET.ParseError, ValueError):
        pass
    return images, old


def nfo_file(previous, work, stem, meta, parsed):
    from .nfo import build_nfo_xml
    content = build_nfo_xml(meta, parsed, stem).encode()
    result = work / (stem + ".nfo")
    if previous and previous.stem == stem and previous.resolve() == previous:
        if previous.read_bytes() == content:
            shutil.copyfile(previous, result)
            return result
    result.write_bytes(content)
    return result


def allowed(name, stem):
    return (name in {stem + s for s in (*ART, ".nfo")} or
            (name.startswith(stem+".") and Path(name).suffix.lower() in SUB_EXTS))


def local_files(folder, video, cloud):
    from .upgrades import require
    require(folder.is_dir() and folder.resolve() == folder, "旧镜像路径已变化")
    entries = {}
    def check(p):
        require(p.is_file() and p.resolve() == p, "旧目录包含链接或未知目录")
        st = p.lstat()
        entries[str(p.relative_to(folder))] = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
    for p in folder.iterdir():
        if p.name == "extrafanart":
            require(p.is_dir() and not p.is_symlink(), "剧照目录异常")
            for child in p.iterdir():
                require(re.fullmatch(r"fanart[0-9]+\.jpg", child.name), "剧照目录有额外文件")
                check(child)
        else:
            require(p.name == (video.stem+".strm" if cloud else video.name)
                    or allowed(p.name, video.stem), "目录有额外文件，已保留")
            check(p)
    return entries


def remove_local(folder, files):
    from .upgrades import require
    for rel, stamp in files.items():
        p = folder/rel
        require(p.resolve() == p and p.is_relative_to(folder) and ".." not in p.parts and p.is_file(),
                "镜像文件路径变化")
        st = p.lstat()
        require(stamp == [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns], "镜像文件发生变化")
        p.unlink()
    extra = folder / "extrafanart"
    if extra.is_dir() and not extra.is_symlink():
        extra.rmdir()
    folder.rmdir()


def check_duplicates(items, number):
    """115 can contain two copies of one poster. Keep both file IDs in every proof."""
    from .upgrades import require
    seen = {}
    for x in items:
        first = seen.setdefault(x.name, x)
        if first is x:
            continue
        stem = x.name.removesuffix("-poster.jpg")
        parsed = parse_file(stem + ".mp4")
        require(stem != x.name and parsed and parsed.number.upper() == number.upper()
                and x.type == first.type == "file" and x.size and x.size == first.size
                and x.fileid and first.fileid and str(x.fileid) != str(first.fileid),
                "无法核对旧目录")
    require(len({(x.name, str(x.fileid)) for x in items}) == len(items), "旧版清单重复")


def cloud_files(chain, folder, name):
    from .upgrades import require
    items = chain.list_files(folder, recursion=False)
    require(items, "旧片清单无法确认")
    check_duplicates(items, parse_file(name).number)
    files = {}
    for x in items:
        require(x.fileid and Path(x.name).name == x.name, "旧片文件身份异常")
        if x.type == "dir" and x.name == "extrafanart":
            extras = chain.list_files(x, recursion=False)
            require(extras is not None, "旧剧照读取失败")
            for child in extras:
                require(child.type == "file" and child.fileid and re.fullmatch(r"fanart[0-9]+\.jpg", child.name),
                        "云端剧照目录有额外文件")
                files["extrafanart/"+child.name] = [str(child.fileid), child.size]
        else:
            require(x.type == "file" and (x.name == name or allowed(x.name, Path(name).stem)),
                    "旧片目录包含未知文件，停止清理")
        files.setdefault(x.name, []).append([str(x.fileid), x.size])
    for key in list(files):
        if "/" not in key:
            files[key] = files[key][0] if len(files[key]) == 1 else sorted(files[key])
    require(name in files, "旧片已变化")
    return files


def plan(chain, remote, folder, video, row):
    from .upgrades import require
    name = video.name
    local = local_files(folder, Path(name), remote is not None)
    plan = dict(path=str(folder), name=name, files=local)
    if remote is not None:
        listing = cloud_files(chain, remote, name)
        expected = row["proofs"][str(folder)]
        require(str(remote.fileid) == expected[0] and
                sorted([k, *entry] for k, values in listing.items() if "/" not in k
                       for entry in (values if isinstance(values[0], list) else [values]))
                == expected[1], "云端目录已变化")
        require(str(video.fileid) != row["fileid"], "新旧视频身份相同")
        plan.update(remote=str(remote.fileid), listing=listing)
    return plan


def switch(plugin, chain, op, row, plan, target, archive):
    """Restore the original STRM path for a same-name, same-partition replacement."""
    from .upgrades import require, save, matches
    old = Path(plan["path"])
    staged = target.parent
    live = old/target.name
    original = op.get_item_strict(old)
    new = op.get_item_strict(staged)
    require(original and str(original.fileid) == plan["remote"] and new and new.fileid
            and str(new.fileid) != plan["remote"] and not op.get_item_strict(archive),
            "切换目录冲突")
    require(old != staged and old.parent == staged.parent and target.stem == Path(plan["name"]).stem,
            "播放路径不匹配")
    fresh = local_files(staged, target, True)
    require(local_files(old, live, True) == plan["files"] and set(plan["files"]) <= set(fresh),
            "旧镜像有未迁移的文件")
    require(plugin._ensure_cloud_folder(chain, str(archive.parent)) and
            op.move(original, archive.parent, old.name), "无法暂存旧版")
    moved = op.get_item_strict(archive)
    require(moved and str(moved.fileid) == plan["remote"] and not op.get_item_strict(old),
            "旧版暂存未确认")
    require(op.rename(new, old.name), "新版目录改名失败，已保留旧版")
    item = op.get_item_strict(live)
    require(item and str(item.fileid) == row["fileid"] and item.pickcode == row["code"]
            and item.size == row["size"], "切换后新版身份不符")
    require(local_files(old, live, True) == plan["files"] and local_files(staged, target, True) == fresh,
            "切换期间镜像发生变化")
    # Publish the verified OneStrm URL last. Never reuse an old pickcode for a new video.
    for rel in sorted(fresh, key=lambda r: r.endswith(".strm")):
        src, dst = staged/rel, old/rel
        require(dst.resolve() == dst and not dst.is_symlink(), "镜像路径异常")
        if dst.exists():
            require(rel in plan["files"] and dst.is_file(), "有新增文件，停止切换")
            if src.read_bytes() == dst.read_bytes():
                continue
        dst.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dst.parent) as work:
            tmp = Path(work)/dst.name
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
    require(matches(live.with_suffix(".strm").read_text().strip(), row["code"]), "新播放地址未确认")
    row.update(phase="switching", target=str(live), staged=str(staged), staged_files=fresh,
               holding=str(archive), cleanup_plan=plan, since=time.time())
    save(plugin._mteam_store, row["number"], row)
    plugin._refresh_emby(item)


def discard(plugin, chain, op, row, plan, archive=None):
    from .upgrades import require, enabled
    require(enabled(plugin) and delete_verified(plugin),
            "删除设置已变化")
    old = Path(plan["path"])
    staged = Path(row["staged"]) if archive else None
    staged_present = False
    if not archive:
        require(local_files(old, Path(plan["name"]), op is not None) == plan["files"], "旧文件变化")
    else:
        require(staged.parent == old.parent and staged != old and staged.resolve() == staged, "临时镜像路径异常")
        if staged.exists():
            # Verify staged local mirror BEFORE irreversibly deleting 115 archive.
            # If OneStrm already removed the renamed staged directory during switching, skip local removal.
            require(local_files(staged, Path(row["target"]), True) == row["staged_files"], "临时镜像变化")
            staged_present = True
    if op is not None:
        from .upgrades import matches
        current = Path(row["target"])
        video = op.get_item_strict(current)
        stream = current.with_suffix(".strm")
        require(video and str(video.fileid) == row["fileid"] and video.pickcode == row["code"]
                and video.size == row["size"] and stream.resolve() == stream and stream.is_file()
                and matches(stream.read_text().strip(), row["code"]), "播放来源变化，保留旧片")
        path = archive or old
        remote = op.get_item_strict(path)
        require(remote and remote.type == "dir" and str(remote.fileid) == plan["remote"] and
                cloud_files(chain, remote, plan["name"]) == plan["listing"], "旧版身份变化，未删除")
        require(op.delete(remote) and not op.get_item_strict(path), "115 旧片清理未确认")
    if archive:
        if staged_present and staged.exists():
            remove_local(staged, row["staged_files"])
    else:
        remove_local(old, plan["files"])
