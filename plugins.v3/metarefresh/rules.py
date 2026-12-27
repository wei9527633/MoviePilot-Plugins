"""Scope, matching and safe Emby/Jellyfin refresh policy."""

import hashlib
import json
import re
from pathlib import PurePosixPath
from urllib.parse import quote

from . import core

FIELDS = {
    "primary": "封面图",
    "backdrop": "背景图",
    "overview": "简介",
    "provider_ids": "外部ID",
    "logo": "Logo",
    "resolution": "低分辨率封面",
    "placeholder": "占位简介",
    "language": "疑似非中文简介",
    "thumbnail": "单集缩略图",
    "actors": "演员列表",
    "portraits": "演员头像",
    "season": "季封面与简介",
}
IMAGES = {"封面图", "背景图", "Logo", "单集缩略图", "季封面"}
REVIEW = {"占位标题", "低分辨率封面", "占位简介", "疑似非中文简介", "演员头像"}
KINDS = dict(Movie="电影", Series="剧集", Episode="单集", Season="季")
MODES = {
    "missing": "仅补缺失",
    "text": "仅补文字",
    "images": "仅补图片",
    "emby_episode": "Emby 单集 · 替换元数据，保留图片",
    "rewrite": "覆盖文字",
    "full": "覆盖文字与图片",
}
SAFE = ("missing", "text", "images")
BASE = (
    "DateCreated,SeriesName,SeriesId,ParentIndexNumber,IndexNumber,Overview,"
    "ImageTags,BackdropImageTags,ProviderIds,Settings,LockData,LockedFields,ProductionYear"
)
VALID_ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def libkey(server, lib):
    return "lib-" + digest([server, str(lib)])


def libraries(server, libs, include, exclude, targets):
    """Legacy name filters remain active even when a server-specific subset is selected."""
    matched = core.filter_libraries(libs, include, exclude)
    return list(dict.fromkeys((k, n) for k, n in matched if not targets or libkey(server, k) in targets))


def fields(raw):
    if isinstance(raw, str):
        raw = raw.split(",")
    return list(dict.fromkeys(k for k in raw or [] if k in FIELDS)) or list(core.DEFAULT_CHECK_FIELDS)


def inspect_item(item, rule):
    keys = rule["fields"]
    t = item.get("Type")
    missing = []
    images = item.get("ImageTags") or {}
    info = str(item.get("Overview") or "").strip()
    main = t in ("Movie", "Series")
    if t == "Season":
        if "season" in keys:
            if not images.get("Primary"):
                missing.append("季封面")
            if not info:
                missing.append("季简介")
        return missing
    common = [k for k in keys if k in core.VALID_CHECK_FIELDS]
    if common:
        missing = core.check_item_missing_metadata(item, common)
    if rule["titles"] and core.is_placeholder_episode_title(item):
        missing.append("占位标题")
    if main and "logo" in keys and not images.get("Logo"):
        missing.append("Logo")
    if t == "Episode" and "thumbnail" in keys and not images.get("Primary") and "封面图" not in missing:
        missing.append("单集缩略图")
    if "resolution" in keys and main and 0 < (item.get("_width") or 0) < rule["width"]:
        missing.append("低分辨率封面")
    if (
        info
        and "placeholder" in keys
        and re.fullmatch(
            r"暂无(简介|介绍|剧情|概述)?[。…]*|待更新|无简介|n/?a|tba|no overview available\.?", info, re.I
        )
    ):
        missing.append("占位简介")
    if "language" in keys and len(info) >= 12 and not re.search(r"[\u3400-\u9fff]", info):
        missing.append("疑似非中文简介")
    if main:
        people = [p for p in item.get("People") or [] if p.get("Type") == "Actor"]
        if "actors" in keys and not people:
            missing.append("演员列表")
        if "portraits" in keys and any(not p.get("PrimaryImageTag") for p in people):
            missing.append("演员头像")
    return missing


def chinese_overview(value):
    text = str(value or "").strip()
    return bool(re.search(r"[\u3400-\u9fff]", text)) and not re.fullmatch(
        r"暂无(简介|介绍|剧情|概述)?[。…]*|待更新|无简介", text
    )


def protection(item):
    if item.get("LockData") or item.get("LockedFields"):
        return "已锁定"
    if item.get("LockData") is not False or not isinstance(item.get("LockedFields"), list):
        return "锁定状态未知"
    return ""


def actionable(missing, mode):
    if mode == "emby_episode":
        return [m for m in missing if m != "低分辨率封面"]
    if mode in ("full", "rewrite"):
        return [m for m in missing if mode == "full" or m not in IMAGES and m != "低分辨率封面"]
    return [
        m for m in missing if m not in REVIEW and (mode == "missing" or (mode == "images") == (m in IMAGES))
    ]


def refresh_url(item_id, mode, *, server_type=None, kind=None):
    if not VALID_ID.fullmatch(item_id) or mode not in MODES:
        raise ValueError("invalid target")
    if mode == "emby_episode":
        # Match the Emby web client only for leaf episodes. Never recurse into a season or series.
        if server_type != "emby" or kind != "Episode":
            raise ValueError("只支持 Emby 单集")
        return (
            f"[HOST]Items/{item_id}/Refresh?Recursive=true&ReplaceIntroMarkers=false"
            "&ImageRefreshMode=FullRefresh&MetadataRefreshMode=FullRefresh"
            "&ReplaceAllImages=false&ReplaceThumbnailImages=false&ReplaceAllMetadata=true&api_key=[APIKEY]"
        )
    meta = "None" if mode == "images" else "FullRefresh"
    image = "None" if mode in ("text", "rewrite") else "FullRefresh"
    return (
        f"[HOST]Items/{item_id}/Refresh?Recursive=false&MetadataRefreshMode={meta}"
        f"&ImageRefreshMode={image}&ReplaceAllMetadata={str(mode in ('rewrite', 'full')).lower()}"
        f"&ReplaceAllImages={str(mode == 'full').lower()}&api_key=[APIKEY]"
    )


def event_query(payload):
    q = core.extract_transfer_query(payload)
    if not q:
        return None
    path = PurePosixPath(q.pop("target_path", "").replace("\\", "/"))
    q["file"] = path.name
    match = re.search(r"(?i)s(\d{1,3})[ ._-]*e(\d{1,4})", path.name)
    meta = payload.get("meta")
    for index, field in enumerate(("season", "episode"), 1):
        key = "begin_" + field
        number = meta.get(key) if isinstance(meta, dict) else getattr(meta, key, None)
        if match or str(number).isdigit():
            q[field] = int(match[index] if match else number)
    if "episode" in q:
        q["media_type"] = "Episode"
    return q


def matches_event(item, query):
    """Return a confidence score. Never accept a conflicting provider, year or episode."""
    kind = query.get("media_type")
    if kind and item.get("Type") != kind:
        return 0
    exact = False
    if kind == "Episode":
        for key, attr in [("episode", "IndexNumber"), ("season", "ParentIndexNumber")]:
            if key in query and query[key] != item.get(attr):
                return 0
        title = item.get("SeriesName")
    else:
        title = item.get("Name")
        if query.get("year") and item.get("ProductionYear") and str(item["ProductionYear"]) != query["year"]:
            return 0
        ids = {k.lower(): str(v) for k, v in (item.get("ProviderIds") or {}).items()}
        for key in ("tmdb", "imdb"):
            expected = query.get(key + "_id")
            if expected and ids.get(key):
                if expected != ids[key]:
                    return 0
                exact = True
    file = query.get("file") or PurePosixPath(query.get("target_path", "")).name
    if file and PurePosixPath((item.get("Path") or "").replace("\\", "/")).name == file:
        return 3
    if exact:
        return 2
    if kind == "Episode" and ("season" not in query or "episode" not in query):
        return 0
    return int(bool(title and query.get("title") and title.strip().casefold() == query["title"].casefold()))


def event_items(read, pid, query, types, columns):
    parent = "&ParentId=" + quote(pid, safe="") if pid else ""
    base = (
        f"[HOST]Items?Recursive=true&IncludeItemTypes={types}&Fields={columns},Path"
        f"&Limit=50&api_key=[APIKEY]{parent}"
    )
    filters = [
        "AnyProviderIdEquals=" + quote(k + "." + query[k + "_id"], safe="")
        for k in ("tmdb", "imdb")
        if query.get(k + "_id")
    ]
    if query.get("title"):
        filters.append("SearchTerm=" + quote(query["title"], safe=""))
    for term in filters:
        if query.get("media_type") == "Episode":
            shows = read(base.replace("IncludeItemTypes=" + types, "IncludeItemTypes=Series") + "&" + term)
            choices = [x for x in shows if matches_event(x, dict(query, media_type="Series"))]
            if len(choices) != 1:
                continue
            series = choices[0]["Id"]
            args = "&SeriesId=" + quote(series, safe="")
            if "season" in query:
                args += "&ParentIndexNumber=" + str(query["season"])
            items = read(base.replace("Limit=50", "Limit=500") + args)
            items = [x for x in items if x.get("SeriesId") == series]
        else:
            items = read(base + "&" + term)
        ranked = [(matches_event(x, query), x) for x in items]
        top = max((score for score, _ in ranked), default=0)
        if top:
            return [x for score, x in ranked if score == top]
    return []
