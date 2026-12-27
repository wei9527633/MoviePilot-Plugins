"""Core pure logic for EmbySubRefiner (path mapping, NFO, glossary, badges, SRT validation)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

DEFAULT_JA_MODE = "quiet"

ASR_LABELS = {
    "quiet": "低声补漏（实验） · MOSS 优先 + 多路复听空档",
    "quad": "四路质量优先 · 三路 + ReazonSpeech 轻声补听",
    "triple": "三路复核 · Whisper + 日语 Qwen + MOSS",
    "gap": "保留 Whisper · 双路一致时补空档",
    "dual": "WhisperJAV 双路 · 日语 Qwen 优先",
    "moss": "WhisperJAV 双路 · MOSS 优先",
    "qwen": "WhisperJAV 单路 · 通用 Qwen",
    "whisper": "原版单路 · Whisper",
}


def effective_asr_mode(mode: Any, language: str) -> str:
    if language != "ja":
        return "whisper"
    value = str(mode or DEFAULT_JA_MODE).strip().lower()
    return value if value in ASR_LABELS else "whisper"


def ja_cache_name(stem: str, mode: str) -> str:
    suffix = "" if mode == "whisper" else f".{mode}"
    return f"{stem}{suffix}.ja.srt"


SUPPORTED_WHISPER_MODELS: List[str] = ["small", "large-v3-turbo", "medium", "large-v3"]
SUPPORTED_SOURCE_LANGUAGES: List[str] = ["ja", "auto", "en", "ko"]
_MEDIA_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".wmv", ".mov", ".ts", ".m2ts", ".flv", ".iso"}


def clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    """Safely convert val to int and clamp between [lo, hi]."""
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    """Safely convert val to float and clamp between [lo, hi]."""
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x))


def normalize_source_language(raw: Any, default: str = "ja") -> str:
    """Normalize ASR source language code (`ja` default, or `auto`, `en`, `ko`, etc.)."""
    s = str(raw or "").strip().lower()
    return s if s else default


def scan_manual_media_paths(
    raw_paths: Any,
    max_depth: int = 3,
    min_video_bytes: int = 10 * 1024 * 1024,
) -> List[Path]:
    """Expand user-supplied file/directory paths into unique local media files.

    Prefers `.strm` over raw video files when scanning a directory containing both.
    """
    if not raw_paths:
        return []
    if isinstance(raw_paths, (list, tuple, set)):
        entries = [str(x).strip() for x in raw_paths if str(x).strip()]
    else:
        entries = [ln.strip() for ln in re.split(r"[\r\n;]+", str(raw_paths)) if ln.strip()]

    found: List[Path] = []
    seen: Set[str] = set()

    def _add(p: Path) -> None:
        key = str(p)
        if key not in seen:
            seen.add(key)
            found.append(p)

    def _walk(dir_path: Path, depth: int) -> None:
        if depth > max_depth or not dir_path.is_dir():
            return
        try:
            children = sorted(dir_path.iterdir(), key=lambda x: x.name)
        except OSError:
            return
        strms = [c for c in children if c.is_file() and c.suffix.lower() == ".strm"]
        if strms:
            for s in strms:
                _add(s)
        else:
            for c in children:
                if c.is_file() and c.suffix.lower() in _MEDIA_VIDEO_EXTS:
                    try:
                        if c.stat().st_size >= min_video_bytes:
                            _add(c)
                    except OSError:
                        continue
        for c in children:
            if c.is_dir() and not c.name.startswith(".") and c.name.lower() not in ("extrafanart", "@eadir"):
                _walk(c, depth + 1)

    for raw in entries:
        p = Path(raw)
        if p.is_file():
            if p.suffix.lower() == ".strm" or p.suffix.lower() in _MEDIA_VIDEO_EXTS:
                _add(p)
        elif p.is_dir():
            _walk(p, 0)
    return found

_CHINESE_SUB_SUFFIX_RE = re.compile(r"(?:^|[-_\s.])(?:c|uc|ch|chs|cht|zh|sub)(?:[-_\s.]|$)", re.IGNORECASE)
_CRACK_MODEL_NAMES = ("LTX", "TECO", "TGP", "LADEN", "DCP", "JP", "AI")
_JAV_CODE_RE = re.compile(r"\b([A-Za-z]{2,8}-?\d{2,6}(?:[A-Za-z])?)\b")
_SRT_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}")
_GLOSSARY_SPLIT_RE = re.compile(r"\s*(?:->|=>|=)\s*")
_OPPOSITE_POS = {
    "top_left": "top_right",
    "top_right": "top_left",
    "bottom_left": "bottom_right",
    "bottom_right": "bottom_left",
}


def is_lan_url(url: str) -> bool:
    """Return True if URL targets localhost, .local, or a private RFC1918/loopback IP."""
    try:
        host = (urlparse(str(url or "").strip()).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".lan"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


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


def _replace_prefix(path_str: str, src_prefix: str, dst_prefix: str) -> str:
    p = str(path_str or "").replace("\\", "/").strip()
    sp = str(src_prefix or "").replace("\\", "/").rstrip("/")
    dp = str(dst_prefix or "").replace("\\", "/").rstrip("/")
    if not p:
        return ""
    if not sp:
        return p
    if p == sp:
        return dp or "/"
    if p.startswith(sp + "/"):
        rel = p[len(sp):]
        return f"{dp}{rel}" if dp else rel
    return p


def map_emby_to_local(emby_path: str, emby_prefix: str = "", local_prefix: str = "") -> str:
    """Translate an Emby item path to the local filesystem path inside the MP container."""
    return _replace_prefix(emby_path, emby_prefix, local_prefix)


def map_emby_to_115(emby_path: str, emby_prefix: str = "", cloud115_prefix: str = "") -> str:
    """Translate an Emby item path to its corresponding 115 cloud path."""
    mapped = _replace_prefix(emby_path, emby_prefix, cloud115_prefix)
    if mapped and not mapped.startswith("/"):
        mapped = "/" + mapped
    return mapped


def map_local_to_emby(local_path: str, local_prefix: str = "", emby_prefix: str = "") -> str:
    """Translate a local container path back to an Emby path."""
    return _replace_prefix(local_path, local_prefix, emby_prefix)


def extract_strm_url(strm_path: Path) -> str:
    """Read the first non-empty direct stream URL from a .strm file."""
    p = Path(strm_path)
    if not p.is_file():
        return ""
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s:
                return s
    except Exception:
        return ""
    return ""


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


def normalize_whisper_model(raw: Any, default: str = "small") -> str:
    """Allow preset or custom HuggingFace faster-whisper model IDs."""
    val = str(raw or "").strip()
    return val if val else default


def normalize_chat_completions_url(api_url: str) -> str:
    """Normalize an OpenAI-compatible base URL into its /chat/completions endpoint."""
    u = str(api_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1") or u.endswith("/openai"):
        return f"{u}/chat/completions"
    return f"{u}/v1/chat/completions"


def _load_jav_glossary_entries() -> Tuple[List[Tuple[str, str, str]], Dict[str, str]]:
    """Lazily import built-in glossary & actress map from JavOrganizer if installed."""
    builtin_terms: List[Tuple[str, str, str]] = []
    actress_map: Dict[str, str] = {}
    try:
        from app.plugins.javorganizer import translator as jav_tr  # type: ignore

        raw_glossary = (
            getattr(jav_tr, "SAKURA_BUILTIN_GLOSSARY", None)
            or getattr(jav_tr, "JAV_GLOSSARY", None)
            or ()
        )
        for item in raw_glossary:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                jp = str(item[0] or "").strip()
                zh = str(item[1] or "").strip()
                note = str(item[2] or "").strip() if len(item) >= 3 else ""
                if jp and zh:
                    builtin_terms.append((jp, zh, note))
        raw_act = getattr(jav_tr, "BUILTIN_ACTRESS_ZH", None) or {}
        if isinstance(raw_act, dict):
            actress_map = {str(k).strip(): str(v).strip() for k, v in raw_act.items() if k and v}
    except Exception:
        pass
    return builtin_terms, actress_map


def _lookup_dict_pack_actresses(db_paths: List[Path], names: List[str]) -> List[Tuple[str, str, str]]:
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


def _recover_actor_names(
    db_paths: List[Path], actors: List[str], texts: List[str]
) -> List[Tuple[str, str, str]]:
    """Use JavOrganizer's own tokenizer and name matching on an existing dictionary."""
    db = next((path for path in db_paths if path.is_file()), None)
    if not db or not any(texts):
        return []
    try:
        from app.plugins.javorganizer.dict_pack import TranslationDictPack  # type: ignore

        if not hasattr(TranslationDictPack, "lookup_actresses_in_text"):
            return []

        class ReadOnlyPack(TranslationDictPack):
            def _ensure_db_ready(self) -> None:
                # Only JavOrganizer may migrate or remove its legacy dictionary files.
                pass

        pack = ReadOnlyPack(cache_dir=db.parent, enabled=True, use_mp_proxy=False)
        pack.db_path = db
        return pack.lookup_actresses_in_text(texts, known_zh_actors=actors) or []
    except ImportError:
        return []
    except Exception as exc:
        # This optional integration must not interrupt a subtitle job.
        logging.getLogger(__name__).warning("JavOrganizer 姓名反查不可用，保留原有词表 (%s)", type(exc).__name__)
        return []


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
            Path("/config/plugins/JavOrganizer/translations/dict_pack.db"),
            Path("/config/plugins/JavOrganizer/dict_pack/dict_pack.db"),
        ]
        for jp, zh, note in _lookup_dict_pack_actresses(db_cands, actors):
            _add(jp, zh, note)
        # A translated NFO may retain Japanese names only in the original
        # title or synopsis. Only field zero gets JavOrganizer's title-tail
        # heuristic, so never promote a synopsis to the first slot.
        title = str(nfo_meta.get("original_title") or nfo_meta.get("title") or "").strip()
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


def infer_existing_badges(stem: str, movie_dir_name: str, nfo_meta: Dict[str, Any]) -> List[str]:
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
    elif "无码流出" in tags or "流出" in combined or re.search(r"(?:^|[-_\s.])(?:LEAK|UC|U)(?:$|[-_\s.])", combined):
        badges.append("流出")
    elif "无码" in tags or "无码" in combined:
        badges.append("无码")

    if "8K" in tags or re.search(r"(?:^|[-_\s.])8K(?:$|[-_\s.])", combined):
        badges.append("8K")
    elif "4K" in tags or re.search(r"(?:^|[-_\s.])4K(?:$|[-_\s.])", combined):
        badges.append("4K")

    return badges


def load_javorganizer_watermark_config(db_path: Path = Path("/config/user.db")) -> Dict[str, Any]:
    """Read JavOrganizer watermark style settings from MP v3 plugininstance table (read-only)."""
    cfg: Dict[str, Any] = {
        "watermark_style": "pill_row",
        "watermark_position": "top_left",
        "watermark_font": "pmzd",
        "watermark_custom_font": "",
        "watermark_thumb": True,
    }
    if not db_path.is_file():
        return cfg
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
        try:
            row = conn.execute(
                "SELECT config_data FROM plugininstance WHERE source_plugin_id = ? LIMIT 1",
                ("JavOrganizer",),
            ).fetchone()
            if row and row[0]:
                data = json.loads(row[0]) if isinstance(row[0], str) else row[0]
                if isinstance(data, dict):
                    for k in list(cfg.keys()):
                        if k in data and data[k] not in (None, ""):
                            cfg[k] = data[k]
        finally:
            conn.close()
    except Exception:
        pass
    return cfg


def _fallback_apply_badge(img: Any, badges: List[str], position: str = "top_left") -> Any:
    """Minimal Pillow badge fallback when JavOrganizer.artwork is not installed."""
    from PIL import Image, ImageDraw, ImageFont

    base = img.convert("RGBA")
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_size = max(14, int(min(w, h) * 0.06))
    font = None
    for fp in (
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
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
    cfg = jav_config or load_javorganizer_watermark_config()
    style = str(cfg.get("watermark_style") or "pill_row")
    pos = str(cfg.get("watermark_position") or "top_left")
    font_id = str(cfg.get("watermark_font") or "pmzd")
    custom_font = str(cfg.get("watermark_custom_font") or "")
    wm_thumb = bool(cfg.get("watermark_thumb", True))

    try:
        from app.plugins.javorganizer import artwork as jav_art  # type: ignore

        crop_fn = jav_art.crop_poster_from_cover
        wm_fn = lambda im, b, p: jav_art.apply_watermarks(
            im, b, style=style, position=p, font_id=font_id, custom_font=custom_font
        )
    except Exception:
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

    if poster_path.is_file():
        with Image.open(poster_path) as raw_poster:
            poster = raw_poster.convert("RGB")
        opp_pos = _OPPOSITE_POS.get(pos, "top_right")
        poster = wm_fn(poster, ["中字"], opp_pos)
        poster.save(poster_path, format="JPEG", quality=95)
        updated.append(poster_path)

    return updated


def sanitize_srt_text(srt_text: str) -> str:
    """Drop rare stray U+FFFD replacement-char blocks (<=5 chars and <3% of blocks) and re-index.

    Leaves heavily corrupted files untouched so validate_srt_text still rejects true mojibake.
    """
    text = str(srt_text or "")
    if "\ufffd" not in text:
        return text
    raw_blocks = re.split(r"\r?\n\r?\n", text.strip())
    if not raw_blocks:
        return text
    ufffd_count = text.count("\ufffd")
    max_allowed = max(1, min(5, int(len(raw_blocks) * 0.03)))
    if ufffd_count > max_allowed:
        return text

    clean_blocks: List[str] = []
    for b in raw_blocks:
        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        body = "\n".join(lines[2:])
        if "\ufffd" in body:
            stripped = body.replace("\ufffd", "").strip()
            if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", stripped):
                continue
            body = stripped
        clean_blocks.append(f"{len(clean_blocks) + 1}\n{lines[1]}\n{body}")
    return "\n\n".join(clean_blocks) + ("\n" if clean_blocks else "")


def validate_srt_text(srt_text: str) -> Tuple[bool, int, str]:
    """Validate generated SRT subtitle content. Returns (ok, segment_count, reason)."""
    text = str(srt_text or "")
    if not text.strip():
        return False, 0, "字幕内容为空"
    if "\ufffd" in text:
        return False, 0, "字幕包含乱码替换字符 (U+FFFD)"
    matches = _SRT_TIME_RE.findall(text)
    if not matches:
        return False, 0, "字幕缺少合法时间轴标记 (-->)"
    return True, len(matches), "ok"


def compute_migration_target(
    src_movie_dir: str,
    target_root: str,
) -> Optional[str]:
    """Compute `<target_root>/<movie_dir_name>` for full-folder migration.

    Returns None when target_root is empty or source is already inside target_root.
    """
    src = PurePosixPath(str(src_movie_dir or "").replace("\\", "/").rstrip("/"))
    root = str(target_root or "").replace("\\", "/").strip().rstrip("/")
    if not root or not src.name:
        return None
    src_str = str(src)
    if src_str == root or src_str.startswith(root + "/"):
        return None
    return f"{root}/{src.name}"


def should_process_favorite(
    item: Dict[str, Any],
    path_prefixes: List[str],
    processed_ids: Set[str],
    queued_ids: Set[str],
) -> bool:
    """Return True if an Emby favorited movie should be queued for subtitle refinement."""
    item_id = str(item.get("Id") or "").strip()
    if not item_id or item_id in processed_ids or item_id in queued_ids:
        return False
    itype = str(item.get("Type") or "").strip()
    if itype and itype != "Movie":
        return False
    item_path = str(item.get("Path") or "").replace("\\", "/").strip()
    if path_prefixes:
        if not item_path:
            return False
        if not any(
            item_path == pref.rstrip("/") or item_path.startswith(pref.rstrip("/") + "/")
            for pref in path_prefixes
        ):
            return False
    return True


def pending_115_key(entry: Dict[str, Any]) -> Tuple[str, str]:
    """Return canonical dedup key `(cloud_dir, file_name)` for a pending 115 upload entry."""
    cdir = str(entry.get("cloud_dir") or "").replace("\\", "/").rstrip("/")
    local_p = str(entry.get("local_path") or "")
    fname = str(entry.get("file_name") or (Path(local_p).name if local_p else "")).strip()
    return cdir, fname


def merge_pending_115_entries(
    existing: List[Dict[str, Any]],
    new_entries: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge new pending 115 upload entries into existing list, deduplicating by (cloud_dir, file_name)."""
    merged: List[Dict[str, Any]] = []
    index_by_key: Dict[Tuple[str, str], int] = {}
    for item in list(existing or []) + list(new_entries or []):
        if not isinstance(item, dict):
            continue
        k = pending_115_key(item)
        if not k[0] or not k[1]:
            continue
        if k in index_by_key:
            merged[index_by_key[k]] = dict(item)
        else:
            index_by_key[k] = len(merged)
            merged.append(dict(item))
    return merged


def prune_pending_115_entries(
    existing: List[Dict[str, Any]],
    succeeded_keys: Set[Tuple[str, str]],
) -> List[Dict[str, Any]]:
    """Remove entries whose `(cloud_dir, file_name)` key succeeded upload."""
    if not succeeded_keys:
        return [dict(x) for x in (existing or []) if isinstance(x, dict)]
    return [
        dict(x)
        for x in (existing or [])
        if isinstance(x, dict) and pending_115_key(x) not in succeeded_keys
    ]


def is_115_risk_error(err_text: str) -> bool:
    """Return True if an exception message indicates 115 rate-limit or OSS 403 block."""
    low = str(err_text or "").lower()
    return any(
        tok in low
        for tok in ("403", "accessdenied", "access denied", "风控", "冷却", "too many", "rate limit", "bucket policy")
    )
