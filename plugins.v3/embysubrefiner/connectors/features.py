"""Local media and Emby helpers adapted from EmbySubRefiner 1.10.0."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

_MEDIA_VIDEO_EXTS = {
    ".mp4",
    ".mkv",
    ".avi",
    ".wmv",
    ".mov",
    ".ts",
    ".m2ts",
    ".flv",
    ".iso",
}


_CHINESE_SUB_SUFFIX_RE = re.compile(
    r"(?:^|[-_\s.])(?:c|uc|ch|chs|cht|zh|sub)(?:[-_\s.]|$)", re.IGNORECASE
)
_CRACK_MODEL_NAMES = ("LTX", "TECO", "TGP", "LADEN", "DCP", "JP", "AI")
_JAV_CODE_RE = re.compile(r"\b([A-Za-z]{2,8}-?\d{2,6}(?:[A-Za-z])?)\b")
_GLOSSARY_SPLIT_RE = re.compile(r"\s*(?:->|=>|=)\s*")
_OPPOSITE_POS = {
    "top_left": "top_right",
    "top_right": "top_left",
    "bottom_left": "bottom_right",
    "bottom_right": "bottom_left",
}


def parse_csv_or_lines(raw: Any) -> List[str]:
    """Parse comma/semicolon/newline separated string or list into stripped non-empty items."""
    if not raw:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw]
    else:
        items = re.split(r"[,;，；\r\n]+", str(raw))
    out: List[str] = []
    seen: Set[str] = set()
    for it in items:
        s = it.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def parse_nfo_metadata(nfo_path: Path) -> Dict[str, Any]:
    """Parse common metadata fields from an Emby/Jellyfin movie NFO file."""
    meta: Dict[str, Any] = {
        "number": "",
        "title": "",
        "original_title": "",
        "plot": "",
        "outline": "",
        "actors": [],
        "tags": [],
        "runtime": 0,
    }
    p = Path(nfo_path)
    if not p.is_file():
        return meta
    try:
        tree = ET.parse(str(p))
        root = tree.getroot()
    except Exception:
        return meta

    meta["number"] = (root.findtext("num") or "").strip()
    meta["title"] = (root.findtext("title") or "").strip()
    meta["original_title"] = (root.findtext("originaltitle") or "").strip()
    meta["plot"] = (root.findtext("plot") or "").strip()
    meta["outline"] = (root.findtext("outline") or "").strip()
    if not meta["number"] and meta["title"]:
        m = _JAV_CODE_RE.search(meta["title"])
        if m:
            meta["number"] = m.group(1).upper()

    rt_raw = (root.findtext("runtime") or "").strip()
    try:
        meta["runtime"] = int(float(rt_raw)) if rt_raw else 0
    except ValueError:
        meta["runtime"] = 0

    actors: List[str] = []
    for a_el in root.findall("actor"):
        name = (a_el.findtext("name") or "").strip()
        if name and name not in actors:
            actors.append(name)
    meta["actors"] = actors

    tags: List[str] = []
    for t_el in root.findall("tag"):
        t = (t_el.text or "").strip()
        if t and t not in tags:
            tags.append(t)
    meta["tags"] = tags
    return meta


def ensure_nfo_sub_tag(nfo_path: Path, tag_text: str = "中文字幕") -> bool:
    """Ensure `<tag>中文字幕</tag>` exists in NFO. Returns True if modified."""
    p = Path(nfo_path)
    if not p.is_file():
        return False
    try:
        tree = ET.parse(str(p))
        root = tree.getroot()
    except Exception:
        return False

    existing = {(el.text or "").strip() for el in root.findall("tag")}
    if tag_text in existing:
        return False

    el = ET.SubElement(root, "tag")
    el.text = tag_text
    if hasattr(ET, "indent"):
        try:
            ET.indent(root, space="  ")
        except Exception:
            pass
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    p.write_bytes(xml_bytes)
    return True


def parse_custom_glossary(text: str) -> List[Tuple[str, str, str]]:
    """Parse user custom glossary lines (`jp=zh`, `jp->zh #note`)."""
    out: List[Tuple[str, str, str]] = []
    if not text:
        return out
    for raw_line in str(text).splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        note = ""
        if "#" in line:
            line, note = line.split("#", 1)
            line = line.strip()
            note = note.strip()
        parts = _GLOSSARY_SPLIT_RE.split(line, maxsplit=1)
        if len(parts) != 2:
            continue
        jp, zh = parts[0].strip(), parts[1].strip()
        if jp and zh:
            out.append((jp, zh, note))
    return out


def _sha256_hex(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


DICT = Path("/config/embysubrefiner-v2/dictionary")


def _load_jav_glossary_entries():
    f = DICT / "terms.json"
    if not f.exists():
        return [], {}
    terms = json.loads(f.read_text())
    return terms.get("SAKURA_BUILTIN_GLOSSARY") or [], terms.get(
        "BUILTIN_ACTRESS_ZH"
    ) or {}


def _recover_actor_names(db_paths, actors, texts):
    db = next((p for p in db_paths if p.is_file()), None)
    if not db:
        return []
    names = set()
    for text in texts:
        for phrase in re.findall(r"[一-龯ぁ-んァ-ヴ々ー]{2,}", text[:1400]):
            for start in range(len(phrase) - 1):
                names.update(
                    phrase[start : start + n]
                    for n in range(2, min(10, len(phrase) - start) + 1)
                )
    found = _lookup_dict_pack_actresses([db], sorted(names))
    return [
        item
        for item in found
        if item[1] in actors or (len(item[0]) >= 3 and item[0] in texts[0])
    ]


def _lookup_dict_pack_actresses(
    db_paths: List[Path], names: List[str]
) -> List[Tuple[str, str, str]]:
    """Look up actress names in JavOrganizer's overrides.json (higher priority) and dict_pack.db."""
    if not names:
        return []
    found_db: Optional[Path] = None
    for p in db_paths:
        if p and p.is_file():
            found_db = p
            break
    if not found_db:
        return []

    ov_actresses: Dict[str, str] = {}
    ov_path = found_db.parent / "overrides.json"
    if ov_path.is_file():
        try:
            ov_raw = json.loads(ov_path.read_text(encoding="utf-8"))
            if isinstance(ov_raw, dict) and isinstance(ov_raw.get("actresses"), dict):
                ov_actresses = {
                    str(k).strip(): str(v).strip()
                    for k, v in ov_raw["actresses"].items()
                    if str(k).strip() and str(v).strip()
                }
        except Exception:
            ov_actresses = {}

    out: List[Tuple[str, str, str]] = []
    try:
        conn = sqlite3.connect(f"file:{found_db}?mode=ro", uri=True, timeout=3.0)
        try:
            for name in names:
                nm = str(name or "").strip()
                if not nm:
                    continue
                if nm in ov_actresses:
                    out.append((nm, ov_actresses[nm], "女优名"))
                    continue
                row = conn.execute(
                    "SELECT v FROM sec_actresses WHERE k = ?",
                    (_sha256_hex(nm),),
                ).fetchone()
                if row and row[0]:
                    out.append((nm, str(row[0]).strip(), "女优名"))
        finally:
            conn.close()
    except Exception:
        # Still honor overrides.json even if SQLite read fails
        for name in names:
            nm = str(name or "").strip()
            if nm in ov_actresses:
                out.append((nm, ov_actresses[nm], "女优名"))
        return out
    return out


def build_job_glossary(
    nfo_meta: Dict[str, Any],
    custom_glossary_text: str = "",
    use_jav_dict: bool = True,
    dict_db_paths: Optional[List[Path]] = None,
) -> List[List[str]]:
    """Build prioritized glossary list `[[jp, zh, note], ...]` for the Mac Worker."""
    entries: List[Tuple[str, str, str]] = []
    seen_jp: Set[str] = set()

    def _add(jp: str, zh: str, note: str = "") -> None:
        j = (jp or "").strip()
        z = (zh or "").strip()
        if not j or not z or j in seen_jp:
            return
        seen_jp.add(j)
        entries.append((j, z, (note or "").strip()))

    # 1. User custom entries take highest priority
    for jp, zh, note in parse_custom_glossary(custom_glossary_text):
        _add(jp, zh, note)

    actors = [str(a).strip() for a in (nfo_meta.get("actors") or []) if str(a).strip()]
    if use_jav_dict:
        builtin_terms, actress_map = _load_jav_glossary_entries()
        # 2. NFO actresses matched against dict_pack.db or built-in map
        db_cands = dict_db_paths or [
            DICT / "dict_pack.db",
        ]
        for jp, zh, note in _lookup_dict_pack_actresses(db_cands, actors):
            _add(jp, zh, note)
        # A translated NFO may retain Japanese names only in the original
        # title or synopsis. Only field zero gets JavOrganizer's title-tail
        # heuristic, so never promote a synopsis to the first slot.
        title = str(
            nfo_meta.get("original_title") or nfo_meta.get("title") or ""
        ).strip()
        texts = [title]
        for field in ("title", "plot", "outline"):
            text = str(nfo_meta.get(field) or "").strip()
            if text and text not in texts:
                texts.append(text)
        for jp, zh, note in _recover_actor_names(db_cands, actors, texts):
            _add(jp, zh, note)
        for jp, zh in actress_map.items():
            if any(jp in text for text in texts):
                _add(jp, zh, "女优名")
        for act in actors:
            if act in actress_map:
                _add(act, actress_map[act], "女优名")
            elif any("\u3040" <= ch <= "\u30ff" for ch in act):
                # Keep kana actress name hint only if no Chinese translation found
                continue
            else:
                _add(act, act, "女优名")
        # 3. Built-in domain terminology (worker dynamically filters by batch content)
        for jp, zh, note in builtin_terms:
            _add(jp, zh, note)

    return [[jp, zh, note] for jp, zh, note in entries]


def has_chinese_sub_badge(stem: str, nfo_meta: Dict[str, Any]) -> bool:
    """Return True if the movie already appears marked as Chinese-subtitled."""
    tags = {str(t).strip() for t in (nfo_meta.get("tags") or [])}
    if "中文字幕" in tags or "中字" in tags:
        return True
    s = str(stem or "")
    if _CHINESE_SUB_SUFFIX_RE.search(s):
        return True
    return False


def infer_existing_badges(
    stem: str, movie_dir_name: str, nfo_meta: Dict[str, Any]
) -> List[str]:
    """Infer existing feature badges (LTX/破解/流出/无码/8K/4K) without duplicating 中字."""
    combined = f"{movie_dir_name} {stem}".upper()
    tags = {str(t).strip() for t in (nfo_meta.get("tags") or [])}
    badges: List[str] = []

    matched_model = ""
    for m in _CRACK_MODEL_NAMES:
        if re.search(rf"(?:^|[-_\[\s.]){re.escape(m)}(?:$|[-_\]\s.])", combined):
            matched_model = m
            break
    if matched_model:
        badges.append(matched_model)
    elif "无码破解" in tags or "破解" in combined:
        badges.append("破解")
    elif (
        "无码流出" in tags
        or "流出" in combined
        or re.search(r"(?:^|[-_\s.])(?:LEAK|UC|U)(?:$|[-_\s.])", combined)
    ):
        badges.append("流出")
    elif "无码" in tags or "无码" in combined:
        badges.append("无码")

    if "8K" in tags or re.search(r"(?:^|[-_\s.])8K(?:$|[-_\s.])", combined):
        badges.append("8K")
    elif "4K" in tags or re.search(r"(?:^|[-_\s.])4K(?:$|[-_\s.])", combined):
        badges.append("4K")

    return badges


def _fallback_apply_badge(
    img: Any, badges: List[str], position: str = "top_left"
) -> Any:
    """Minimal Pillow badge fallback when JavOrganizer.artwork is not installed."""
    from PIL import Image, ImageDraw, ImageFont

    base = img.convert("RGBA")
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_size = max(14, int(min(w, h) * 0.06))
    font = None
    for fp in (
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(fp).is_file():
            try:
                font = ImageFont.truetype(fp, font_size)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()

    margin = max(8, int(min(w, h) * 0.032))
    is_right = "right" in position
    is_bottom = "bottom" in position
    cur_y = h - margin if is_bottom else margin
    for b in badges:
        label = str(b)
        bbox = draw.textbbox((0, 0), label, font=font)
        bw = (bbox[2] - bbox[0]) + max(12, int(font_size * 0.9))
        bh = (bbox[3] - bbox[1]) + max(8, int(font_size * 0.5))
        x1 = (w - margin - bw) if is_right else margin
        y1 = (cur_y - bh) if is_bottom else cur_y
        color = (76, 175, 80, 238) if label in ("中字", "字幕") else (229, 57, 53, 238)
        draw.rounded_rectangle([x1, y1, x1 + bw, y1 + bh], radius=bh // 2, fill=color)
        tx = x1 + (bw - (bbox[2] - bbox[0])) // 2 - bbox[0]
        ty = y1 + (bh - (bbox[3] - bbox[1])) // 2 - bbox[1]
        draw.text((tx, ty), label, font=font, fill=(255, 255, 255, 255))
        cur_y = (y1 - 8) if is_bottom else (y1 + bh + 8)
    return Image.alpha_composite(base, overlay).convert("RGB")


def restamp_sub_badge(
    movie_dir: Path,
    stem: str,
    nfo_meta: Dict[str, Any],
    jav_config: Optional[Dict[str, Any]] = None,
) -> List[Path]:
    """Re-stamp poster (and thumb) with `中字` badge without overlapping existing badges.

    Strategy:
    - Skip if already marked with Chinese subtitle badge/tag.
    - Prefer re-rendering from clean `{stem}-fanart.jpg` with `["中字", ...existing_badges]`.
    - Fallback: stamp only `["中字"]` onto `{stem}-poster.jpg` at the opposite corner.
    Returns list of modified image paths to sync back to 115.
    """
    from PIL import Image

    if has_chinese_sub_badge(stem, nfo_meta):
        return []

    movie_dir = Path(movie_dir)
    cfg = jav_config or {}
    pos = str(cfg.get("watermark_position") or "top_left")
    wm_thumb = bool(cfg.get("watermark_thumb", True))

    crop_fn = lambda im: im.crop(
        (int(im.width * 0.52), 0, im.width, im.height)
        if im.width > im.height * 1.35
        else (0, 0, im.width, im.height)
    )
    wm_fn = lambda im, b, p: _fallback_apply_badge(im, b, position=p)

    existing = infer_existing_badges(stem, movie_dir.name, nfo_meta)
    full_badges = ["中字"] + [b for b in existing if b != "中字"]
    updated: List[Path] = []

    fanart_path = movie_dir / f"{stem}-fanart.jpg"
    poster_path = movie_dir / f"{stem}-poster.jpg"
    thumb_path = movie_dir / f"{stem}-thumb.jpg"

    if fanart_path.is_file():
        with Image.open(fanart_path) as raw_cover:
            cover = raw_cover.convert("RGB")
        poster = crop_fn(cover)
        if poster.height < poster.width * 1.40:
            poster = crop_fn(poster)
        poster = wm_fn(poster, full_badges, pos)
        poster.save(poster_path, format="JPEG", quality=95)
        updated.append(poster_path)

        if wm_thumb and thumb_path.is_file():
            thumb = wm_fn(cover, full_badges, pos)
            thumb.save(thumb_path, format="JPEG", quality=95)
            updated.append(thumb_path)
        return updated

    for path in [poster_path, thumb_path] if wm_thumb else [poster_path]:
        if path.is_file():
            with Image.open(path) as raw:
                stamped = wm_fn(
                    raw.convert("RGB"), ["中字"], _OPPOSITE_POS.get(pos, "top_right")
                )
            stamped.save(path, format="JPEG", quality=95)
            updated.append(path)

    return updated


def accounts(get):
    data = get("Users", {}).json()
    if not isinstance(data, list):
        raise ValueError()
    return [
        {"id": str(x["Id"]), "name": x["Name"]}
        for x in data
        if x.get("Id") and x.get("Name") and not x.get("Policy", {}).get("IsDisabled")
    ]


def favorites(get, user, filters, host):
    from urllib.parse import quote

    if not user or not re.fullmatch("[a-zA-Z0-9-]+", user):
        raise ValueError()
    hits = []
    ids = set()
    count = None
    for offset in range(0, 100000, 200):
        data = get(
            "Users/" + quote(user, safe="") + "/Items",
            dict(
                Recursive="true",
                Filters="IsFavorite",
                IncludeItemTypes="Movie,Episode,Video",
                Fields="Path",
                EnableUserData="true",
                StartIndex=offset,
                Limit=200,
                SortBy="SortName",
                SortOrder="Ascending",
            ),
        ).json()
        total = int(data["TotalRecordCount"])
        if count is not None and count != total:
            raise ValueError()
        count = total
        for item in data["Items"]:
            if item.get("UserData", {}).get("IsFavorite") is not True:
                raise ValueError()
            i = str(item["Id"])
            if i in ids:
                raise ValueError()
            ids.add(i)
            path = str(item.get("Path") or "").replace("\\", "/")
            if filters and not any(
                path.startswith(p.rstrip("/") + "/") for p in filters
            ):
                continue
            if (
                "://" in path
                or not path.startswith("/")
                or "?" in path
                or ".." in PurePosixPath(path).parts
            ):
                path = ""
            hits.append(
                dict(
                    id=i,
                    name=Path(path).stem,
                    title=item.get("Name") or i,
                    path=path,
                    host=host,
                    user=user,
                )
            )
        if len(ids) == count:
            return hits
        if len(data["Items"]) != 200:
            break
    raise ValueError("收藏分页不完整")


def context(q):
    meta = parse_nfo_metadata(Path(q.get("nfo") or "/dev/null"))
    glossary = build_job_glossary(meta, q.get("terms", ""), q.get("dictionary", True))
    return dict(number=meta["number"], actors=meta["actors"], glossary=glossary)


def safe_local(ref, opts):
    root = Path(opts["localRoot"])
    remote = PurePosixPath(opts["embyRoot"])
    origin = PurePosixPath(ref["path"])
    if not (
        remote.is_absolute()
        and origin.is_relative_to(remote)
        and root.is_absolute()
        and root.is_dir()
    ):
        raise ValueError()
    local = root / origin.relative_to(remote)
    if (
        not local.is_file()
        or local.is_symlink()
        or not local.resolve().is_relative_to(root.resolve())
        or local.stem != ref["name"]
    ):
        raise ValueError()
    return local
