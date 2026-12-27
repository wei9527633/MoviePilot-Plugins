"""File identity and matching rules shared by automatic and manual organization."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from .parser import extract_number, is_video_file, parse_file


def subtitle_language(name):
    parts = set(re.split(r"[^a-z0-9]+", PurePosixPath(name).stem.lower()))
    en = bool(parts & {"eng", "en", "english"}) or "英文" in name
    ja = bool(parts & {"jp", "ja", "jpn", "jap"}) or "日文" in name
    traditional = bool(parts & {"cht", "hant", "tw", "hk", "zht"}) or "繁" in name
    chinese = traditional or bool(parts & {"zh", "chs", "chi", "hans", "cn", "zho", "zhcn", "zhhans"}) or any(
        x in name for x in ("中文", "中字", "简体", "簡體", "简中", "簡中"))
    if "双语" in name or "雙語" in name or "中英" in name or "中日" in name or (chinese and (en or ja)):
        return "dual"
    return "cht" if traditional else "chs" if chinese else "en" if en else "ja" if ja else "und"


def subtitle_name(stem, name):
    return f"{stem}.{subtitle_language(name)}{PurePosixPath(name).suffix.lower()}"


def match_subs(video, number, subs, single=False):
    stem = PurePosixPath(video).stem.casefold()
    parsed = parse_file(video)
    matches = []
    for sub in subs:
        name = sub.name
        base = PurePosixPath(name).stem.casefold()
        if base == stem or base.startswith(stem + "."):
            matches.append(sub)
            continue
        sub_number = extract_number(name)
        if not sub_number:
            if single:
                matches.append(sub)
            continue
        other = parse_file(PurePosixPath(name).stem + ".mp4")
        if other and other.number == number and (parsed and parsed.part_suffix == other.part_suffix):
            matches.append(sub)
    return matches


def assign_subs(videos, subs):
    """Assign each subtitle at most once. Ambiguous siblings stay in place."""
    result = {v.name: [] for v in videos}
    for sub in subs:
        owners = []
        for video in videos:
            parsed = parse_file(getattr(video, "path", str(video)))
            if match_subs(video.name, parsed.number if parsed else "", [sub], len(videos) == 1):
                owners.append(video.name)
        if len(owners) == 1:
            result[owners[0]].append(sub)
    return result


def same_cloud_file(source, dest, move=True):
    if not dest or getattr(dest, "type", "") != "file":
        return False
    sid, did = (str(getattr(item, "fileid", "") or "") for item in (source, dest))
    size = int(getattr(source, "size", 0) or 0)
    if not sid or not did or size <= 0 or size != int(getattr(dest, "size", 0) or 0):
        return False
    return (sid == did) if move else (sid != did)


def stable_listing(chain, folder):
    """Treat unavailable or changing directory listings as unsafe for removal."""
    if not getattr(folder, "fileid", None):
        return None
    def snapshot(items):
        return sorted((str(x.fileid or ""), x.name, x.type, str(getattr(x, "size", ""))) for x in items)
    first = chain.list_files(folder, recursion=False)
    if first is None or any(is_video_file(x.name) for x in first):
        return None
    second = chain.list_files(folder, recursion=False)
    return second if second is not None and snapshot(first) == snapshot(second) else None


def qb_manifest(qb, torrent, roots):
    """Reject partial, ambiguous or relocated torrents, including symlink escapes."""
    if float(torrent.progress) != 1 or "JavOrganizer" not in {t.strip() for t in torrent.tags.split(",")}:
        return {}
    root = Path(torrent.save_path)
    if not root.is_absolute() or root.resolve() != root or not any(root.is_relative_to(Path(w).resolve()) for w in roots):
        return {}
    files = qb.get_files(torrent.hash)
    paths = {}
    for f in files or []:
        path = root / f.name
        if (not f.name or Path(f.name).is_absolute() or ".." in Path(f.name).parts
                or path.resolve() != path or path in paths or not path.is_file()
                or float(f.progress) != 1 or int(f.size) <= 0 or path.stat().st_size != int(f.size)):
            return {}
        paths[path] = int(f.size)
    return paths
