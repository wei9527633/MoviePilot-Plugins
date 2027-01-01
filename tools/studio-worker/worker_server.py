#!/usr/bin/env python3
"""MOSS and Whisper LAN service for EmbySubRefiner. No client-provided paths or model endpoints."""

from __future__ import annotations

import difflib, zlib, math
from collections import Counter
import hashlib
import ipaddress
import json
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import hmac
import wave
from studio_moss_300 import bridge as studio_moss

TMP_DIR = BASE_DIR / "tmp"
LOG_DIR = BASE_DIR / "logs"
CHECKPOINT_DIR = TMP_DIR / "checkpoints"
CHECKPOINT_TTL_SEC = 72 * 3600
TMP_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("SUB_WORKER_HOST", "0.0.0.0")
PORT = int(os.environ.get("SUB_WORKER_PORT", "8081"))
DEFAULT_TRANSLATE_URL = os.environ.get("SAKURA_URL", "http://127.0.0.1:8080").rstrip(
    "/"
)
DEFAULT_TRANSLATE_MODEL = os.environ.get("SAKURA_MODEL", "Sakura-GalTransl-14B-v3.8")
DEFAULT_TRANSLATE_API_KEY = os.environ.get("SAKURA_API_KEY", "").strip()
SAKURA_START_SCRIPT = os.environ.get("SAKURA_START_SCRIPT", "").strip()
SAKURA_STOP_GRACE_SEC = int(os.environ.get("SAKURA_STOP_GRACE_SEC", "15"))


def _atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON to disk so power loss never leaves half-written state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


def prune_expired_checkpoints(base_dir: Path, ttl_sec: int = CHECKPOINT_TTL_SEC) -> int:
    """Delete checkpoint directories older than ttl_sec seconds."""
    if not base_dir.is_dir():
        return 0
    cutoff = time.time() - max(60, int(ttl_sec))
    removed = 0
    for child in list(base_dir.iterdir()):
        if not child.is_dir():
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except Exception:
            pass
    return removed


BATCH_SIZE = 18
CONTEXT_LINES = 3
MAX_GLOSSARY_PER_BATCH = 20

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
log = logging.getLogger("sub_worker")

_HALLUCINATION_RE = re.compile(
    r"^(?:ご視聴ありがとう(?:ございました|います)|チャンネル登録.*|高評価.*|"
    r"字幕(?:制作|提供|作成|を作成).*|サブタイトル.*|エンディング.*|"
    r"おやすみ(?:なさい)?[。、.!！?？…~\s]*|それではまた|次の動画で.*|見てくれてありがとう.*|"
    r"[♪♫★☆・。.、，,!！?？\-―—~〜\s]+)$"
)
_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_CHINESE_RE = re.compile(r"[\u4e00-\u9fff]")
_REPEAT_CHUNK_RE = re.compile(r"(.{2,12}?)\1{4,}")
_REPEAT_ZH_SHORT_RE = re.compile(r"([\u4e00-\u9fff]{2,8})\1{2,}")
_ACCENTED_LATIN_RE = re.compile(r"[\u00c0-\u024f]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z\u00c0-\u024f]+(?:'[A-Za-z]+)?")
_ALLOWED_LATIN_WORDS = {
    "ok",
    "okay",
    "av",
    "app",
    "vip",
    "dvd",
    "bd",
    "vr",
    "tv",
    "cm",
    "ng",
    "youtube",
    "youtuber",
    "prestige",
    "line",
    "twitter",
    "instagram",
    "tiktok",
    "sns",
    "cos",
    "cosplay",
    "sm",
    "ol",
    "jk",
    "jc",
    "jd",
    "ntr",
    "3p",
    "4k",
    "hd",
    "fhd",
    "uhd",
    "cd",
    "mp4",
    "srt",
    "hc",
    "s1",
    "moodyz",
    "ideapocket",
    "kawaii",
    "sod",
    "fanza",
    "dmm",
    "vr",
    "ai",
    "dj",
    "mc",
    "mv",
    "pv",
    "ed",
    "op",
}
_SINGLE_CHAR_REPEAT_RE = re.compile(r"([\u3040-\u30ff\u4e00-\u9fff])\1{3,}")
_PURE_MOAN_RE = re.compile(
    r"^[あぁアァんンはハふフうぅウゥいぃイィえぇエェおぉオォっッー〜～―—\-\u2014…・。、,!！?？\s]+$"
)
_SHORT_MOAN_RE = re.compile(
    r"^[あぁアァんンはハふフうぅウゥっッー〜～―—\-\u2014…・。、,!！?？\s]+$"
)
_VALID_SHORT_JP = {
    "うん",
    "ううん",
    "はい",
    "いいえ",
    "いいよ",
    "いや",
    "だめ",
    "ダメ",
    "すごい",
    "やばい",
}
_PERIODIC_SILENCE_HALLUCINATION_RE = re.compile(
    r"^(?:おやすみ(?:なさい)?|ありがとう(?:ございました|ございます)?|お疲れ様(?:でした)?|またね|バイバイ)$"
)
_STRIP_PUNCT_RE = re.compile(r"[\s。、，,!！?？…・\-―—~〜\"'「」『』（）()]+")
_LINE_PREFIX_RE = re.compile(r"^\s*(?:\[\d+\]|\d+[.)、])\s*")
_PROMPT_LEAK_RE = re.compile(
    r"(?:将下面的日文文本翻译成中文|将下面的字幕文本翻译成简体中文|根据以下术语表|"
    r"前文参考（不要输出前文）|后文参考（不要输出后文）|请严格保持输出行数)"
)
_PROMPT_PREFIX_STRIP_RE = re.compile(
    r"^\s*(?:将下面的日文文本翻译成中文|将下面的字幕文本翻译成简体中文)[：:\s]*"
)
_JP_SENT_END_RE = re.compile(r"[。！!？?…]$")
_JP_COMMA_END_RE = re.compile(r"[、，,]$")
_PROLONG_BAR_RE = re.compile(r"\u30fc+")
_FALLBACK_INTERJECTION_MAP = (
    ("うーん", "嗯…"),
    ("うん", "嗯"),
    ("あー", "啊…"),
    ("えー", "诶…"),
    ("おー", "哦…"),
    ("あ", "啊"),
    ("え", "诶"),
    ("お", "哦"),
    ("ん", "嗯"),
)
BUILTIN_SPOKEN_GLOSSARY: List[Tuple[str, str, str]] = [
    ("防護性電気", "静电", "听写常见同音听写误差"),
    ("初代研", "初体验", "听写常将初体験听写为此同音词"),
    ("初代券", "初体验", "听写常将初体験听写为此同音词"),
    ("招待券", "初体验", "成人对话语境下常为初体験同音误听"),
    ("やりちん", "炮王", "花心/海王，切勿译为处男"),
    ("ヤリチン", "炮王", "花心/海王，切勿译为处男"),
    ("フェラモード", "口交类", "成人片类型"),
    ("フェラモド", "口交类", "成人片类型"),
    ("フェラモノ", "口交类", "成人片类型"),
    ("手こけ", "手交", "听写常将手こき听写为手こけ"),
    ("手こき", "手交", ""),
    ("ドライブ", "兜风", "开车兜风"),
    ("チェックイン", "办入住", ""),
    ("レッツゴー", "走起", ""),
    ("響いてる", "有回音", "房间声音回响"),
    ("響く", "有回音", "房间声音回响"),
    ("スピード強", "爱飙车", "开车极快，否定句译为不爱飙车/开车不猛"),
    ("中3", "初三", "日本中学三年级即中国初三"),
    ("中2", "初二", "日本中学二年级即中国初二"),
    ("中1", "初一", "日本中学一年级即中国初一"),
    ("sex", "做爱", "口语场景自然中文化"),
    ("仮説の部分", "理论层面", "口语中指理论/假设部分"),
    ("ニューハーフ", "伪娘", "跨性别/伪娘语境统一译法"),
    ("ペニクリ", "伪娘肉棒", "伪娘/扶他语境专有词"),
    ("チンクリ", "伪娘肉棒", "伪娘/扶他语境专有词"),
    ("男の娘", "伪娘", ""),
    ("おとこの娘", "伪娘", ""),
    ("ケツマンコ", "屁眼", "肛交语境"),
    ("アナルデリバリー", "肛门快递", "统一译法，避免派送/外卖漂移"),
    ("アナルお菓子します", "把肛门借给您", "听写常将お貸しします误听为お菓子します"),
    ("おちんちゃん", "肉棒", "听写常将おちんちん误听为おちんちゃん"),
]


def normalize_chat_completions_url(api_url: str) -> str:
    """Normalize base URL to an OpenAI-compatible /chat/completions endpoint."""
    u = str(api_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1") or u.endswith("/openai"):
        return f"{u}/chat/completions"
    return f"{u}/v1/chat/completions"


def fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000.0)))
    hrs, rem = divmod(ms_total, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def build_srt(
    segments: List[Dict[str, Any]], text_key: str = "text", min_seconds: float = 0.3
) -> str:
    blocks: List[str] = []
    idx = 0
    for seg in segments:
        txt = str(seg.get(text_key) or "").strip()
        if not txt:
            continue
        idx += 1
        start = fmt_srt_time(float(seg.get("start", 0.0)))
        end = fmt_srt_time(
            max(float(seg.get("end", 0.0)), float(seg.get("start", 0.0)) + min_seconds)
        )
        blocks.append(f"{idx}\n{start} --> {end}\n{txt}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


_ZH_MOAN_RE = re.compile(
    r"^[啊嗯唔哈呼呜哦呃唉噢呀哇呵嘿哼嘶]+[——\-―ー〜～…!！?？。、，\s]*$"
)
_ZH_PERIODIC_ENDING_RE = re.compile(r"^(?:晚安|再见|拜拜|谢谢观看|感谢观看|辛苦了)$")
_AMBIGUOUS_PRONOUNS_RE = re.compile(
    r"(?:これ|それ|あれ|どれ|ここ|そこ|あそこ|私|俺|僕|君|あなた|彼|彼女|何|なに|どう|なぜ)"
)


def is_cacheable_short_phrase(jp_text: str) -> bool:
    """Return True if a short Japanese phrase is safe for intra-movie translation reuse."""
    core_txt = _STRIP_PUNCT_RE.sub("", str(jp_text or ""))
    if not (2 <= len(core_txt) <= 6):
        return False
    if not (_KANA_RE.search(core_txt) or _CHINESE_RE.search(core_txt)):
        return False
    if _AMBIGUOUS_PRONOUNS_RE.search(core_txt):
        return False
    return True


def _is_clean_cache_translation(zh_text: str) -> bool:
    z = str(zh_text or "").strip()
    if not z or "\ufffd" in z:
        return False
    if len(_STRIP_PUNCT_RE.sub("", z)) == 0 or len(z) > 12:
        return False
    if _KANA_RE.search(z):
        return False
    if _ZH_MOAN_RE.match(z):
        return False
    return True


def translate_segments_with_cache(
    segments: List[Dict[str, Any]],
    batch_size: int,
    context_window: int,
    translate_fn: Any,
    progress_cb: Any = None,
    cancel_ev: Optional[threading.Event] = None,
    source_lang: str = "ja",
    checkpoint_path: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Translate segments in batches while reusing clean intra-movie short-phrase translations and checkpoints."""
    total = len(segments)
    if total == 0:
        return segments, 0
    bs = max(1, int(batch_size))
    ctx_w = max(0, int(context_window))
    use_cache = (source_lang or "ja").strip().lower() == "ja"
    if use_cache and segments[0].get("studio_moss"):
        from studio_moss_300 import replies

        return replies.translate(
            segments,
            batch_size,
            context_window,
            translate_fn,
            progress_cb,
            cancel_ev,
            checkpoint_path,
            _atomic_write_json,
        )

    def cacheable(text):
        return is_cacheable_short_phrase(text) and not (
            segments
            and segments[0].get("studio_moss")
            and studio_moss.context_sensitive(text)
        )

    phrase_cache: Dict[str, str] = {}
    cache_hits = 0

    if checkpoint_path is not None and checkpoint_path.is_file():
        try:
            saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            saved_zh = saved.get("zh_list") or []
            if isinstance(saved_zh, list) and len(saved_zh) == total:
                for i, z in enumerate(saved_zh):
                    if isinstance(z, str) and z.strip():
                        segments[i]["zh"] = z.strip()
                saved_cache = saved.get("phrase_cache") or {}
                if isinstance(saved_cache, dict):
                    phrase_cache = {
                        str(k): str(v) for k, v in saved_cache.items() if k and v
                    }
                cache_hits = int(saved.get("cache_hits") or 0)
        except Exception:
            pass

    pending_indices: List[int] = []
    pending_srcs: List[str] = []
    pending_key_to_indices: Dict[str, List[int]] = {}

    def _save_ckpt() -> None:
        if checkpoint_path is None:
            return
        try:
            _atomic_write_json(
                checkpoint_path,
                {
                    "zh_list": [str(s.get("zh") or "") for s in segments],
                    "phrase_cache": phrase_cache,
                    "cache_hits": cache_hits,
                },
            )
        except Exception:
            pass

    def _flush_pending() -> None:
        if not pending_indices:
            return
        if cancel_ev and cancel_ev.is_set():
            raise RuntimeError("cancelled")
        first_idx = pending_indices[0]
        last_idx = pending_indices[-1]
        if ctx_w > 0:
            prev_zh = [
                str(segments[k].get("zh") or "").strip()
                for k in range(max(0, first_idx - ctx_w * 2), first_idx)
                if str(segments[k].get("zh") or "").strip()
            ][-ctx_w:]
            next_src = [
                str(segments[k].get("jp") or "").strip()
                for k in range(last_idx + 1, min(total, last_idx + 1 + ctx_w))
            ]
        else:
            prev_zh = []
            next_src = []
        if progress_cb:
            progress_cb(first_idx + 1, last_idx + 1, total)
        batch_zh = translate_fn(pending_srcs, prev_zh, next_src)
        for seg_idx, src_txt, zh_txt in zip(pending_indices, pending_srcs, batch_zh):
            zh_clean = str(zh_txt or "").strip()
            segments[seg_idx]["zh"] = zh_clean
            key = (
                _STRIP_PUNCT_RE.sub("", src_txt)
                if use_cache and cacheable(src_txt)
                else ""
            )
            if key and key in pending_key_to_indices:
                for dup_idx in pending_key_to_indices[key]:
                    segments[dup_idx]["zh"] = zh_clean
            if (
                key
                and _is_clean_cache_translation(zh_clean)
                and key not in phrase_cache
            ):
                phrase_cache[key] = zh_clean
        pending_indices.clear()
        pending_srcs.clear()
        pending_key_to_indices.clear()
        _save_ckpt()

    for idx in range(total):
        if cancel_ev and cancel_ev.is_set():
            raise RuntimeError("cancelled")
        if str(segments[idx].get("zh") or "").strip():
            continue
        src_txt = str(segments[idx].get("jp") or "").strip()
        if use_cache and cacheable(src_txt):
            key = _STRIP_PUNCT_RE.sub("", src_txt)
            if key in phrase_cache:
                segments[idx]["zh"] = phrase_cache[key]
                cache_hits += 1
                continue
            if key in pending_key_to_indices:
                pending_key_to_indices[key].append(idx)
                cache_hits += 1
                continue
            pending_key_to_indices[key] = []
        pending_indices.append(idx)
        pending_srcs.append(src_txt)
        if len(pending_indices) >= bs:
            _flush_pending()
    _flush_pending()
    return segments, cache_hits


def _clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x))


def is_lan_url(url: str) -> bool:
    """Return True if URL targets localhost, .local, or a private RFC1918/loopback IP."""
    try:
        host = (urlparse(str(url or "").strip()).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".local") or host.endswith(".lan"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def _http_json(
    url: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    api_key: str = "",
    proxy_url: str = "",
    timeout: float = 120.0,
) -> Dict[str, Any]:
    data = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    headers: Dict[str, str] = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if is_lan_url(url) or not proxy_url:
        handler = urllib.request.ProxyHandler({})
    else:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    opener = urllib.request.build_opener(handler)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def is_default_llm_healthy(timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(f"{DEFAULT_TRANSLATE_URL}/health", method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def normalize_glossary(raw_glossary: Any) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    seen = set()
    if isinstance(raw_glossary, list):
        for item in raw_glossary:
            jp = zh = note = ""
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                jp = str(item[0] or "").strip()
                zh = str(item[1] or "").strip()
                note = str(item[2] or "").strip() if len(item) >= 3 else ""
            elif isinstance(item, dict):
                jp = str(item.get("src") or item.get("jp") or "").strip()
                zh = str(item.get("dst") or item.get("zh") or "").strip()
                note = str(item.get("note") or item.get("info") or "").strip()
            if not jp or not zh or jp in seen:
                continue
            seen.add(jp)
            out.append((jp, zh, note))
    # Append low-priority built-in spoken & Whisper homophone glossary without overriding user entries
    for jp, zh, note in BUILTIN_SPOKEN_GLOSSARY:
        if jp not in seen:
            seen.add(jp)
            out.append((jp, zh, note))
    out.sort(key=lambda x: len(x[0]), reverse=True)
    return out


def match_batch_glossary(
    lines: List[str],
    glossary: List[Tuple[str, str, str]],
    limit: int = MAX_GLOSSARY_PER_BATCH,
) -> List[Tuple[str, str, str]]:
    if not glossary or not lines:
        return []
    joined = "\n".join(lines)
    matched: List[Tuple[str, str, str]] = []
    for jp, zh, note in glossary:
        if jp in joined:
            matched.append((jp, zh, note))
            if len(matched) >= limit:
                break
    return matched


def format_glossary(entries: List[Tuple[str, str, str]]) -> str:
    if not entries:
        return ""
    return "\n".join(
        f"{jp}->{zh} #{note}" if note else f"{jp}->{zh}" for jp, zh, note in entries
    )


def needs_retry_translation(jp: str, zh: str) -> bool:
    z = (zh or "").strip()
    if not z:
        return True
    if _PROMPT_LEAK_RE.search(z):
        return True
    if _REPEAT_CHUNK_RE.search(z):
        return True
    if _KANA_RE.search(jp):
        if len(_KANA_RE.findall(z)) >= 1:
            return True
    return False


def sanitize_zh_line(text: str, *, studio_source: str = "") -> str:
    """Clean prompt leaks, Japanese prolongation marks (ー), stray residual kana, and non-whitelisted Latin noise."""
    if not text:
        return ""
    s = str(text).replace("\ufffd", "").strip()
    if not s:
        return ""
    s = _PROMPT_PREFIX_STRIP_RE.sub("", s).strip()
    if _PROMPT_LEAK_RE.search(s):
        return ""
    # Replace Japanese katakana prolongation mark (U+30FC) with Chinese em-dash
    s = _PROLONG_BAR_RE.sub("——", s)
    # Convert or strip any leftover Japanese kana after retry
    if _KANA_RE.search(s):
        for k, v in _FALLBACK_INTERJECTION_MAP:
            if s.startswith(k) and (len(s) == len(k) or s[len(k)] in "，,。.！!？?、 "):
                s = v + s[len(k) :]
            s = re.sub(
                rf"(^|[\s，,。.！!？?、]){re.escape(k)}(?=$|[\s，,。.！!？?、])",
                rf"\1{v}",
                s,
            )
        s = _KANA_RE.sub("", s)
        s = re.sub(r"\s{2,}", " ", s)
        s = re.sub(r"([，,、])\s*([。.！!？?])", r"\2", s)
        s = re.sub(r"^[，,、\s]+", "", s)

    # Normalize common English spoken word before foreign-noise stripping
    s = re.sub(r"(?<![A-Za-z])sex(?![A-Za-z])", "做爱", s, flags=re.IGNORECASE)

    # Filter or strip stray Latin/accented foreign noise fragments from panting/hallucinated segments
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", s))
    protected = studio_moss.source_words(studio_source, _LATIN_WORD_RE)
    if not has_cjk:
        if not protected and _ACCENTED_LATIN_RE.search(s):
            return ""
        words = _LATIN_WORD_RE.findall(s)
        if words and any(
            w.casefold() not in protected and w.lower() not in _ALLOWED_LATIN_WORDS
            for w in words
        ):
            return ""
    else:

        def _keep_latin(m: re.Match[str]) -> str:
            w = m.group(0)
            if w.casefold() in protected:
                return w
            wl = w.lower()
            if len(w) == 1 and "A" <= w <= "Z":
                return w
            if _ACCENTED_LATIN_RE.search(w) or wl not in _ALLOWED_LATIN_WORDS:
                return ""
            return w

        s_clean = _LATIN_WORD_RE.sub(_keep_latin, s)
        if s_clean != s:
            s = re.sub(r"\s{2,}", " ", s_clean)
            s = re.sub(r"\s+([，,。.！!？?…、])", r"\1", s)
            s = re.sub(r"([，,、])\s*([。.！!？?…])", r"\2", s)
            s = re.sub(r"^[，,、\s]+|[，,、\s]+$", "", s)
            s = re.sub(r"\s*…+\s*$", lambda m: "…" if s.strip() != "…" else "", s)

        # Normalize ASCII half-width punctuation to full-width Chinese punctuation (preserve numeric 3.5 / 10:30 / 1,000)
        s_hw = re.sub(r"(?<!\d),(?!\d)|(?<=\d),(?!\d)|(?<!\d),(?=\d)", "，", s)
        s_hw = s_hw.replace("!", "！").replace("?", "？").replace(";", "；")
        s_hw = re.sub(r"(?<!\d):(?!\d)|(?<=\d):(?!\d)|(?<!\d):(?=\d)", "：", s_hw)
        if s_hw != s:
            s = re.sub(r"([，！？；：])\s+", r"\1", s_hw)

    if studio_source:
        s = re.sub(r"[，、,]+(?=[。！？])", "", s)
    stripped = s.strip()
    if stripped and not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", stripped):
        return ""
    return stripped


_REPEAT_ZH_2X_RE = re.compile(r"([\u4e00-\u9fff]{4,8})(?:[，,、\s]*)\1")


def collapse_repeats(text: str) -> str:
    if not text:
        return text
    s = str(text).replace("\ufffd", "")
    s = _REPEAT_CHUNK_RE.sub(lambda m: m.group(1) * 2, s)
    s = _REPEAT_ZH_SHORT_RE.sub(lambda m: m.group(1) * 2, s)
    s = _REPEAT_ZH_2X_RE.sub(r"\1", s)
    s = _SINGLE_CHAR_REPEAT_RE.sub(r"\1…", s)
    # Drop stray pure punctuation / lone non-CJK noise left after stripping U+FFFD
    stripped = s.strip()
    if stripped and not re.search(r"[\u3040-\u30ff\u4e00-\u9fffA-Za-z0-9]", stripped):
        return ""
    if "\ufffd" in str(text) and not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", stripped):
        return ""
    return stripped


def clean_model_lines(raw_text: str) -> List[str]:
    out: List[str] = []
    for raw_ln in (raw_text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        ln = _LINE_PREFIX_RE.sub("", ln).strip()
        ln = _PROMPT_PREFIX_STRIP_RE.sub("", ln).strip()
        if not ln or _PROMPT_LEAK_RE.search(ln):
            continue
        out.append(ln)
    return out


class ManagedLLMManager:
    """Optionally starts & stops a local llama-server via SAKURA_START_SCRIPT."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._started_by_worker = False

    def ensure_running(
        self, timeout_sec: int = 120, cancel_event: Optional[threading.Event] = None
    ) -> None:
        with self._lock:
            if is_default_llm_healthy(timeout=2.0):
                log.info(
                    "Default LLM server already running at %s", DEFAULT_TRANSLATE_URL
                )
                return
            if not SAKURA_START_SCRIPT:
                raise RuntimeError(
                    f"Default LLM server unreachable at {DEFAULT_TRANSLATE_URL} and SAKURA_START_SCRIPT is not set"
                )
            script = Path(SAKURA_START_SCRIPT)
            if not script.is_file():
                raise RuntimeError(f"LLM start script not found: {script}")
            log.info("Starting local LLM via %s ...", script)
            log_file = open(LOG_DIR / "llm_managed.log", "ab")
            self._proc = subprocess.Popen(
                ["/bin/bash", str(script)],
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                cwd=str(script.parent),
            )
            self._started_by_worker = True

        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Job cancelled while starting local LLM")
            if is_default_llm_healthy(timeout=2.0):
                log.info("Local LLM server is ready.")
                return
            with self._lock:
                if self._proc and self._proc.poll() is not None:
                    raise RuntimeError(
                        f"Local LLM exited unexpectedly with code {self._proc.returncode}"
                    )
            time.sleep(2.0)
        raise RuntimeError(
            f"Local LLM server did not become healthy within {timeout_sec}s"
        )

    def stop_if_owned(self) -> bool:
        with self._lock:
            if not self._started_by_worker or self._proc is None:
                return False
            proc = self._proc
            self._proc = None
            self._started_by_worker = False

        if proc.poll() is not None:
            return False
        log.info(
            "Queue empty; stopping worker-started LLM (pid=%s) to free memory...",
            proc.pid,
        )
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            return True
        except Exception as exc:
            log.warning("SIGTERM local LLM failed: %s", exc)
        for _ in range(15):
            if proc.poll() is not None:
                log.info("Local LLM stopped cleanly.")
                return True
            time.sleep(0.5)
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
        return True

    @property
    def started_by_worker(self) -> bool:
        with self._lock:
            return self._started_by_worker


def build_translation_prompts(
    lines: List[str],
    prev_zh: List[str],
    next_src: List[str],
    glossary_entries: List[Tuple[str, str, str]],
    source_lang: str = "ja",
    context_window: int = CONTEXT_LINES,
) -> Tuple[str, str]:
    """Build system & user prompts with bidirectional sliding context and glossary."""
    lang = (source_lang or "ja").strip().lower()
    if lang == "ja":
        sys_prompt = (
            "你是一个专业的日译中字幕翻译模型，能够结合上下文将日文口语流畅自然地翻译成地道简体中文对话字幕，"
            "正确使用人称代词，避免直接照搬英文单词（如 check in / let's go），"
            "日常及成人对白中 動画/ビデオ/映画 优先自然译为「片子/视频」而非生硬的「电影」，"
            "遇到口语连续重复的短语（即使只重复两次）也请自然凝练为一次表达，不要机械复读，"
            "去掉多余的日译中翻译腔与生硬句尾衔接词（如不必要的「的话」「感觉像」），"
            "中文标点统一使用全角（，。！？：），避免混入英文半角标点，"
            "自动忽略日文语音中偶发混入的无意义外语或拉丁字母噪音碎片，切勿原样照搬，"
            "可结合前后文修正明显的语音同音听写误差，但不可违背原意反转词义。"
            "严格保持输出行数与输入行数一致，每行对应翻译，不要输出序号、提示语或多余解释。\n"
            "风格参考（切勿输出参考内容）：\n"
            "ドライブ大好きです -> 我超喜欢兜风的\n"
            "全くスピード強じゃないですよ -> 我可一点都不爱飙车\n"
            "もうチェックインできる時間だから -> 已经到可以办入住的时间了\n"
            "ちょっと待って、ちょっと待って、ダメだってば！ -> 等等，别这样啦！\n"
            "なんかすごく恥ずかしい感じするんだけど -> 哎呀，总觉得好害羞啊\n"
            "そんなに見つめられたら、なんか変な気分になっちゃうよ -> 你这么盯着我看，我都快把持不住了"
        )
        task_label = "将下面的日文文本翻译成中文："
    else:
        sys_prompt = (
            "你是一个专业的多语种字幕翻译模型，能够结合上下文将台词流畅自然地翻译成简体中文，"
            "保持人物称谓、专业术语和情感语气连贯。"
            "请严格保持输出行数与输入行数一致，每行对应翻译，不要添加序号或多余解释。"
        )
        task_label = "将下面的字幕文本翻译成简体中文："

    user_parts: List[str] = []
    gloss_str = format_glossary(glossary_entries)
    if gloss_str:
        user_parts.append(f"根据以下术语表（可以为空）：\n{gloss_str}\n")
    if context_window > 0 and prev_zh:
        ctx_prev = "\n".join(prev_zh[-context_window:])
        user_parts.append(f"前文参考（不要输出前文）：\n{ctx_prev}\n")
    if context_window > 0 and next_src:
        ctx_next = "\n".join(next_src[:context_window])
        user_parts.append(f"后文参考（不要输出后文）：\n{ctx_next}\n")
    jp_block = "\n".join(lines)
    user_parts.append(f"{task_label}\n{jp_block}")
    return sys_prompt, "\n".join(user_parts)


def translate_chat_call(
    endpoint_url: str,
    model_name: str,
    api_key: str,
    lines: List[str],
    prev_zh: List[str],
    glossary_entries: List[Tuple[str, str, str]],
    next_src: Optional[List[str]] = None,
    source_lang: str = "ja",
    context_window: int = CONTEXT_LINES,
    max_retries: int = 3,
    proxy_url: str = "",
    temperature: float = 0.25,
    frequency_penalty: float = 0.12,
    timeout: float = 120.0,
) -> str:
    sys_prompt, user_prompt = build_translation_prompts(
        lines=lines,
        prev_zh=prev_zh,
        next_src=list(next_src or []),
        glossary_entries=glossary_entries,
        source_lang=source_lang,
        context_window=context_window,
    )
    jp_block = "\n".join(lines)
    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "top_p": 0.8,
        "frequency_penalty": frequency_penalty,
        "max_tokens": min(2048, max(192, len(jp_block) * 3 + 128)),
    }
    retries = max(0, min(10, int(max_retries)))
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            resp = _http_json(
                endpoint_url,
                method="POST",
                payload=payload,
                api_key=api_key,
                proxy_url=proxy_url,
                timeout=timeout,
            )
            choices = resp.get("choices") or []
            if not choices:
                raise RuntimeError("Empty LLM response choices")
            return str((choices[0].get("message") or {}).get("content") or "").strip()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                delay = (2**attempt) + random.uniform(0.1, 0.9)
                log.warning(
                    "LLM request failed (attempt %d/%d): %s; retrying in %.1fs...",
                    attempt + 1,
                    retries + 1,
                    exc,
                    delay,
                )
                time.sleep(delay)
    raise last_exc if last_exc else RuntimeError("LLM request failed")


def review_studio_lines(lines, glossary, remaining):
    """One deterministic call without preview, recursion or automatic retries."""
    raw = translate_chat_call(
        normalize_chat_completions_url(DEFAULT_TRANSLATE_URL),
        DEFAULT_TRANSLATE_MODEL, DEFAULT_TRANSLATE_API_KEY, lines, [],
        match_batch_glossary(lines, glossary), context_window=0,
        max_retries=0, temperature=0, timeout=min(15.0, remaining),
    )
    out = clean_model_lines(raw)
    if len(out) != len(lines) or any(
        needs_retry_translation(j, z) for j, z in zip(lines, out)
    ):
        return []
    return [sanitize_zh_line(z, studio_source=j) for j, z in zip(lines, out)]


def translate_batch_aligned(
    endpoint_url: str,
    model_name: str,
    api_key: str,
    lines: List[str],
    prev_zh: List[str],
    glossary: List[Tuple[str, str, str]],
    next_src: Optional[List[str]] = None,
    source_lang: str = "ja",
    context_window: int = CONTEXT_LINES,
    max_retries: int = 3,
    proxy_url: str = "",
    studio_names: bool = False,
) -> List[str]:
    if not lines:
        return []
    strict_line = studio_names and source_lang == "ja"
    # Sakura can translate the preview in place of the first cues, even with
    # the right line count. Apply this on recursive splits as well.
    next_ctx = [] if strict_line else list(next_src or [])
    matched = match_batch_glossary(lines, glossary)
    raw = translate_chat_call(
        endpoint_url,
        model_name,
        api_key,
        lines,
        prev_zh,
        matched,
        next_src=next_ctx,
        source_lang=source_lang,
        context_window=context_window,
        max_retries=max_retries,
        proxy_url=proxy_url,
    )
    out = clean_model_lines(raw)

    if len(out) != len(lines):
        if len(lines) == 1:
            # Take the last non-leaked line instead of blindly picking out[0] (which may be a leaked header)
            # Ambiguous Studio output must go through the isolated retry below.
            out = [""] if strict_line else [out[-1] if out else lines[0]]
        else:
            mid = len(lines) // 2
            # With very few target lines, omit distracting context on both child calls.
            small_group = strict_line and len(lines) <= 4
            if small_group:
                prev_zh, next_ctx, context_window = [], [], 0
            left = translate_batch_aligned(
                endpoint_url,
                model_name,
                api_key,
                lines[:mid],
                prev_zh,
                glossary,
                next_src=lines[mid:] + next_ctx,
                source_lang=source_lang,
                context_window=context_window,
                max_retries=max_retries,
                proxy_url=proxy_url,
                studio_names=studio_names,
            )
            right = translate_batch_aligned(
                endpoint_url,
                model_name,
                api_key,
                lines[mid:],
                prev_zh + left,
                glossary,
                next_src=next_ctx,
                source_lang=source_lang,
                context_window=context_window,
                max_retries=max_retries,
                proxy_url=proxy_url,
                studio_names=studio_names,
            )
            return left + right

    final: List[str] = []
    for idx, (jp, zh) in enumerate(zip(lines, out)):
        zh_clean = collapse_repeats(zh)
        isolated = False
        if source_lang == "ja" and needs_retry_translation(jp, zh_clean):
            try:
                if strict_line:
                    zh_clean = ""  # Let Studio review it if recovery fails.
                single_gloss = match_batch_glossary([jp], glossary, limit=8)
                single_prev = (
                    (prev_zh + final)[-context_window:] if context_window > 0 else []
                )
                single_next = (
                    (lines[idx + 1 :] + next_ctx)[:context_window]
                    if context_window > 0
                    else []
                )
                retry_raw = translate_chat_call(
                    endpoint_url,
                    model_name,
                    api_key,
                    [jp],
                    [] if strict_line else single_prev,
                    single_gloss,
                    next_src=[] if strict_line else single_next,
                    source_lang=source_lang,
                    context_window=0 if strict_line else context_window,
                    max_retries=min(2, max_retries),
                    proxy_url=proxy_url,
                    temperature=0.2,
                    frequency_penalty=0.25,
                )
                retry_lines = clean_model_lines(retry_raw)
                if retry_lines and (not strict_line or len(retry_lines) == 1):
                    cand = collapse_repeats(retry_lines[0])
                    if (
                        cand
                        and not _REPEAT_CHUNK_RE.search(cand)
                        and not _PROMPT_LEAK_RE.search(cand)
                    ):
                        if not strict_line or not needs_retry_translation(jp, cand):
                            zh_clean = cand
                            isolated = strict_line
            except Exception as exc:
                log.warning("Single-line retry failed: %s", exc)
        if strict_line:
            from studio_moss_300.replies import guard_command

            zh_clean = guard_command(jp, zh_clean, isolated)
        final.append(
            sanitize_zh_line(zh_clean, studio_source=jp if studio_names else "")
        )
    return final


WHISPER_CPP_MODELS_DIR = str(BASE_DIR.parent / "models/whisper")
DEFAULT_JA_INITIAL_PROMPT = ""
W_MODEL = Path(WHISPER_CPP_MODELS_DIR) / "ggml-large-v3-turbo.bin"
MODES = {"ja": "studio_moss", "en": "whisper", "ko": "whisper", "auto": "whisper"}


def modes():
    return (["studio_moss"] if studio_moss.ready() else []) + (
        ["whisper"] if W_MODEL.is_file() else []
    )


def _compute_rms_frames(audio: Any, sr: int = 16000, frame_ms: int = 50) -> List[float]:
    """Compute per-frame RMS energy without requiring a specific caller array type."""
    frame_len = max(1, int(sr * frame_ms / 1000))
    n = len(audio)
    if n <= 0:
        return []
    n_frames = n // frame_len
    if n_frames <= 0:
        try:
            import numpy as np

            arr = np.asarray(audio, dtype=np.float32)
            return [float(np.sqrt(np.mean(arr * arr)))]
        except Exception:
            return [0.0]
    try:
        import numpy as np

        arr = np.asarray(audio[: n_frames * frame_len], dtype=np.float32).reshape(
            n_frames, frame_len
        )
        return [float(x) for x in np.sqrt(np.mean(arr * arr, axis=1))]
    except Exception:
        import math

        rms: List[float] = []
        for i in range(n_frames):
            seg = audio[i * frame_len : (i + 1) * frame_len]
            rms.append(math.sqrt(sum(float(x) * float(x) for x in seg) / frame_len))
        return rms


def compute_active_energy_ratio(
    audio: Any, sr: int = 16000, rms_threshold: float = 0.015
) -> float:
    """Return fraction of 50ms frames whose RMS energy exceeds rms_threshold."""
    rms = _compute_rms_frames(audio, sr=sr, frame_ms=50)
    if not rms:
        return 0.0
    active = sum(1 for v in rms if v > rms_threshold)
    return active / len(rms)


def plan_silence_valley_chunks(
    audio: Any,
    sr: int = 16000,
    target_sec: float = 420.0,
    search_window_sec: float = 45.0,
    overlap_sec: float = 2.5,
    min_tail_sec: float = 60.0,
) -> List[Tuple[int, int]]:
    """Split long 16kHz mono PCM audio at lowest-energy silence valleys with overlap.

    Returns a list of (start_sample, end_sample) ranges covering the entire audio.
    """
    total = len(audio)
    if total <= 0:
        return []
    target_samples = max(1, int(round(target_sec * sr)))
    min_tail_samples = max(0, int(round(min_tail_sec * sr)))
    if total <= target_samples + min_tail_samples:
        return [(0, total)]

    frame_ms = 50
    frame_len = max(1, int(sr * frame_ms / 1000))
    rms = _compute_rms_frames(audio, sr=sr, frame_ms=frame_ms)
    n_frames = len(rms)

    # 5-frame moving average to prefer genuine quiet pauses over single-sample dips
    if n_frames >= 5:
        smooth: List[float] = []
        acc = sum(rms[:5])
        smooth.append(acc / 5.0)
        for i in range(5, n_frames):
            acc += rms[i] - rms[i - 5]
            smooth.append(acc / 5.0)
    else:
        smooth = list(rms)

    search_samples = max(0, int(round(search_window_sec * sr)))
    half_overlap = max(0, int(round(overlap_sec * sr / 2.0)))

    cut_points: List[int] = [0]
    pos = target_samples
    while pos < total - min_tail_samples:
        win_start = max(cut_points[-1] + max(frame_len, sr), pos - search_samples)
        win_end = min(total - max(frame_len, min_tail_samples), pos + search_samples)
        if win_end <= win_start or not smooth:
            best_cut = min(total, pos)
        else:
            f_start = max(0, min(len(smooth) - 1, win_start // frame_len))
            f_end = max(
                f_start + 1, min(len(smooth), (win_end + frame_len - 1) // frame_len)
            )
            best_idx = f_start
            best_val = smooth[f_start]
            for idx in range(f_start + 1, f_end):
                val = smooth[idx]
                if val < best_val:
                    best_val = val
                    best_idx = idx
            # Center of the 5-frame moving window (offset +2 frames)
            center_frame = min(n_frames - 1, best_idx + (2 if n_frames >= 5 else 0))
            best_cut = min(total, max(0, center_frame * frame_len + frame_len // 2))
        if best_cut <= cut_points[-1] or (total - best_cut) < min_tail_samples:
            break
        cut_points.append(best_cut)
        pos = best_cut + target_samples

    cut_points.append(total)
    chunks: List[Tuple[int, int]] = []
    for i in range(len(cut_points) - 1):
        base_s, base_e = cut_points[i], cut_points[i + 1]
        s = 0 if i == 0 else max(0, base_s - half_overlap)
        e = total if i == len(cut_points) - 2 else min(total, base_e + half_overlap)
        chunks.append((s, e))
    return chunks


def _norm_seg_text(text: str) -> str:
    return re.sub(
        r"[\s。、，,!！?？…・\-―—~〜\"'「」『』（）()]+", "", str(text or "")
    ).lower()


def _text_similarity(a: str, b: str) -> float:
    na, nb = _norm_seg_text(a), _norm_seg_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        short_len = min(len(na), len(nb))
        long_len = max(len(na), len(nb))
        if short_len >= 2 and (short_len / long_len) >= 0.45:
            return max(0.8, short_len / long_len)
        return short_len / long_len
    return difflib.SequenceMatcher(None, na, nb).ratio()


def merge_chunk_segments(
    existing: List[Dict[str, Any]],
    incoming: List[Dict[str, Any]],
    overlap_sec: float = 3.0,
) -> List[Dict[str, Any]]:
    """Merge segments from consecutive overlapping chunks, deduplicating boundary repeats."""
    if not existing:
        return [dict(s) for s in incoming]
    if not incoming:
        return [dict(s) for s in existing]

    merged = [dict(s) for s in existing]
    boundary_end = max(float(s.get("end", 0.0)) for s in merged)
    window_start = boundary_end - max(1.0, overlap_sec + 1.0)

    tail_indices = [
        i for i, s in enumerate(merged) if float(s.get("end", 0.0)) >= window_start
    ]
    for seg in incoming:
        s_start = float(seg.get("start", 0.0))
        s_end = float(seg.get("end", s_start))
        s_txt = str(seg.get("text") or "").strip()
        if not s_txt:
            continue

        matched_idx: Optional[int] = None
        if s_start <= boundary_end + 1.5:
            best_sim = 0.0
            for idx in tail_indices:
                prev = merged[idx]
                p_start = float(prev.get("start", 0.0))
                p_end = float(prev.get("end", p_start))
                overlaps_time = (min(p_end, s_end) - max(p_start, s_start)) >= -0.3
                close_start = abs(s_start - p_start) <= 1.5
                if not (overlaps_time or close_start):
                    continue
                sim = _text_similarity(str(prev.get("text") or ""), s_txt)
                if sim >= 0.55 and sim > best_sim:
                    best_sim = sim
                    matched_idx = idx

        if matched_idx is not None:
            prev = merged[matched_idx]
            prev_len = len(_norm_seg_text(str(prev.get("text") or "")))
            cur_len = len(_norm_seg_text(s_txt))
            if cur_len > prev_len:
                merged[matched_idx] = dict(seg)
            continue

        new_idx = len(merged)
        merged.append(dict(seg))
        if s_end >= window_start:
            tail_indices.append(new_idx)

    merged.sort(key=lambda x: (float(x.get("start", 0.0)), float(x.get("end", 0.0))))
    return merged


def _opt_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


_PROB_META_KEYS = (
    "avg_prob",
    "avg_logprob",
    "low_prob_ratio",
    "no_speech_prob",
    "compression_ratio",
)


def _copy_prob_meta(src: Dict[str, Any], dst: Dict[str, Any]) -> Dict[str, Any]:
    for key in _PROB_META_KEYS:
        val = _opt_float(src.get(key))
        if val is not None:
            dst[key] = round(val, 4)
    return dst


def _extract_whispercpp_segments(ctx: Any, res_segs: Any) -> List[Dict[str, Any]]:
    """Extract segments with token-level probability metadata from pywhispercpp context."""
    out: List[Dict[str, Any]] = []
    if ctx is not None:
        try:
            import _pywhispercpp as pw

            n_segs = int(pw.whisper_full_n_segments(ctx))
            eot_id = int(pw.whisper_token_eot(ctx))
            for i in range(n_segs):
                t0 = float(pw.whisper_full_get_segment_t0(ctx, i)) / 100.0
                t1 = float(pw.whisper_full_get_segment_t1(ctx, i)) / 100.0
                raw_bytes = pw.whisper_full_get_segment_text(ctx, i)
                text = (
                    raw_bytes.decode("utf-8", errors="replace").strip()
                    if isinstance(raw_bytes, (bytes, bytearray))
                    else str(raw_bytes or "").strip()
                )
                item: Dict[str, Any] = {"start": t0, "end": t1, "text": text}
                probs: List[float] = []
                plogs: List[float] = []
                n_toks = int(pw.whisper_full_n_tokens(ctx, i))
                for j in range(n_toks):
                    td = pw.whisper_full_get_token_data(ctx, i, j)
                    if int(getattr(td, "id", 0)) >= eot_id:
                        continue
                    p_raw = _opt_float(getattr(td, "p", None))
                    if p_raw is None:
                        continue
                    p = max(1e-6, min(1.0, p_raw))
                    plog_raw = _opt_float(getattr(td, "plog", None))
                    plog = (
                        plog_raw
                        if (plog_raw is not None and plog_raw <= 0.0)
                        else math.log(p)
                    )
                    probs.append(p)
                    plogs.append(plog)
                if plogs:
                    avg_logprob = sum(plogs) / len(plogs)
                    item["avg_logprob"] = round(avg_logprob, 4)
                    item["avg_prob"] = round(math.exp(max(-20.0, avg_logprob)), 4)
                    item["low_prob_ratio"] = round(
                        sum(1 for p in probs if p < 0.25) / len(probs), 4
                    )
                elif res_segs and i < len(res_segs):
                    fb_prob = _opt_float(getattr(res_segs[i], "probability", None))
                    if fb_prob is not None:
                        item["avg_prob"] = round(max(0.0, min(1.0, fb_prob)), 4)
                out.append(item)
            return out
        except Exception:
            pass

    for seg in res_segs or []:
        item = {
            "start": float(seg.t0) / 100.0,
            "end": float(seg.t1) / 100.0,
            "text": str(seg.text or "").strip(),
        }
        fb_prob = _opt_float(getattr(seg, "probability", None))
        if fb_prob is not None:
            item["avg_prob"] = round(max(0.0, min(1.0, fb_prob)), 4)
        out.append(item)
    return out


def _chunk_dropped_ratio(raw_segs: List[Dict[str, Any]]) -> Tuple[int, float]:
    raw_count = len(raw_segs)
    if raw_count == 0:
        return 0, 0.0
    clean_count = len(filter_segments(raw_segs))
    return clean_count, (raw_count - clean_count) / raw_count


def evaluate_chunk_health(
    raw_segs: List[Dict[str, Any]],
    chunk_duration: float,
    active_energy_ratio: float,
) -> Tuple[bool, str, float]:
    """Evaluate a chunk's transcription quality and return (is_healthy, reason, score)."""
    raw_count = len(raw_segs)
    clean_count, dropped_ratio = _chunk_dropped_ratio(raw_segs)
    low_conf_cnt = sum(1 for s in raw_segs if is_low_confidence_hallucination(s))
    low_conf_ratio = low_conf_cnt / raw_count if raw_count else 0.0

    # Measure consecutive repetition runs instead of global chunk-wide uniqueness.
    # Ignore short pure-moan tokens (<=4 chars filtered out in milliseconds) when measuring max_substantive_run
    # so normal AV gasps/interjections do not trigger costly redundant Whisper retries.
    norm_texts: List[str] = []
    substantive_texts: List[str] = []
    for s in raw_segs:
        raw_t = str(s.get("text") or "").strip()
        nt = _norm_seg_text(raw_t)
        if not nt:
            continue
        norm_texts.append(nt)
        if not (len(nt) <= 4 and is_hallucination(raw_t)):
            substantive_texts.append(nt)
    unique_count = len(set(norm_texts))
    consec_dups = 0
    for i in range(1, len(norm_texts)):
        if norm_texts[i] == norm_texts[i - 1]:
            consec_dups += 1
    consecutive_dup_ratio = consec_dups / len(norm_texts) if norm_texts else 0.0

    max_substantive_run = 1 if substantive_texts else 0
    cur_run = 1 if substantive_texts else 0
    for i in range(1, len(substantive_texts)):
        if substantive_texts[i] == substantive_texts[i - 1]:
            cur_run += 1
            if cur_run > max_substantive_run:
                max_substantive_run = cur_run
        else:
            cur_run = 1

    over_25_cnt = sum(
        1
        for s in raw_segs
        if (float(s.get("end", 0.0)) - float(s.get("start", 0.0))) > 25.0
    )
    over_35_cnt = sum(
        1
        for s in raw_segs
        if (float(s.get("end", 0.0)) - float(s.get("start", 0.0))) > 35.0
    )

    # Composite quality score heavily penalizing high drop rate, consecutive repeats, low confidence, and overlong hallucinations
    score = (
        clean_count * (1.0 - dropped_ratio)
        + unique_count * 0.4
        - dropped_ratio * 80.0
        - consecutive_dup_ratio * 40.0
        - min(60.0, max(0, max_substantive_run - 5) * 1.2)
        - low_conf_ratio * 35.0
        - over_25_cnt * 12.0
        - over_35_cnt * 25.0
    )

    min_expected = max(2, int(chunk_duration / 180.0))
    if (
        chunk_duration >= 120.0
        and active_energy_ratio >= 0.15
        and clean_count < min_expected
    ):
        return (
            False,
            f"low_yield({clean_count}<{min_expected},energy={active_energy_ratio:.2f})",
            score,
        )
    if raw_count >= 10 and low_conf_ratio >= 0.65:
        return (
            False,
            f"low_conf(ratio={low_conf_ratio:.2f},drop={dropped_ratio:.2f})",
            score,
        )
    if raw_count >= 10 and (
        dropped_ratio >= 0.72
        or consecutive_dup_ratio >= 0.65
        or max_substantive_run >= 25
    ):
        return (
            False,
            f"high_repeat(drop={dropped_ratio:.2f},cdup={consecutive_dup_ratio:.2f},run={max_substantive_run})",
            score,
        )
    if over_35_cnt >= 1:
        return False, f"overlong(gt25={over_25_cnt},gt35={over_35_cnt})", score
    return True, "ok", score


def resolve_firered_vad_onnx() -> Optional[Path]:
    """Locate optional FireRedVAD ONNX model without adding hard runtime dependencies."""
    cands: List[Path] = []
    env_p = os.environ.get("FIRERED_VAD_ONNX", "").strip()
    if env_p:
        cands.append(Path(env_p))
    cands.append(BASE_DIR / "models" / "fire_red_vad.onnx")
    if WHISPER_CPP_MODELS_DIR:
        cands.append(Path(WHISPER_CPP_MODELS_DIR).parent / "vad" / "fire_red_vad.onnx")
    for p in cands:
        if p.is_file():
            return p
    return None


def _build_mel_filterbank_numpy(
    sr: int = 16000,
    n_fft: int = 512,
    n_mels: int = 80,
    f_low: float = 20.0,
    f_high: float = 0.0,
) -> Any:
    import numpy as np

    if f_high <= 0.0:
        f_high = sr / 2.0
    else:
        f_high = min(f_high, sr / 2.0)

    def _hz_to_mel(f: float) -> float:
        return 1127.0 * math.log1p(f / 700.0)

    def _mel_to_hz(m: float) -> float:
        return 700.0 * (math.exp(m / 1127.0) - 1.0)

    n_bins = n_fft // 2 + 1
    fft_freqs = np.linspace(0.0, sr / 2.0, n_bins, dtype=np.float32)
    mel_low = _hz_to_mel(f_low)
    mel_high = _hz_to_mel(f_high)
    mel_pts = np.linspace(mel_low, mel_high, n_mels + 2, dtype=np.float32)
    hz_pts = np.array([_mel_to_hz(float(m)) for m in mel_pts], dtype=np.float32)
    fb = np.zeros((n_mels, n_bins), dtype=np.float32)
    for m in range(n_mels):
        left, center, right = hz_pts[m], hz_pts[m + 1], hz_pts[m + 2]
        if center > left:
            up = (fft_freqs - left) / (center - left)
            fb[m] = np.where((fft_freqs >= left) & (fft_freqs <= center), up, fb[m])
        if right > center:
            down = (right - fft_freqs) / (right - center)
            fb[m] = np.where((fft_freqs >= center) & (fft_freqs <= right), down, fb[m])
    return fb


def _extract_kaldi_fbank_numpy(
    audio_f32: Any, sr: int = 16000, feat_dim: int = 80
) -> Any:
    """Pure-numpy Kaldi-compatible 80-bin log-Mel fbank (no kaldi_native_fbank needed)."""
    import numpy as np

    pcm = np.asarray(audio_f32, dtype=np.float32).reshape(-1) * 32768.0
    frame_len = int(round(sr * 0.025))  # 400
    frame_shift = int(round(sr * 0.010))  # 160
    if len(pcm) < frame_len:
        return np.zeros((0, feat_dim), dtype=np.float32)
    n_frames = 1 + (len(pcm) - frame_len) // frame_shift
    strides = (pcm.strides[0] * frame_shift, pcm.strides[0])
    frames = np.lib.stride_tricks.as_strided(
        pcm, shape=(n_frames, frame_len), strides=strides
    ).copy()
    frames -= frames.mean(axis=1, keepdims=True)
    # Pre-emphasis 0.97 matching Kaldi default
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] *= 1.0 - 0.97
    # Povey window: hanning^0.85
    win = np.power(
        0.5
        - 0.5
        * np.cos(
            2.0 * np.pi * np.arange(frame_len, dtype=np.float32) / (frame_len - 1)
        ),
        0.85,
    )
    frames *= win[None, :]
    n_fft = 512
    spec = np.fft.rfft(frames, n=n_fft, axis=1)
    power = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)
    fb = _build_mel_filterbank_numpy(
        sr=sr, n_fft=n_fft, n_mels=feat_dim, f_low=20.0, f_high=0.0
    )
    mel = np.matmul(power, fb.T)
    mel = np.maximum(mel, np.finfo(np.float32).eps)
    return np.log(mel).astype(np.float32)


class _FireRedVadGate:
    """Lazy streaming ONNX FireRedVAD gate used ONLY when a chunk fails health check."""

    def __init__(self, onnx_path: Path) -> None:
        import numpy as np
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(
            str(onnx_path), so, providers=["CPUExecutionProvider"]
        )
        meta = self._sess.get_modelmeta().custom_metadata_map
        self._sr = int(meta.get("sample_rate", "16000"))
        self._feat_dim = int(meta.get("feat_dim", "80"))
        self._num_caches = int(meta.get("num_caches", "8"))
        self._cache_channels = int(meta.get("cache_channels", "128"))
        self._cache_length = int(meta.get("cache_length", "19"))
        self._neg_mean = np.array(
            [float(x) for x in meta["neg_mean"].split(",")], dtype=np.float32
        )
        self._inv_stddev = np.array(
            [float(x) for x in meta["inv_stddev"].split(",")], dtype=np.float32
        )

    def detect_probs(self, audio_f32: Any) -> Any:
        import numpy as np

        feats = _extract_kaldi_fbank_numpy(
            audio_f32, sr=self._sr, feat_dim=self._feat_dim
        )
        if len(feats) == 0:
            return np.zeros((0,), dtype=np.float32)
        feats = (feats + self._neg_mean) * self._inv_stddev
        caches = np.zeros(
            (self._num_caches, 1, self._cache_channels, self._cache_length),
            dtype=np.float32,
        )
        probs = np.zeros((len(feats),), dtype=np.float32)
        for i in range(len(feats)):
            feat_in = feats[i : i + 1][None, :, :]
            out_p, caches = self._sess.run(None, {"feat": feat_in, "caches_in": caches})
            probs[i] = float(out_p[0, 0, 0])
        return probs

    def speech_ratio(self, audio_f32: Any, threshold: float = 0.40) -> float:
        import numpy as np

        probs = self.detect_probs(audio_f32)
        if len(probs) == 0:
            return 0.0
        return float(np.mean(probs >= threshold))


def should_skip_retry_by_vad(
    reason: str, vad_speech: Optional[float], base_dropped: float
) -> bool:
    """Skip pointless retries on chunks dominated by non-speech noise/breathing."""
    if vad_speech is None:
        return False
    if reason.startswith("low_yield") and vad_speech < 0.08:
        return True
    if reason.startswith("high_repeat") and vad_speech < 0.12 and base_dropped >= 0.72:
        return True
    return False


def _whispercpp_chunk_emit(obj: Dict[str, Any]) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def load_whisper_chunk_checkpoint(
    ckpt_path: Path,
    chunk_ranges: List[Tuple[int, int]],
) -> Tuple[int, List[Dict[str, Any]]]:
    """Load saved whisper chunk progress if chunk_ranges match exactly."""
    if not ckpt_path.is_file():
        return 0, []
    try:
        data = json.loads(ckpt_path.read_text(encoding="utf-8"))
        saved_ranges = [tuple(x) for x in (data.get("chunk_ranges") or [])]
        expected_ranges = [(int(s), int(e)) for s, e in chunk_ranges]
        if saved_ranges != expected_ranges:
            return 0, []
        completed = int(data.get("completed_chunks") or 0)
        merged = list(data.get("merged_segments") or [])
        if completed <= 0 or completed > len(expected_ranges):
            return 0, []
        return completed, merged
    except Exception:
        return 0, []


def run_whispercpp_worker(
    audio_path: str,
    model_name: str,
    models_dir: str,
    lang: Optional[str] = None,
    checkpoint_dir: Optional[str] = None,
) -> int:
    """Subprocess entry point: single Metal model load + silence-valley chunking + auto-retry."""
    import av
    import numpy as np
    from pywhispercpp.model import Model

    container = av.open(audio_path)
    resampler = av.audio.resampler.AudioResampler(
        format="fltp", layout="mono", rate=16000
    )
    chunks_pcm = []
    for frame in container.decode(audio=0):
        for r in resampler.resample(frame):
            chunks_pcm.append(r.to_ndarray()[0])
    container.close()
    if not chunks_pcm:
        _whispercpp_chunk_emit(
            {"type": "meta", "duration": 0.0, "language": lang or "auto", "chunks": 0}
        )
        return 0

    audio = np.concatenate(chunks_pcm).astype(np.float32)
    sr = 16000
    duration = len(audio) / float(sr)

    target_sec = _clamp_float(
        os.environ.get("WHISPERCPP_CHUNK_TARGET_SEC"), 420.0, 15.0, 1800.0
    )
    search_win_sec = _clamp_float(
        os.environ.get("WHISPERCPP_CHUNK_WINDOW_SEC"), 45.0, 0.0, 180.0
    )
    overlap_sec = _clamp_float(
        os.environ.get("WHISPERCPP_CHUNK_OVERLAP_SEC"), 2.5, 0.0, 10.0
    )
    min_tail_sec = _clamp_float(
        os.environ.get("WHISPERCPP_CHUNK_MIN_TAIL_SEC"), 60.0, 5.0, 300.0
    )

    chunk_ranges = plan_silence_valley_chunks(
        audio,
        sr=sr,
        target_sec=target_sec,
        search_window_sec=search_win_sec,
        overlap_sec=overlap_sec,
        min_tail_sec=min_tail_sec,
    )
    _whispercpp_chunk_emit(
        {
            "type": "meta",
            "duration": round(duration, 3),
            "language": lang or "auto",
            "chunks": len(chunk_ranges),
        }
    )

    os.makedirs(models_dir, exist_ok=True)
    model = Model(
        model_name,
        models_dir=models_dir,
        redirect_whispercpp_logs_to=os.devnull,
        no_context=True,
        no_speech_thold=0.65,
        print_progress=False,
        print_realtime=False,
    )

    if not lang:
        # Pick the first window with sustained speech energy instead of an intro gap.
        window = sr * 20
        candidates = [
            audio[i : i + window] for i in range(0, min(len(audio), sr * 180), window)
        ]
        sample = max(candidates, key=lambda a: float(np.mean(np.abs(a))))
        lang = model.auto_detect_language(sample)[0][0]
        _whispercpp_chunk_emit(dict(type="language", language=lang))
    base_params: Dict[str, Any] = {
        "no_context": True,
        "entropy_thold": 2.4,
        "logprob_thold": -1.0,
        "no_speech_thold": 0.65,
        "temperature": 0.0,
        "temperature_inc": 0.2,
        "suppress_non_speech_tokens": True,
        "beam_search": {"beam_size": 5, "patience": -1.0},
    }
    if lang:
        base_params["language"] = lang
        if str(lang).strip().lower() == "ja" and DEFAULT_JA_INITIAL_PROMPT:
            base_params["initial_prompt"] = DEFAULT_JA_INITIAL_PROMPT

    def _run_once(chunk_audio: Any, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        res_segs = model.transcribe(chunk_audio, extract_probability=True, **params)
        return _extract_whispercpp_segments(getattr(model, "_ctx", None), res_segs)

    ckpt_file: Optional[Path] = (
        (Path(checkpoint_dir) / "whisper_chunks.json") if checkpoint_dir else None
    )
    start_chunk_idx = 0
    merged_all: List[Dict[str, Any]] = []
    if ckpt_file is not None:
        start_chunk_idx, merged_all = load_whisper_chunk_checkpoint(
            ckpt_file, chunk_ranges
        )
        if start_chunk_idx > 0:
            _whispercpp_chunk_emit(
                {
                    "type": "chunk_resumed",
                    "completed": start_chunk_idx,
                    "total": len(chunk_ranges),
                    "merged_segs": len(merged_all),
                }
            )
            if start_chunk_idx >= len(chunk_ranges):
                for sg in merged_all:
                    _whispercpp_chunk_emit({"type": "seg", **sg})
                return 0

    vad_gate: Optional[Any] = None
    vad_gate_attempted = False

    def _get_vad_speech_ratio(seg_audio: Any) -> Optional[float]:
        nonlocal vad_gate, vad_gate_attempted
        if not vad_gate_attempted:
            vad_gate_attempted = True
            onnx_p = resolve_firered_vad_onnx()
            if onnx_p is not None:
                try:
                    vad_gate = _FireRedVadGate(onnx_p)
                except Exception as exc:
                    _whispercpp_chunk_emit(
                        {
                            "type": "warn",
                            "index": 0,
                            "message": f"FireRedVAD load failed: {exc}",
                        }
                    )
                    vad_gate = None
        if vad_gate is None:
            return None
        try:
            return vad_gate.speech_ratio(seg_audio, threshold=0.40)
        except Exception as exc:
            _whispercpp_chunk_emit(
                {
                    "type": "warn",
                    "index": 0,
                    "message": f"FireRedVAD inference failed: {exc}",
                }
            )
            return None

    for idx in range(start_chunk_idx, len(chunk_ranges)):
        s_idx, e_idx = chunk_ranges[idx]
        offset_sec = s_idx / float(sr)
        chunk_audio = audio[s_idx:e_idx]
        chunk_dur = len(chunk_audio) / float(sr)
        active_ratio = compute_active_energy_ratio(chunk_audio, sr=sr)
        _whispercpp_chunk_emit(
            {
                "type": "chunk_start",
                "index": idx + 1,
                "total": len(chunk_ranges),
                "start": round(offset_sec, 3),
                "end": round(e_idx / float(sr), 3),
                "energy_ratio": round(active_ratio, 3),
            }
        )

        best_segs = _run_once(chunk_audio, base_params)
        _, base_dropped = _chunk_dropped_ratio(best_segs)
        _best_dropped = base_dropped
        healthy, reason, best_score = evaluate_chunk_health(
            best_segs, chunk_dur, active_ratio
        )
        chosen_mode = "primary"

        if not healthy:
            if reason.startswith("low_yield") or reason.startswith("high_repeat"):
                vad_speech = _get_vad_speech_ratio(chunk_audio)
                if should_skip_retry_by_vad(reason, vad_speech, base_dropped):
                    _whispercpp_chunk_emit(
                        {
                            "type": "vad_skip_retry",
                            "index": idx + 1,
                            "total": len(chunk_ranges),
                            "reason": reason,
                            "vad_speech": round(float(vad_speech or 0.0), 3),
                        }
                    )
                    healthy = True  # preserve primary without wasting retry compute
            retries: List[Tuple[str, Dict[str, Any]]] = []
            if not healthy and reason.startswith("low_yield"):
                low_p = dict(base_params)
                low_p.pop("beam_search", None)
                low_p["greedy"] = {"best_of": 1}
                low_p["no_speech_thold"] = 0.95
                low_p["logprob_thold"] = -2.0
                low_p["temperature"] = 0.2
                low_p["temperature_inc"] = 0.2
                retries.append(("relax_no_speech", low_p))
            elif not healthy:
                rep_p = dict(base_params)
                rep_p.pop("beam_search", None)
                rep_p["greedy"] = {"best_of": 5}
                rep_p["entropy_thold"] = 2.2
                rep_p["temperature"] = 0.2
                rep_p["temperature_inc"] = 0.2
                retries.append(("anti_repeat_greedy", rep_p))

            for mode_name, retry_params in retries:
                _whispercpp_chunk_emit(
                    {
                        "type": "retry",
                        "index": idx + 1,
                        "total": len(chunk_ranges),
                        "reason": reason,
                        "mode": mode_name,
                    }
                )
                try:
                    cand_segs = _run_once(chunk_audio, retry_params)
                    _, cand_dropped = _chunk_dropped_ratio(cand_segs)
                    # Hard veto: never let a degenerate high-drop retry replace a cleaner primary
                    if cand_dropped > base_dropped + 0.15 or (
                        cand_dropped >= 0.90 and cand_dropped > base_dropped + 0.03
                    ):
                        continue
                    cand_healthy, cand_reason, cand_score = evaluate_chunk_health(
                        cand_segs, chunk_dur, active_ratio
                    )
                    if (cand_healthy and not healthy) or (
                        cand_healthy == healthy and cand_score > best_score
                    ):
                        best_segs = cand_segs
                        _best_dropped = cand_dropped
                        best_score = cand_score
                        healthy = cand_healthy
                        reason = cand_reason
                        chosen_mode = mode_name
                except Exception as exc:
                    _whispercpp_chunk_emit(
                        {
                            "type": "warn",
                            "index": idx + 1,
                            "message": f"retry {mode_name} failed: {exc}",
                        }
                    )

        shifted = [
            _copy_prob_meta(
                sg,
                {
                    "start": round(offset_sec + float(sg["start"]), 3),
                    "end": round(offset_sec + float(sg["end"]), 3),
                    "text": str(sg["text"] or "").strip(),
                },
            )
            for sg in best_segs
            if str(sg["text"] or "").strip()
        ]
        merged_all = merge_chunk_segments(
            merged_all, shifted, overlap_sec=max(1.0, overlap_sec + 0.5)
        )
        if ckpt_file is not None:
            try:
                _atomic_write_json(
                    ckpt_file,
                    {
                        "chunk_ranges": [[int(a), int(b)] for a, b in chunk_ranges],
                        "completed_chunks": idx + 1,
                        "merged_segments": merged_all,
                    },
                )
            except Exception as exc:
                _whispercpp_chunk_emit(
                    {
                        "type": "warn",
                        "index": idx + 1,
                        "message": f"checkpoint save failed: {exc}",
                    }
                )
        _whispercpp_chunk_emit(
            {
                "type": "chunk_done",
                "index": idx + 1,
                "total": len(chunk_ranges),
                "end": round(e_idx / float(sr), 3),
                "raw_segs": len(shifted),
                "merged_segs": len(merged_all),
                "mode": chosen_mode,
                "health": reason,
            }
        )

    for sg in merged_all:
        _whispercpp_chunk_emit({"type": "seg", **sg})
    return 0


def is_hallucination(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    if _HALLUCINATION_RE.match(s):
        return True
    if _REPEAT_CHUNK_RE.search(s):
        return True
    compact = re.sub(r"\s+", "", s)
    core_txt = _STRIP_PUNCT_RE.sub("", compact)
    if core_txt in _VALID_SHORT_JP:
        return False
    if compact and _SHORT_MOAN_RE.match(compact):
        return True
    if len(compact) >= 6 and _PURE_MOAN_RE.match(compact):
        return True
    if (
        len(compact) >= 4
        and len(set(compact)) <= 2
        and _SINGLE_CHAR_REPEAT_RE.search(compact)
    ):
        return True
    return False


def cap_segment_durations(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Prevent Whisper from stretching a single subtitle across long silent gaps."""
    for i, seg in enumerate(segments):
        start = float(seg.get("start", 0.0))
        orig_end = float(seg.get("end", start + 0.5))
        jp_text = str(seg.get("jp") or seg.get("text") or "").strip()
        max_dur = max(3.5, min(12.0, len(jp_text) * 0.45 + 1.5))
        end = min(orig_end, start + max_dur)
        if end < start + 0.5:
            end = start + 0.5
        if i + 1 < len(segments):
            next_start = float(segments[i + 1].get("start", end))
            if next_start > start + 0.3 and end > next_start:
                end = max(start + 0.3, next_start)
        seg["end"] = end
    return segments


_ZH_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?…])")
_ZH_TONE_EDGE_RE = re.compile(
    r"^(?:诶诶|哎呀|那个|就是|嗯|啊|哦|诶|来|喂|嘛|呐|嘿|哇)+|(?:嗯|啊|哦|诶|来|呢|吧|呀|嘛|哇)+$"
)


_ZH_DEDUP_PUNCT_RE = re.compile(r"[\s。、，,!！?？…—―～~·\-]+")


def _zh_dedup_core_key(zh: str) -> str:
    """Strip punctuation and outer light interjections purely for cross-line duplicate comparison."""
    s = _ZH_DEDUP_PUNCT_RE.sub("", _STRIP_PUNCT_RE.sub("", str(zh or "")))
    for _ in range(3):
        ns = _ZH_TONE_EDGE_RE.sub("", s)
        if ns == s or not ns:
            break
        s = ns
    return s


def _group_parts_balanced(parts: List[str], max_chars: int) -> List[str]:
    """Greedily pack adjacent clauses into chunks staying <= max_chars where possible."""
    chunks: List[str] = []
    for p in parts:
        if not chunks:
            chunks.append(p)
        elif len(chunks[-1]) + len(p) <= max_chars:
            chunks[-1] = chunks[-1] + p
        else:
            chunks.append(p)
    return chunks


_ZH_COMMA_SPLIT_RE = re.compile(r"(?<=[，,、])")


def _split_overlong_zh_segments(
    segments: List[Dict[str, Any]],
    max_chars: int = 32,
) -> List[Dict[str, Any]]:
    """Split overlong translated subtitles (>max_chars) on sentence-end punctuation, falling back to commas."""
    out: List[Dict[str, Any]] = []
    for seg in segments:
        zh = str(seg.get("zh") or "").strip()
        if len(zh) <= max_chars:
            out.append(seg)
            continue

        # Level 1: split on sentence-end punctuation
        chunks: List[str] = []
        if re.search(r"[。！？!?…]", zh):
            raw_parts = [p.strip() for p in _ZH_SENT_SPLIT_RE.split(zh) if p.strip()]
            if len(raw_parts) >= 2:
                chunks = _group_parts_balanced(raw_parts, max_chars)
        if not chunks:
            chunks = [zh]

        # Level 2 fallback: split any remaining >max_chars chunk on commas
        refined: List[str] = []
        did_comma_split = False
        for c in chunks:
            if len(c) > max_chars and re.search(r"[，,、]", c):
                c_parts = [p.strip() for p in _ZH_COMMA_SPLIT_RE.split(c) if p.strip()]
                if len(c_parts) >= 2:
                    sub_chunks = _group_parts_balanced(c_parts, max_chars)
                    if len(sub_chunks) >= 2:
                        did_comma_split = True
                        refined.extend(
                            sc.rstrip("，,、") if idx < len(sub_chunks) - 1 else sc
                            for idx, sc in enumerate(sub_chunks)
                        )
                        continue
            refined.append(c)
        chunks = [c.strip() for c in refined if c.strip()]
        if len(chunks) < 2 and not did_comma_split:
            out.append(seg)
            continue
        if len(chunks) < 2:
            out.append(seg)
            continue
        start = float(seg.get("start", 0.0))
        end = max(start + 0.4 * len(chunks), float(seg.get("end", start)))
        total_dur = max(0.4 * len(chunks), end - start)
        weights = [max(1, len(c)) for c in chunks]
        total_w = float(sum(weights))
        cur_t = start
        for idx, (txt, w) in enumerate(zip(chunks, weights)):
            if idx == len(chunks) - 1:
                next_t = max(cur_t + 0.4, end)
            else:
                share = max(0.4, total_dur * (w / total_w))
                rem_min = 0.4 * (len(chunks) - 1 - idx)
                next_t = min(end - rem_min, cur_t + share)
                if next_t <= cur_t:
                    next_t = cur_t + 0.4
            item = dict(seg)
            item["start"] = cur_t
            item["end"] = next_t
            item["zh"] = txt
            out.append(item)
            cur_t = next_t
    return out


def postprocess_zh_segments(
    segments: List[Dict[str, Any]],
    min_display_sec: float = 0.85,
) -> List[Dict[str, Any]]:
    """Secondary Chinese-side safety filter and minimum display-duration smoothing."""
    sanitized: List[Dict[str, Any]] = []
    for seg in segments:
        zh = sanitize_zh_line(str(seg.get("zh") or "").strip())
        if not zh:
            continue
        if _ZH_MOAN_RE.match(zh):
            continue
        if not _STRIP_PUNCT_RE.sub("", zh):
            continue
        item = dict(seg)
        item["zh"] = zh
        sanitized.append(item)

    # Run Chinese-side 55s sliding-window interleaved hallucination check BEFORE adjacent dedup
    sanitized, _ = _remove_window_stat_hallucinations(
        sanitized, window_sec=55.0, text_key="zh"
    )

    cleaned: List[Dict[str, Any]] = []
    prev_norm = ""
    prev_start = -999.0
    repeat_cnt = 0
    for item in sanitized:
        zh = str(item.get("zh") or "")
        norm = _STRIP_PUNCT_RE.sub("", zh)
        if not norm:
            continue
        cur_start = float(item.get("start", 0.0))
        gap_prev = cur_start - prev_start
        near_prev = gap_prev <= 5.0
        core_key = _zh_dedup_core_key(zh)
        same_core = bool(
            near_prev
            and core_key
            and len(core_key) <= 10
            and core_key == _zh_dedup_core_key(prev_norm)
        )
        same_as_prev = (norm == prev_norm) or same_core
        # Tighten 4+ char near-identical echoes within 3.5s to a single clean line (extending its end slightly)
        if same_as_prev and len(core_key) >= 4 and gap_prev <= 3.5 and cleaned:
            cur_end = float(item.get("end", cur_start))
            cleaned[-1]["end"] = max(
                float(cleaned[-1].get("end", prev_start)),
                min(cur_end, prev_start + 5.0),
            )
            prev_start = cur_start
            continue
        max_extra = 1 if (len(norm) <= 3 or near_prev) else 2
        if same_as_prev:
            repeat_cnt += 1
            if repeat_cnt > max_extra:
                prev_start = cur_start
                continue
        else:
            prev_norm = norm
            repeat_cnt = 0
        prev_start = cur_start
        cleaned.append(item)

    # Remove ~30s periodic ending hallucinations on Chinese side as well
    if len(cleaned) >= 2:
        drop_idx = set()
        n = len(cleaned)
        for i in range(n - 1):
            if i in drop_idx:
                continue
            ni = _STRIP_PUNCT_RE.sub("", str(cleaned[i].get("zh") or ""))
            if not ni or len(ni) > 8:
                continue
            gap = float(cleaned[i + 1].get("start", 0.0)) - float(
                cleaned[i].get("start", 0.0)
            )
            if 25.0 <= gap <= 35.0:
                n_next = _STRIP_PUNCT_RE.sub("", str(cleaned[i + 1].get("zh") or ""))
                if n_next == ni:
                    chain = [i, i + 1]
                    j = i + 2
                    while j < n:
                        g2 = float(cleaned[j].get("start", 0.0)) - float(
                            cleaned[chain[-1]].get("start", 0.0)
                        )
                        nj = _STRIP_PUNCT_RE.sub("", str(cleaned[j].get("zh") or ""))
                        if 25.0 <= g2 <= 35.0 and nj == ni:
                            chain.append(j)
                            j += 1
                        else:
                            break
                    if _ZH_PERIODIC_ENDING_RE.match(ni):
                        drop_idx.update(chain)
                    else:
                        drop_idx.update(chain[1:])
        if drop_idx:
            cleaned = [s for idx, s in enumerate(cleaned) if idx not in drop_idx]

    # Split overlong merged subtitles (>32 chars) on sentence-end punctuation
    cleaned = _split_overlong_zh_segments(cleaned, max_chars=32)

    # Smooth ultra-short flashes without colliding with the following subtitle
    min_dur = max(0.3, float(min_display_sec))
    for i, seg in enumerate(cleaned):
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        if (end - start) < min_dur:
            target_end = start + min_dur
            if i + 1 < len(cleaned):
                next_start = float(cleaned[i + 1].get("start", target_end + 0.05))
                if next_start > start + 0.2:
                    target_end = min(target_end, max(end, next_start - 0.05))
                else:
                    target_end = max(end, start + 0.3)
            seg["end"] = target_end
    return cleaned


def _remove_periodic_30s_hallucinations(
    segments: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Remove Whisper ~30s periodic silence-loop hallucinations (e.g. repeated short ending phrases)."""
    if len(segments) < 2:
        return segments
    drop_indices = set()
    n = len(segments)
    for i in range(n - 1):
        if i in drop_indices:
            continue
        norm_i = _STRIP_PUNCT_RE.sub("", str(segments[i].get("jp") or ""))
        if not norm_i or len(norm_i) > 8:
            continue
        gap = float(segments[i + 1].get("start", 0.0)) - float(
            segments[i].get("start", 0.0)
        )
        if 25.0 <= gap <= 35.0:
            norm_next = _STRIP_PUNCT_RE.sub("", str(segments[i + 1].get("jp") or ""))
            if norm_next == norm_i:
                # Collect the full periodic chain
                chain = [i, i + 1]
                j = i + 2
                while j < n:
                    g2 = float(segments[j].get("start", 0.0)) - float(
                        segments[chain[-1]].get("start", 0.0)
                    )
                    nj = _STRIP_PUNCT_RE.sub("", str(segments[j].get("jp") or ""))
                    if 25.0 <= g2 <= 35.0 and nj == norm_i:
                        chain.append(j)
                        j += 1
                    else:
                        break
                if _PERIODIC_SILENCE_HALLUCINATION_RE.match(norm_i):
                    drop_indices.update(chain)
                else:
                    drop_indices.update(chain[1:])
    if not drop_indices:
        return segments
    return [seg for idx, seg in enumerate(segments) if idx not in drop_indices]


def is_low_confidence_hallucination(seg: Dict[str, Any]) -> bool:
    """Conservative acoustic/probability confidence gate using optional Whisper metadata."""
    avg_prob = _opt_float(seg.get("avg_prob"))
    avg_logprob = _opt_float(seg.get("avg_logprob"))
    no_speech_prob = _opt_float(seg.get("no_speech_prob"))
    low_prob_ratio = _opt_float(seg.get("low_prob_ratio"))

    if avg_prob is None and avg_logprob is not None:
        avg_prob = math.exp(max(-20.0, avg_logprob))

    if no_speech_prob is None and avg_prob is None:
        return False

    txt = str(seg.get("text") or seg.get("jp") or "").strip()
    norm = _STRIP_PUNCT_RE.sub("", txt)
    dur = max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))

    # Rule A: high no_speech_prob combined with weak probability
    if no_speech_prob is not None:
        if no_speech_prob >= 0.80 and avg_prob is not None and avg_prob < 0.35:
            return True
        if no_speech_prob >= 0.90 and (avg_prob is None or avg_prob < 0.55):
            return True

    # Rule B: engine-agnostic extreme low average token probability
    if avg_prob is not None and avg_prob < 0.16:
        return True

    # Rule C: low-confidence short/stretched/flash hallucination bursts
    if (
        avg_prob is not None
        and avg_prob < 0.24
        and low_prob_ratio is not None
        and low_prob_ratio >= 0.70
        and (len(norm) <= 10 or dur >= 6.0 or dur < 0.45)
    ):
        return True

    # Rule D: low-confidence non-CJK/non-kana gibberish fragment
    if (
        avg_prob is not None
        and avg_prob < 0.28
        and norm
        and not (_KANA_RE.search(norm) or _CHINESE_RE.search(norm))
    ):
        return True

    return False


def _is_intra_segment_nested_loop(text: str) -> bool:
    """Detect intra-segment nested loops like '私はあなたがあなたを愛しているあなたがあなたを…'."""
    core = _STRIP_PUNCT_RE.sub("", str(text or "")).lower()
    n = len(core)
    if n < 18:
        return False
    raw_b = core.encode("utf-8")
    comp_ratio = len(raw_b) / max(1, len(zlib.compress(raw_b, 6)))
    trigrams = [core[i : i + 3] for i in range(n - 2)]
    unique_tri_ratio = len(set(trigrams)) / max(1, len(trigrams))
    if n >= 24 and unique_tri_ratio <= 0.58 and comp_ratio >= 1.65:
        return True
    for k in range(3, min(11, (n // 4) + 1)):
        counts = Counter(core[i : i + k] for i in range(n - k + 1))
        sub, cnt = counts.most_common(1)[0]
        if cnt < 4 or not sub:
            continue
        non_ov = 0
        pos = 0
        while True:
            found = core.find(sub, pos)
            if found == -1:
                break
            non_ov += 1
            pos = found + k
        if non_ov >= 4 and (non_ov * k) / float(n) >= 0.42:
            return True
    return False


def _remove_window_stat_hallucinations(
    segments: List[Dict[str, Any]],
    window_sec: float = 55.0,
    text_key: str = "jp",
) -> Tuple[List[Dict[str, Any]], int]:
    """Detect interleaved and low-entropy loop hallucinations inside a sliding time window."""
    n = len(segments)
    if n < 6:
        return segments, 0

    norms = [
        _STRIP_PUNCT_RE.sub("", str(s.get(text_key) or "")).lower() for s in segments
    ]
    starts = [float(s.get("start", 0.0)) for s in segments]
    drop_indices = set()

    def _cluster_window(idxs: List[int]) -> List[List[int]]:
        clusters: List[Tuple[str, List[int]]] = []
        for idx in idxs:
            nt = norms[idx]
            if not nt:
                continue
            matched = False
            nt_has_digit = any(ch.isdigit() for ch in nt)
            for c_rep, c_members in clusters:
                if nt == c_rep:
                    c_members.append(idx)
                    matched = True
                    break
                if (
                    not nt_has_digit
                    and not any(ch.isdigit() for ch in c_rep)
                    and len(nt) >= 6
                    and len(c_rep) >= 6
                    and difflib.SequenceMatcher(None, nt, c_rep).ratio() >= 0.88
                ):
                    c_members.append(idx)
                    matched = True
                    break
            if not matched:
                clusters.append((nt, [idx]))
        return [m for _, m in clusters]

    def _cluster_mean_prob(members: List[int]) -> Optional[float]:
        vals = [_opt_float(segments[i].get("avg_prob")) for i in members]
        known = [v for v in vals if v is not None]
        if not known:
            return None
        return sum(known) / len(known)

    right = 0
    for left in range(n):
        if right < left:
            right = left
        limit_t = starts[left] + window_sec
        while right < n and starts[right] <= limit_t:
            right += 1
        win_idxs = [k for k in range(left, right) if norms[k]]
        win_len = len(win_idxs)
        if win_len < 6:
            continue

        joined_b = "\n".join(norms[k] for k in win_idxs).encode("utf-8")
        zlib_ratio = len(joined_b) / max(1, len(zlib.compress(joined_b, 6)))
        unique_ratio = len(set(norms[k] for k in win_idxs)) / float(win_len)
        clusters = _cluster_window(win_idxs)

        # Case 1: Interleaved spam cluster dominating or heavily compressing the window
        for members in clusters:
            cnt = len(members)
            rep_len = len(norms[members[0]])
            if rep_len < 2:
                continue
            trigger_high = (rep_len >= 5 and cnt >= 5) or (
                2 <= rep_len <= 4 and cnt >= 6
            )
            trigger_comp = (
                unique_ratio <= 0.55
                and zlib_ratio >= 1.95
                and ((rep_len >= 5 and cnt >= 4) or (2 <= rep_len <= 4 and cnt >= 5))
            )
            if trigger_high or trigger_comp:
                m_prob = _cluster_mean_prob(members)
                if m_prob is not None and m_prob < 0.45:
                    drop_indices.update(members)
                else:
                    keep_n = 1 if (rep_len >= 6 and cnt >= 5) else 2
                    drop_indices.update(members[keep_n:])

        # Case 2: Whole-window low-entropy collapse (e.g., A/B/A/B/A/B/A/B)
        if win_len >= 8 and unique_ratio <= 0.35 and zlib_ratio >= 2.35:
            for members in clusters:
                if len(members) >= 3:
                    m_prob = _cluster_mean_prob(members)
                    if m_prob is not None and m_prob < 0.45:
                        drop_indices.update(members)
                    else:
                        drop_indices.update(members[1:])

    if not drop_indices:
        return segments, 0
    return [seg for idx, seg in enumerate(segments) if idx not in drop_indices], len(
        drop_indices
    )


def filter_segments(
    raw_segments: List[Dict[str, Any]],
    stats: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    prev_norm = ""
    repeat_cnt = 0
    prob_segments = 0
    dropped_prob = 0
    dropped_rule = 0
    for seg in raw_segments:
        if (
            _opt_float(seg.get("avg_prob")) is not None
            or _opt_float(seg.get("no_speech_prob")) is not None
        ):
            prob_segments += 1
        txt = str(seg.get("text") or "").strip()
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", 0.0))
        compact_len = len(re.sub(r"\s+", "", txt))
        if is_low_confidence_hallucination(seg):
            dropped_prob += 1
            continue
        # Drop Whisper ultra-short burst hallucinations (e.g. 0.1s span with 6+ chars)
        if (end - start) < 0.25 and compact_len >= 6:
            dropped_rule += 1
            continue
        if is_hallucination(txt) or _is_intra_segment_nested_loop(txt):
            dropped_rule += 1
            continue
        norm = _STRIP_PUNCT_RE.sub("", txt)
        if not norm:
            dropped_rule += 1
            continue
        max_repeat_extra = (
            1 if len(norm) <= 3 else 2
        )  # allow max 2 consecutive short lines, 3 longer lines
        if norm == prev_norm:
            repeat_cnt += 1
            if repeat_cnt > max_repeat_extra:
                dropped_rule += 1
                continue
        else:
            prev_norm = norm
            repeat_cnt = 0
        item: Dict[str, Any] = {
            "start": float(seg.get("start", 0.0)),
            "end": float(seg.get("end", 0.0)),
            "jp": txt,
            "zh": "",
        }
        avg_p = _opt_float(seg.get("avg_prob"))
        if avg_p is not None:
            item["avg_prob"] = round(avg_p, 4)
        cleaned.append(item)
    cleaned, dropped_window = _remove_window_stat_hallucinations(
        cleaned, window_sec=55.0, text_key="jp"
    )
    before_periodic = len(cleaned)
    cleaned = _remove_periodic_30s_hallucinations(cleaned)
    dropped_rule += max(0, before_periodic - len(cleaned))
    if stats is not None:
        kept_probs = [
            v for v in (_opt_float(s.get("avg_prob")) for s in cleaned) if v is not None
        ]
        stats.update(
            {
                "prob_segments": prob_segments,
                "dropped_prob": dropped_prob,
                "dropped_rule": dropped_rule,
                "dropped_window": dropped_window,
                "mean_prob_kept": round(sum(kept_probs) / len(kept_probs), 4)
                if kept_probs
                else None,
            }
        )
    return cap_segment_durations(cleaned)


_JP_FILLER_PARTICLES = {"はい", "うん", "ええ", "えー", "あー", "おお"}


def _norm_jp_clause_key(clause: str) -> str:
    s = re.sub(r"[\s。、，,!！?？…\.]+", "", str(clause or ""))
    # Ignore trailing light filler particle only when comparing duplicates
    s = re.sub(r"(?:はい|うん)+$", "", s)
    return s


def _dedup_adjacent_jp_clauses(text: str) -> str:
    """Collapse adjacent duplicate clauses split by Japanese/Chinese commas."""
    raw = str(text or "").strip()
    if not raw or ("、" not in raw and "，" not in raw and "," not in raw):
        return raw
    parts = [p.strip() for p in re.split(r"[、，,]+", raw) if p.strip()]
    if len(parts) < 2:
        return raw
    kept: List[str] = []
    last_core_key = ""
    collapsed = False
    for p in parts:
        key = _norm_jp_clause_key(p)
        if not key:
            # Pure filler like はい / うん: keep at most once between different clauses, skip trailing echo after dedup
            if collapsed:
                continue
            if kept and _norm_jp_clause_key(kept[-1]) == "":
                continue
            kept.append(p)
            continue
        if key == last_core_key:
            # Handle "中3の冬、はい、中3の冬、はい" where a single filler sits between identical phrases
            if kept and _norm_jp_clause_key(kept[-1]) == "":
                kept.pop()
            collapsed = True
            continue
        kept.append(p)
        last_core_key = key
        collapsed = False
    return "、".join(kept)


def merge_fragmented_jp_segments(
    segments: List[Dict[str, Any]],
    max_gap_sec: float = 0.45,
    max_chars: int = 18,
    max_dur_sec: float = 3.8,
) -> List[Dict[str, Any]]:
    """Merge short fragmented adjacent Japanese segments and collapse duplicate clauses before translation."""
    if not segments:
        return []
    merged: List[Dict[str, Any]] = []
    for seg in segments:
        cur = dict(seg)
        cur_jp = _dedup_adjacent_jp_clauses(str(cur.get("jp") or "").strip())
        if not cur_jp:
            continue
        cur["jp"] = cur_jp
        if not merged:
            merged.append(cur)
            continue
        prev = merged[-1]
        prev_jp = str(prev.get("jp") or "").strip()
        gap = float(cur.get("start", 0.0)) - float(prev.get("end", 0.0))
        total_dur = float(cur.get("end", 0.0)) - float(prev.get("start", 0.0))
        prev_last_clause = re.split(r"[、，,]+", prev_jp)[-1]
        prev_last_key = _norm_jp_clause_key(prev_last_clause)
        cur_key = _norm_jp_clause_key(cur_jp)
        # If the incoming segment repeats the previous clause verbatim, only extend its end timestamp
        if gap <= max_gap_sec and cur_key and cur_key == prev_last_key:
            prev["end"] = max(float(prev.get("end", 0.0)), float(cur.get("end", 0.0)))
            continue
        compact_len = len(re.sub(r"\s+", "", prev_jp)) + len(re.sub(r"\s+", "", cur_jp))
        can_merge = (
            gap <= max_gap_sec
            and not _JP_SENT_END_RE.search(prev_jp)
            and total_dur <= max_dur_sec
            and compact_len <= max_chars
        )
        if can_merge:
            if _JP_COMMA_END_RE.search(prev_jp):
                prev["jp"] = f"{prev_jp}{cur_jp}"
            elif prev_jp[-1] in (
                "の",
                "が",
                "を",
                "に",
                "で",
                "と",
                "は",
                "も",
                "て",
                "ば",
                "し",
            ):
                prev["jp"] = f"{prev_jp}{cur_jp}"
            else:
                prev["jp"] = f"{prev_jp}、{cur_jp}"
            prev["jp"] = _dedup_adjacent_jp_clauses(prev["jp"])
            prev["end"] = max(float(prev.get("end", 0.0)), float(cur.get("end", 0.0)))
        else:
            merged.append(cur)
    for item in merged:
        item["jp"] = _dedup_adjacent_jp_clauses(str(item.get("jp") or "").strip())
    return merged


def whisper(wav, folder, lang, progress):
    cmd = [sys.executable, __file__, "--whisper", str(wav), lang, str(folder)]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    )
    raw = []
    try:
        for line in proc.stdout:
            if cancel.is_set():
                raise RuntimeError("cancelled")
            if not line.startswith("{"):
                continue
            e = json.loads(line)
            if e["type"] == "language":
                lang = e["language"]
            if e["type"] == "chunk_start":
                progress(
                    f"Whisper · 分段 {e['index']}/{e['total']}",
                    4 + int(42 * (e["index"] - 1) / max(1, e["total"])),
                )
            if e["type"] == "seg":
                raw.append(e)
        if proc.wait():
            raise RuntimeError("Whisper 听写中止")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    rows = filter_segments(raw)
    if lang == "ja":
        rows = merge_fragmented_jp_segments(rows)
    return rows, dict(language=lang)


# A stable job ID owns a resumable WAV, checkpoints and the finished pair.
# One inference slot prevents two model processes competing for unified memory.
ROOT = TMP_DIR / "studio-v2"
KEY = BASE_DIR / "worker.key"
MAX_CHUNK = 8 * 1024**2
LIMIT = 4 * 1024**3
lock = threading.RLock()
active = None
cancel = threading.Event()
llm = ManagedLLMManager()


# Serialize cold starts and model shutdown. The recognizer needs the same
# unified memory as Sakura, so a subtitle job has priority during ASR.
model_gate = threading.Lock()
subtitle_translating = False
idle_timer = None
METADATA_IDLE_SECONDS = 120
DOWNLOAD_IDLE_SECONDS = 900
activity = "idle"
activity_until = 0.0
last_translation = 0.0


def arm_release(seconds):
    global idle_timer
    clear_idle_timer()
    idle_timer = threading.Timer(max(0.1, seconds), release_metadata)
    idle_timer.daemon = True
    idle_timer.start()


def set_activity(mode):
    """Short leases survive a missed poll. A heartbeat never starts Sakura."""
    global activity, activity_until
    if mode not in ("idle", "download", "batch"):
        return 422, {}
    with model_gate:
        now = time.monotonic()
        previous = activity if now < activity_until else "idle"
        activity, activity_until = mode, now + 150
        if idle_timer is not None:
            if mode == "batch":
                arm_release(150)
            elif mode != previous:
                if mode == "download":
                    arm_release(last_translation + DOWNLOAD_IDLE_SECONDS - now)
                else:
                    arm_release(METADATA_IDLE_SECONDS)
    return 200, {"ok": True}



def clear_idle_timer():
    global idle_timer
    if idle_timer is not None:
        idle_timer.cancel()
        idle_timer = None


def release_metadata():
    global idle_timer
    with model_gate:
        if threading.current_thread() is not idle_timer:
            return
        idle_timer = None
        if not subtitle_translating:
            llm.stop_if_owned()


def translate_metadata(body):
    global last_translation
    if not isinstance(body, dict) or body.get("model") != DEFAULT_TRANSLATE_MODEL:
        return 422, {}
    messages = body.get("messages")
    if not isinstance(messages, list) or len(messages) != 2:
        return 422, {}
    clean = []
    for msg, role in zip(messages, ("system", "user")):
        if not isinstance(msg, dict) or msg.get("role") != role:
            return 422, {}
        text = msg.get("content")
        if not isinstance(text, str) or not 0 < len(text) <= 24000:
            return 422, {}
        clean.append(dict(role=role, content=text))
    payload = dict(
        model=DEFAULT_TRANSLATE_MODEL, messages=clean,
        temperature=0.1 if body.get("temperature") == 0.1 else 0.3,
        frequency_penalty=0.25 if body.get("frequency_penalty") == 0.25 else 0.05,
        top_p=0.8, max_tokens=_clamp_int(body.get("max_tokens"), 512, 64, 2048),
    )
    with model_gate:
        if active is not None and not subtitle_translating:
            return 503, {}
        clear_idle_timer()
        try:
            llm.ensure_running(timeout_sec=120)
            result = _http_json(
                normalize_chat_completions_url(DEFAULT_TRANSLATE_URL),
                method="POST", payload=payload, api_key=DEFAULT_TRANSLATE_API_KEY,
                proxy_url="", timeout=90,
            )
            answer = result["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                return 502, {}
            return 200, {"choices": [{"message": {"content": answer}}]}
        except Exception as exc:
            log.warning("Sakura metadata failed: %s", type(exc).__name__)
            return 502, {}
        finally:
            last_translation = time.monotonic()
            mode = activity if activity_until > last_translation else "idle"
            arm_release({"download": DOWNLOAD_IDLE_SECONDS, "batch": 150}.get(mode, METADATA_IDLE_SECONDS))


def sweep_audio(now=None):
    """Only terminal WAV leftovers. Receiving and failed jobs can still resume."""
    cutoff = (time.time() if now is None else now) - 86400
    with lock:
        for folder in ROOT.iterdir():
            if (folder.is_symlink() or not re.fullmatch("[0-9a-f]{32}", folder.name)
                    or folder.name == active or not folder.is_dir()):
                continue
            try:
                wav = folder / "audio.wav"
                if (wav.is_file() and not wav.is_symlink() and wav.stat().st_mtime < cutoff
                        and state(folder)["status"] in ("done", "cancelled")):
                    wav.unlink()
            except (OSError, ValueError, KeyError):
                continue


def daily_sweep():
    try:
        sweep_audio()
    except OSError:
        log.warning("音轨清理暂不可用")
    finally:
        timer = threading.Timer(86400, daily_sweep)
        timer.daemon = True
        timer.start()


def state(folder):
    f = folder / "job.json"
    if f.exists():
        return json.loads(f.read_text())
    wav = folder / "audio.wav"
    return dict(status="receiving", offset=wav.stat().st_size if wav.exists() else 0)


def infer(folder, meta):
    global active, subtitle_translating
    wav = folder / "audio.wav"
    start = time.monotonic()

    def update(**values):
        _atomic_write_json(
            folder / "job.json",
            dict(asr_mode=meta["asr_mode"], job_id=folder.name, **values),
        )

    def progress(stage, percent, *_):
        update(status="running", stage=stage, progress=percent)

    try:
        with model_gate:
            if idle_timer is not None:
                clear_idle_timer()
                llm.stop_if_owned()
        progress("校验音轨", 1)
        with wave.open(str(wav), "rb") as audio:
            if audio.getparams()[:3] != (1, 2, 16000) or audio.getnframes() < 1600:
                raise ValueError("WAV")
        digest = hashlib.sha256()
        with wav.open("rb") as stream:
            for block in iter(lambda: stream.read(MAX_CHUNK), b""):
                digest.update(block)
        if digest.hexdigest() != meta["digest"]:
            raise ValueError("digest")
        stage = folder / "stage_a.json"
        if stage.is_file():
            saved = json.loads(stage.read_text())
            rows, review = saved["rows"], saved["review"]
        else:
            if meta["source_language"] == "ja":
                rows, review = studio_moss.run(
                    str(wav),
                    folder,
                    meta.get("normalize", True),
                    meta.get("review", True),
                    cancel,
                    progress,
                )
            else:
                rows, review = whisper(wav, folder, meta["source_language"], progress)
            if not rows:
                raise ValueError("empty")
            _atomic_write_json(stage, dict(rows=rows, review=review))
        moss = meta["asr_mode"] == studio_moss.MODE
        lang = review.get("language", meta["source_language"])
        if moss:
            rows[0]["studio_moss"] = True
        heard = time.monotonic()
        if cancel.is_set():
            raise RuntimeError("cancelled")
        progress("正在启动 Sakura", 50)
        with model_gate:
            llm.ensure_running(timeout_sec=120, cancel_event=cancel)
            subtitle_translating = True
        ctx = _clamp_int(meta.get("context"), 3, 0, 10)
        glossary = normalize_glossary(meta.get("glossary") or [])

        def translate(batch, prev, next_ctx):
            return translate_batch_aligned(
                normalize_chat_completions_url(DEFAULT_TRANSLATE_URL),
                DEFAULT_TRANSLATE_MODEL,
                DEFAULT_TRANSLATE_API_KEY,
                batch,
                prev,
                glossary,
                next_src=next_ctx,
                source_lang=lang,
                context_window=ctx,
                max_retries=_clamp_int(meta.get("retries"), 3, 1, 5),
                proxy_url="",
                studio_names=moss,
            )

        rows, hits = translate_segments_with_cache(
            segments=rows,
            batch_size=_clamp_int(meta.get("batch"), 18, 1, 30),
            context_window=ctx,
            translate_fn=translate,
            progress_cb=lambda i, j, n: progress(
                f"Sakura 翻译 · {j}/{n}", 50 + int(j / n * 46)
            ),
            cancel_ev=cancel,
            source_lang=lang,
            checkpoint_path=folder / "stage_b.json",
        )
        if moss:
            review["semantic_changes"] = studio_moss.review_translation(
                rows, translate, cancel, lambda msg: progress(msg, 98),
                retry=lambda lines, remaining: review_studio_lines(lines, glossary, remaining),
            )
            from studio_moss_300.dialogue import compact_bilingual

            displayed = compact_bilingual(rows)
            review["display_repeats_removed"] = len(rows) - len(displayed)
            rows = displayed
        else:
            # Preserve source alignment after the original secondary filter.
            rows = postprocess_zh_segments(rows, min_display_sec=0.85)
            for a, b in zip(rows, rows[1:]):
                a["end"] = min(a["end"], b["start"])
            if not rows or any(not r.get("jp") for r in rows):
                raise ValueError("alignment")
        if not rows:
            raise ValueError("empty")
        if cancel.is_set():
            raise RuntimeError("cancelled")
        update(
            status="done",
            stage="双语字幕已完成",
            progress=100,
            review=review,
            srt_text=build_srt(rows, "zh", 0),
            jp_srt_text=build_srt(rows, "jp", 0),
            segments=len(rows),
            asr_sec=round(heard - start, 1),
            translate_sec=round(time.monotonic() - heard, 1),
            cache_hits=hits,
        )
    except Exception as exc:
        log.warning("制作中止 %s %s", folder.name, type(exc).__name__)
        update(
            status="cancelled" if cancel.is_set() else "error",
            stage="制作已停止" if cancel.is_set() else "制作失败，已保留断点",
        )
    finally:
        try:
            with model_gate:
                subtitle_translating = False
                if idle_timer is None:
                    llm.stop_if_owned()
        finally:
            with lock:
                try:
                    status = state(folder)["status"]
                    if status == "cancelled" or (folder / "ack").exists():
                        shutil.rmtree(folder, ignore_errors=True)
                    elif status == "done":
                        for item in folder.iterdir():
                            if item.is_file() and item.name != "job.json":
                                item.unlink(missing_ok=True)
                finally:
                    active = None


class Handler(BaseHTTPRequestHandler):
    timeout = 90

    def log_message(self, *_):
        pass

    def reply(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_call(self):
        global active
        if self.path == "/health" and self.command == "GET":
            return self.reply(
                200,
                dict(
                    ok=True,
                    protocol=2,
                    engine_version="2.1.5",
                    metadata_translation=True,
                    busy=active is not None,
                    queue_size=0,
                    asr_modes=modes(),
                    default_translate_model=DEFAULT_TRANSLATE_MODEL,
                ),
            )
        if not hmac.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + KEY.read_text().strip()
        ):
            return self.reply(401, {})
        if self.path == "/sakura/activity" and self.command == "POST":
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 128:
                return self.reply(413, {})
            body = json.loads(self.rfile.read(length))
            return self.reply(*set_activity(body.get("mode") if isinstance(body, dict) else None))
        if self.path == "/sakura/translate" and self.command == "POST":
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 128 * 1024:
                return self.reply(413, {})
            return self.reply(*translate_metadata(json.loads(self.rfile.read(n))))
        match = re.fullmatch(
            r"/jobs/([0-9a-f]{32})(?:/(start|cancel|ack|retry))?", self.path
        )
        if not match:
            return self.reply(404, {})
        uid, op = match.groups()
        folder = ROOT / uid
        wav = folder / "audio.wav"
        if self.command == "GET" and not op:
            return self.reply(200, state(folder))
        n = int(self.headers.get("Content-Length", "0"))
        if n < 0 or n > MAX_CHUNK:
            return self.reply(413, {})
        data = self.rfile.read(n)
        if len(data) != n:
            return self.reply(400, {})
        with lock:
            st = state(folder)
            if self.command == "PUT" and not op:
                if (
                    st["status"] != "receiving"
                    or int(self.headers.get("X-Offset", "-1")) != st["offset"]
                ):
                    return self.reply(409, st)
                if st["offset"] + n > LIMIT:
                    return self.reply(413, {})
                if not n or hashlib.sha256(data).hexdigest() != self.headers.get(
                    "X-SHA256"
                ):
                    return self.reply(422, {})
                if shutil.disk_usage(ROOT).free < n + 1024**3:
                    return self.reply(507, {})
                folder.mkdir(exist_ok=True)
                with wav.open("ab") as out:
                    out.write(data)
                return self.reply(200, state(folder))
            if self.command != "POST":
                return self.reply(405, {})
            if op == "cancel":
                if active == uid:
                    cancel.set()
                    (folder / "ack").touch()
                elif folder.is_dir():
                    shutil.rmtree(folder)
                return self.reply(200, {"ok": True})
            if op == "ack":
                if st["status"] in ("done", "cancelled"):
                    if active == uid:
                        (folder / "ack").touch()
                    else:
                        shutil.rmtree(folder)
                return self.reply(200, {"ok": True})
            if op not in ("start", "retry"):
                return self.reply(404, {})
            if st["status"] == "done" or active == uid:
                return self.reply(200, st)
            meta = json.loads(data)
            if meta.get("source_language") not in MODES or MODES[
                meta["source_language"]
            ] != meta.get("asr_mode"):
                return self.reply(422, {})
            if active or meta["asr_mode"] not in modes():
                return self.reply(503, {})
            if st["status"] != "receiving" and not (
                op == "retry" and st["status"] == "error"
            ):
                return self.reply(409, st)
            if not wav.is_file() or wav.stat().st_size != meta["size"]:
                return self.reply(409, st)
            spec = folder / "meta.json"
            if spec.exists() and json.loads(spec.read_text()) != meta:
                return self.reply(409, {})
            _atomic_write_json(spec, meta)
            _atomic_write_json(
                folder / "job.json",
                dict(status="running", stage="等待听写", progress=0),
            )
            active = uid
            cancel.clear()
            threading.Thread(target=infer, args=(folder, meta), daemon=True).start()
            return self.reply(202, dict(status="running"))

    def dispatch(self):
        try:
            self.handle_call()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            log.warning("请求中止 %s", type(exc).__name__)
            self.reply(400, {})

    do_GET = do_PUT = do_POST = dispatch


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--whisper":
        raise SystemExit(
            run_whispercpp_worker(
                sys.argv[2],
                str(W_MODEL),
                WHISPER_CPP_MODELS_DIR,
                None if sys.argv[3] == "auto" else sys.argv[3],
                sys.argv[4],
            )
        )
    os.umask(0o077)
    if not re.fullmatch("[0-9a-f]{64}", KEY.read_text().strip()):
        raise RuntimeError("worker.key")
    ROOT.mkdir(exist_ok=True)
    for folder in ROOT.iterdir():
        if folder.is_dir() and re.fullmatch("[0-9a-f]{32}", folder.name):
            status = state(folder)["status"]
            if status == "cancelled" or (folder / "ack").exists():
                shutil.rmtree(folder)
            elif status == "running":
                (folder / "job.json").unlink()
    daily_sweep()
    server = ThreadingHTTPServer((HOST, PORT), Handler)

    def stop(*_):
        cancel.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server.serve_forever()
    with model_gate:
        clear_idle_timer()
        llm.stop_if_owned()


if __name__ == "__main__":
    main()
