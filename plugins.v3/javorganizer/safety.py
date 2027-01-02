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


_EXTRA = re.compile(
    r"(?i)(?<![a-z0-9])(?:omake|samples?|trailers?|previews?|bonus|extras?|promo|ads?|teaser|特典|花絮|"
    r"附赠|附贈|赠品|广告|廣告|样片|樣片|预告片?|預告片?|おまけ)(?![a-z0-9])")
_PART = re.compile(r"(?i)(?:^|[-_. ])(?:cd|part|disc|disk|pt)[ ._-]*\d+(?!\d)|[-_]\d(?=[-_. ]|$)")


def _marked_extra(path):
    return bool(_EXTRA.search(path.stem) or _EXTRA.fullmatch(path.parent.name))


def main_videos(paths):
    """Drop extras only when there is a unique, identifiable full-length movie."""
    videos = sorted({Path(p) for p in paths if is_video_file(p)})
    if len(videos) < 2:
        return videos
    try:
        if any(not p.is_file() or p.resolve() != p for p in videos):
            return videos
        sizes = {p: p.stat().st_size for p in videos}
    except OSError:
        return videos
    main = max(videos, key=sizes.get)
    parsed = parse_file(main)
    if (not parsed or parsed.part_suffix or _marked_extra(main) or _PART.search(main.stem)
            or sizes[main] < 50 * 1024**2):
        return videos
    for other in videos:
        if other == main:
            continue
        if other.parent != main.parent and not (
                other.parent.parent == main.parent and _EXTRA.fullmatch(other.parent.name)):
            return videos
        if not 0 < sizes[other] * 3 < sizes[main]:
            return videos
        number = parse_file(other.name)
        if number and (number.part_suffix or number.number.upper() != parsed.number.upper()):
            return videos
        if not _marked_extra(other):
            return videos
    return [main]


def bonus_main(path):
    """Use the same rule in native MP, watch, manual retry and qB cleanup."""
    path = Path(path)
    if not is_video_file(path) or not _marked_extra(path):
        return None
    parent = path.parent
    root = parent.parent if _EXTRA.fullmatch(parent.name) else parent
    try:
        files = [p for p in root.iterdir() if is_video_file(p)]
        if root != parent:
            files.extend(p for p in parent.iterdir() if is_video_file(p))
    except OSError:
        return None
    movies = main_videos(files)
    return movies[0] if len(movies) == 1 and path in files and path != movies[0] else None


def cleanup_files(files, task):
    """Require receipts for all main videos and a closed, isolated qB file list."""
    videos = main_videos(files)
    if not videos:
        return {}
    if len(files) == len(videos):
        return files
    folder = Path(getattr(task, "content_path", "") or "")
    root = Path(task.save_path)
    if (not folder.is_absolute() or not folder.is_dir() or folder.resolve() != folder
            or root not in folder.parents or any(folder not in p.parents for p in files)):
        return {}
    subdirs = {p.parent for p in files if p.parent != folder}
    if (any(p.parent != folder or not _EXTRA.fullmatch(p.name) for p in subdirs)
            or set(folder.rglob("*")) != set(files) | subdirs):
        return {}
    stems = {p.stem.casefold() for p in videos}
    for path in set(files) - set(videos):
        ext, name = path.suffix.lower(), path.stem.casefold()
        if ext == ".nfo" and (name in stems or name == "movie"):
            continue
        if ext in (".jpg", ".jpeg", ".png", ".webp"):
            art = r"(?:poster|thumb|fanart|landscape|folder|cover|banner|logo|clearlogo|discart)\d*"
            if name in stems or re.fullmatch(art, name) or any(
                    re.fullmatch(re.escape(stem) + "[-_.]" + art, name) for stem in stems):
                continue
        if is_video_file(path) and len(videos) == 1 and _marked_extra(path):
            continue
        return {}
    return {p:files[p] for p in videos}
