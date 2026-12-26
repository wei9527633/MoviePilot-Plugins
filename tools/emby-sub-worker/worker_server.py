#!/usr/bin/env python3
"""Standalone subtitle transcription & LLM translation worker (HTTP API).

Designed to run on a LAN PC / Mac / Linux GPU host paired with the MoviePilot v3
`EmbySubRefiner` plugin. Supports:
- Any preset or custom HuggingFace faster-whisper model ID
- Configurable device / compute_type (`WHISPER_DEVICE=cpu|cuda`, `WHISPER_COMPUTE_TYPE=int8|float16`)
- Time-sliced memory execution: Whisper runs and unloads before LLM translation starts
- Per-job custom OpenAI-compatible translation API (`translate_api_url`, `translate_api_key`, `translate_model`)
  OR default local Sakura / llama-server (with optional auto-start / auto-stop via `SAKURA_START_SCRIPT`).
"""

from __future__ import annotations

import base64
import difflib
import gc
import hashlib
import ipaddress
import json
import logging
import math
import os
import platform
import random
import re
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import tempfile
import time
import urllib.request
import uuid
import zlib
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
try:
    import jp_ensemble
except ModuleNotFoundError as exc:
    if exc.name != "jp_ensemble":
        raise
    jp_ensemble = None  # Legacy single-file deployment.


try:
    import jp_review
except ModuleNotFoundError as exc:
    if exc.name not in ("jp_review", "jp_ensemble"):
        raise
    jp_review = None


def available_asr_modes() -> List[str]:
    modes = ["whisper"]
    if jp_ensemble and jp_ensemble.ready():
        modes.extend(m for m in jp_ensemble.MODES if m != "quiet" or jp_ensemble.quiet_ready())
    return modes


TMP_DIR = BASE_DIR / "tmp"
LOG_DIR = BASE_DIR / "logs"
CHECKPOINT_DIR = TMP_DIR / "checkpoints"
CHECKPOINT_TTL_SEC = 72 * 3600
TMP_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("SUB_WORKER_HOST", "0.0.0.0")
PORT = int(os.environ.get("SUB_WORKER_PORT", "8081"))
DEFAULT_TRANSLATE_URL = os.environ.get("SAKURA_URL", "http://127.0.0.1:8080").rstrip("/")
DEFAULT_TRANSLATE_MODEL = os.environ.get("SAKURA_MODEL", "Sakura-GalTransl-14B-v3.8")
DEFAULT_TRANSLATE_API_KEY = os.environ.get("SAKURA_API_KEY", "").strip()
SAKURA_START_SCRIPT = os.environ.get("SAKURA_START_SCRIPT", "").strip()
SAKURA_STOP_GRACE_SEC = int(os.environ.get("SAKURA_STOP_GRACE_SEC", "15"))

WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cpu").strip() or "cpu"
WHISPER_COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "int8").strip() or "int8"
CPU_THREADS = max(2, int(os.environ.get("WHISPER_CPU_THREADS", "6")))
WHISPER_BACKEND = os.environ.get("WHISPER_BACKEND", "auto").strip().lower() or "auto"
WHISPER_CPP_MODELS_DIR = os.environ.get("WHISPER_CPP_MODELS_DIR", "").strip() or str(
    Path.home() / ".cache" / "whisper.cpp"
)
DEFAULT_JA_INITIAL_PROMPT = os.environ.get("WHISPER_JA_INITIAL_PROMPT", "").strip()
PRESET_WHISPER_MODELS = ["small", "large-v3-turbo", "medium", "large-v3"]
_WHISPERCPP_PRESET_MODELS = {
    "tiny",
    "tiny.en",
    "tiny-q5_1",
    "tiny-q8_0",
    "base",
    "base.en",
    "base-q5_1",
    "base-q8_0",
    "small",
    "small.en",
    "small-q5_1",
    "small-q8_0",
    "medium",
    "medium.en",
    "medium-q5_0",
    "medium-q8_0",
    "large-v1",
    "large-v2",
    "large-v2-q5_0",
    "large-v2-q8_0",
    "large-v3",
    "large-v3-q5_0",
    "large-v3-turbo",
    "large-v3-turbo-q5_0",
    "large-v3-turbo-q8_0",
}


def _pywhispercpp_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("pywhispercpp") is not None
    except Exception:
        return False


def resolve_whisper_backend() -> str:
    """Resolve effective default Whisper backend: 'whispercpp' or 'faster-whisper'."""
    if WHISPER_BACKEND in ("whispercpp", "whisper.cpp", "metal"):
        return "whispercpp" if _pywhispercpp_available() else "faster-whisper"
    if WHISPER_BACKEND in ("faster-whisper", "faster_whisper", "ct2"):
        return "faster-whisper"
    # auto: prefer pywhispercpp (Metal GPU) on Apple Silicon macOS when installed
    if sys.platform == "darwin" and platform.machine().lower() == "arm64" and _pywhispercpp_available():
        return "whispercpp"
    return "faster-whisper"


def _can_use_whispercpp(model_name: str, vad_threshold: float) -> bool:
    if vad_threshold > 0.0:
        return False
    m = str(model_name or "").strip()
    if not m:
        return False
    if m in _WHISPERCPP_PRESET_MODELS:
        return True
    p = Path(m)
    if p.suffix == ".bin" and p.exists():
        return True
    return False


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

        arr = np.asarray(audio[: n_frames * frame_len], dtype=np.float32).reshape(n_frames, frame_len)
        return [float(x) for x in np.sqrt(np.mean(arr * arr, axis=1))]
    except Exception:
        import math

        rms: List[float] = []
        for i in range(n_frames):
            seg = audio[i * frame_len : (i + 1) * frame_len]
            rms.append(math.sqrt(sum(float(x) * float(x) for x in seg) / frame_len))
        return rms


def compute_active_energy_ratio(audio: Any, sr: int = 16000, rms_threshold: float = 0.015) -> float:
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
            f_end = max(f_start + 1, min(len(smooth), (win_end + frame_len - 1) // frame_len))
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
    return re.sub(r"[\s。、，,!！?？…・\-―—~〜\"'「」『』（）()]+", "", str(text or "")).lower()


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

    tail_indices = [i for i, s in enumerate(merged) if float(s.get("end", 0.0)) >= window_start]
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


_PROB_META_KEYS = ("avg_prob", "avg_logprob", "low_prob_ratio", "no_speech_prob", "compression_ratio")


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
                text = raw_bytes.decode("utf-8", errors="replace").strip() if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes or "").strip()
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
                    plog = plog_raw if (plog_raw is not None and plog_raw <= 0.0) else math.log(p)
                    probs.append(p)
                    plogs.append(plog)
                if plogs:
                    avg_logprob = sum(plogs) / len(plogs)
                    item["avg_logprob"] = round(avg_logprob, 4)
                    item["avg_prob"] = round(math.exp(max(-20.0, avg_logprob)), 4)
                    item["low_prob_ratio"] = round(sum(1 for p in probs if p < 0.25) / len(probs), 4)
                elif res_segs and i < len(res_segs):
                    fb_prob = _opt_float(getattr(res_segs[i], "probability", None))
                    if fb_prob is not None:
                        item["avg_prob"] = round(max(0.0, min(1.0, fb_prob)), 4)
                out.append(item)
            return out
        except Exception:
            pass

    for seg in (res_segs or []):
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

    over_25_cnt = sum(1 for s in raw_segs if (float(s.get("end", 0.0)) - float(s.get("start", 0.0))) > 25.0)
    over_35_cnt = sum(1 for s in raw_segs if (float(s.get("end", 0.0)) - float(s.get("start", 0.0))) > 35.0)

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
    if chunk_duration >= 120.0 and active_energy_ratio >= 0.15 and clean_count < min_expected:
        return False, f"low_yield({clean_count}<{min_expected},energy={active_energy_ratio:.2f})", score
    if raw_count >= 10 and low_conf_ratio >= 0.65:
        return False, f"low_conf(ratio={low_conf_ratio:.2f},drop={dropped_ratio:.2f})", score
    if raw_count >= 10 and (dropped_ratio >= 0.72 or consecutive_dup_ratio >= 0.65 or max_substantive_run >= 25):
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


def _build_mel_filterbank_numpy(sr: int = 16000, n_fft: int = 512, n_mels: int = 80, f_low: float = 20.0, f_high: float = 0.0) -> Any:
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


def _extract_kaldi_fbank_numpy(audio_f32: Any, sr: int = 16000, feat_dim: int = 80) -> Any:
    """Pure-numpy Kaldi-compatible 80-bin log-Mel fbank (no kaldi_native_fbank needed)."""
    import numpy as np

    pcm = np.asarray(audio_f32, dtype=np.float32).reshape(-1) * 32768.0
    frame_len = int(round(sr * 0.025))  # 400
    frame_shift = int(round(sr * 0.010))  # 160
    if len(pcm) < frame_len:
        return np.zeros((0, feat_dim), dtype=np.float32)
    n_frames = 1 + (len(pcm) - frame_len) // frame_shift
    strides = (pcm.strides[0] * frame_shift, pcm.strides[0])
    frames = np.lib.stride_tricks.as_strided(pcm, shape=(n_frames, frame_len), strides=strides).copy()
    frames -= frames.mean(axis=1, keepdims=True)
    # Pre-emphasis 0.97 matching Kaldi default
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] *= 1.0 - 0.97
    # Povey window: hanning^0.85
    win = np.power(0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(frame_len, dtype=np.float32) / (frame_len - 1)), 0.85)
    frames *= win[None, :]
    n_fft = 512
    spec = np.fft.rfft(frames, n=n_fft, axis=1)
    power = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)
    fb = _build_mel_filterbank_numpy(sr=sr, n_fft=n_fft, n_mels=feat_dim, f_low=20.0, f_high=0.0)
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
        self._sess = ort.InferenceSession(str(onnx_path), so, providers=["CPUExecutionProvider"])
        meta = self._sess.get_modelmeta().custom_metadata_map
        self._sr = int(meta.get("sample_rate", "16000"))
        self._feat_dim = int(meta.get("feat_dim", "80"))
        self._num_caches = int(meta.get("num_caches", "8"))
        self._cache_channels = int(meta.get("cache_channels", "128"))
        self._cache_length = int(meta.get("cache_length", "19"))
        self._neg_mean = np.array([float(x) for x in meta["neg_mean"].split(",")], dtype=np.float32)
        self._inv_stddev = np.array([float(x) for x in meta["inv_stddev"].split(",")], dtype=np.float32)

    def detect_probs(self, audio_f32: Any) -> Any:
        import numpy as np

        feats = _extract_kaldi_fbank_numpy(audio_f32, sr=self._sr, feat_dim=self._feat_dim)
        if len(feats) == 0:
            return np.zeros((0,), dtype=np.float32)
        feats = (feats + self._neg_mean) * self._inv_stddev
        caches = np.zeros((self._num_caches, 1, self._cache_channels, self._cache_length), dtype=np.float32)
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


def should_skip_retry_by_vad(reason: str, vad_speech: Optional[float], base_dropped: float) -> bool:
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


def _atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON to disk so power loss never leaves half-written state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


def compute_audio_fingerprint(
    audio_path: str,
    whisper_model: str,
    source_language: str,
    vad_threshold: float,
    translate_model: str,
    asr_mode: str = "whisper",
    normalize: bool = False,
) -> str:
    """Compute a stable SHA-256 prefix from audio size + head/mid/tail samples + model params."""
    p = Path(audio_path)
    st = p.stat()
    size = st.st_size
    h = hashlib.sha256()
    h.update(
        f"v2|{size}|{whisper_model}|{source_language}|{vad_threshold:.3f}|{translate_model}".encode("utf-8")
    )
    if asr_mode != "whisper":
        h.update(f"|jp-1|{asr_mode}|{int(normalize)}|{resolve_whisper_backend()}".encode())
    sample_len = 64 * 1024
    with open(p, "rb") as f:
        if size <= sample_len * 3:
            h.update(f.read())
        else:
            h.update(f.read(sample_len))
            f.seek(max(0, (size // 2) - (sample_len // 2)))
            h.update(f.read(sample_len))
            f.seek(max(0, size - sample_len))
            h.update(f.read(sample_len))
    return h.hexdigest()[:20]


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
    resampler = av.audio.resampler.AudioResampler(format="fltp", layout="mono", rate=16000)
    chunks_pcm = []
    for frame in container.decode(audio=0):
        for r in resampler.resample(frame):
            chunks_pcm.append(r.to_ndarray()[0])
    container.close()
    if not chunks_pcm:
        _whispercpp_chunk_emit({"type": "meta", "duration": 0.0, "language": lang or "auto", "chunks": 0})
        return 0

    audio = np.concatenate(chunks_pcm).astype(np.float32)
    sr = 16000
    duration = len(audio) / float(sr)

    target_sec = _clamp_float(os.environ.get("WHISPERCPP_CHUNK_TARGET_SEC"), 420.0, 15.0, 1800.0)
    search_win_sec = _clamp_float(os.environ.get("WHISPERCPP_CHUNK_WINDOW_SEC"), 45.0, 0.0, 180.0)
    overlap_sec = _clamp_float(os.environ.get("WHISPERCPP_CHUNK_OVERLAP_SEC"), 2.5, 0.0, 10.0)
    min_tail_sec = _clamp_float(os.environ.get("WHISPERCPP_CHUNK_MIN_TAIL_SEC"), 60.0, 5.0, 300.0)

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

    ckpt_file: Optional[Path] = (Path(checkpoint_dir) / "whisper_chunks.json") if checkpoint_dir else None
    start_chunk_idx = 0
    merged_all: List[Dict[str, Any]] = []
    if ckpt_file is not None:
        start_chunk_idx, merged_all = load_whisper_chunk_checkpoint(ckpt_file, chunk_ranges)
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
                    _whispercpp_chunk_emit({"type": "warn", "index": 0, "message": f"FireRedVAD load failed: {exc}"})
                    vad_gate = None
        if vad_gate is None:
            return None
        try:
            return vad_gate.speech_ratio(seg_audio, threshold=0.40)
        except Exception as exc:
            _whispercpp_chunk_emit({"type": "warn", "index": 0, "message": f"FireRedVAD inference failed: {exc}"})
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
        best_dropped = base_dropped
        healthy, reason, best_score = evaluate_chunk_health(best_segs, chunk_dur, active_ratio)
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
                    if cand_dropped > base_dropped + 0.15 or (cand_dropped >= 0.90 and cand_dropped > base_dropped + 0.03):
                        continue
                    cand_healthy, cand_reason, cand_score = evaluate_chunk_health(cand_segs, chunk_dur, active_ratio)
                    if (cand_healthy and not healthy) or (cand_healthy == healthy and cand_score > best_score):
                        best_segs = cand_segs
                        best_dropped = cand_dropped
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
        merged_all = merge_chunk_segments(merged_all, shifted, overlap_sec=max(1.0, overlap_sec + 0.5))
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
                _whispercpp_chunk_emit({"type": "warn", "index": idx + 1, "message": f"checkpoint save failed: {exc}"})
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
    "ok", "okay", "av", "app", "vip", "dvd", "bd", "vr", "tv", "cm", "ng",
    "youtube", "youtuber", "prestige", "line", "twitter", "instagram", "tiktok",
    "sns", "cos", "cosplay", "sm", "ol", "jk", "jc", "jd", "ntr", "3p", "4k",
    "hd", "fhd", "uhd", "cd", "mp4", "srt", "hc", "s1", "moodyz", "ideapocket",
    "kawaii", "sod", "fanza", "dmm", "vr", "ai", "dj", "mc", "mv", "pv", "ed", "op",
}
_SINGLE_CHAR_REPEAT_RE = re.compile(r"([\u3040-\u30ff\u4e00-\u9fff])\1{3,}")
_PURE_MOAN_RE = re.compile(
    r"^[あぁアァんンはハふフうぅウゥいぃイィえぇエェおぉオォっッー〜～―—\-\u2014…・。、,!！?？\s]+$"
)
_SHORT_MOAN_RE = re.compile(
    r"^[あぁアァんンはハふフうぅウゥっッー〜～―—\-\u2014…・。、,!！?？\s]+$"
)
_VALID_SHORT_JP = {"うん", "ううん", "はい", "いいえ", "いいよ", "いや", "だめ", "ダメ", "すごい", "やばい"}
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
    ("防護性電気", "静电", "Whisper常见同音听写误差"),
    ("初代研", "初体验", "Whisper常将初体験听写为此同音词"),
    ("初代券", "初体验", "Whisper常将初体験听写为此同音词"),
    ("招待券", "初体验", "成人对话语境下常为初体験同音误听"),
    ("やりちん", "炮王", "花心/海王，切勿译为处男"),
    ("ヤリチン", "炮王", "花心/海王，切勿译为处男"),
    ("フェラモード", "口交类", "成人片类型"),
    ("フェラモド", "口交类", "成人片类型"),
    ("フェラモノ", "口交类", "成人片类型"),
    ("手こけ", "手交", "Whisper常将手こき听写为手こけ"),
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
    ("アナルお菓子します", "把肛门借给您", "Whisper常将お貸しします误听为お菓子します"),
    ("おちんちゃん", "肉棒", "Whisper常将おちんちん误听为おちんちゃん"),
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


def build_srt(segments: List[Dict[str, Any]], text_key: str = "text", min_seconds: float = 0.3) -> str:
    blocks: List[str] = []
    idx = 0
    for seg in segments:
        txt = str(seg.get(text_key) or "").strip()
        if not txt:
            continue
        idx += 1
        start = fmt_srt_time(float(seg.get("start", 0.0)))
        end = fmt_srt_time(max(float(seg.get("end", 0.0)), float(seg.get("start", 0.0)) + min_seconds))
        blocks.append(f"{idx}\n{start} --> {end}\n{txt}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def parse_srt_to_segments(srt_text: str) -> List[Dict[str, Any]]:
    """Parse standard SRT text into segment dicts with start/end/jp/zh keys."""
    raw = str(srt_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return []
    out: List[Dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", raw):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        ts_idx = -1
        m = None
        for i, ln in enumerate(lines[:2]):
            cand = _SRT_TIME_RE.search(ln)
            if cand:
                ts_idx = i
                m = cand
                break
        if m is None or ts_idx < 0:
            continue
        text = " ".join(lines[ts_idx + 1 :]).strip()
        if not text:
            continue
        sh, sm, ss, sms, eh, em, es, ems = m.groups()
        start = int(sh) * 3600 + int(sm) * 60 + int(ss) + int(sms.ljust(3, "0")[:3]) / 1000.0
        end = int(eh) * 3600 + int(em) * 60 + int(es) + int(ems.ljust(3, "0")[:3]) / 1000.0
        if end <= start:
            end = start + 0.5
        out.append({"start": start, "end": end, "jp": text, "zh": ""})
    return out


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
    if len(compact) >= 4 and len(set(compact)) <= 2 and _SINGLE_CHAR_REPEAT_RE.search(compact):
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


_ZH_MOAN_RE = re.compile(
    r"^[啊嗯唔哈呼呜哦呃唉噢呀哇呵嘿哼嘶]+[——\-―ー〜～…!！?？。、，\s]*$"
)
_ZH_PERIODIC_ENDING_RE = re.compile(
    r"^(?:晚安|再见|拜拜|谢谢观看|感谢观看|辛苦了)$"
)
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
                    phrase_cache = {str(k): str(v) for k, v in saved_cache.items() if k and v}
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
            key = _STRIP_PUNCT_RE.sub("", src_txt) if use_cache and is_cacheable_short_phrase(src_txt) else ""
            if key and key in pending_key_to_indices:
                for dup_idx in pending_key_to_indices[key]:
                    segments[dup_idx]["zh"] = zh_clean
            if key and _is_clean_cache_translation(zh_clean) and key not in phrase_cache:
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
        if use_cache and is_cacheable_short_phrase(src_txt):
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
                        refined.extend(sc.rstrip("，,、") if idx < len(sub_chunks) - 1 else sc for idx, sc in enumerate(sub_chunks))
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


def translate_fills(base, fills, translate, cancel, checkpoint=None):
    """Translate each gap separately. Keep the main translation and cue boundaries intact."""
    output = [s for s in base if s.get("zh", "").strip()]
    cache = {}
    if checkpoint and checkpoint.is_file():
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cache = saved
        except (OSError, ValueError):
            pass
    for item in fills:
        if cancel.is_set():
            raise RuntimeError("cancelled")
        a, b, text = item["start"], item["end"], item["jp"]
        if b <= a or any(a < s["end"] and s["start"] < b for s in output):
            continue
        before = [s["zh"] for s in base if s.get("zh") and 0 <= a - s["end"] < 14][-2:]
        after = [s["jp"] for s in base if 0 <= s["start"] - b < 14][:2]
        key = json.dumps([a, b, text, before, after], ensure_ascii=False)
        if key not in cache:
            lines = translate([text], before, after)
            if len(lines) != 1:
                raise RuntimeError("补句翻译返回行数异常")
            cache[key] = sanitize_zh_line(lines[0])
            if checkpoint:
                _atomic_write_json(checkpoint, cache)
        if cache[key]:
            output.append(dict(item, zh=cache[key]))
    output.sort(key=lambda r: r["start"])
    if any(x["end"] > y["start"] for x, y in zip(output, output[1:])):
        raise RuntimeError("低声补漏底稿存在重叠，已停止写出")
    return output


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
    sanitized, _ = _remove_window_stat_hallucinations(sanitized, window_sec=55.0, text_key="zh")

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
            near_prev and core_key and len(core_key) <= 10 and core_key == _zh_dedup_core_key(prev_norm)
        )
        same_as_prev = (norm == prev_norm) or same_core
        # Tighten 4+ char near-identical echoes within 3.5s to a single clean line (extending its end slightly)
        if same_as_prev and len(core_key) >= 4 and gap_prev <= 3.5 and cleaned:
            cur_end = float(item.get("end", cur_start))
            cleaned[-1]["end"] = max(float(cleaned[-1].get("end", prev_start)), min(cur_end, prev_start + 5.0))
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
            gap = float(cleaned[i + 1].get("start", 0.0)) - float(cleaned[i].get("start", 0.0))
            if 25.0 <= gap <= 35.0:
                n_next = _STRIP_PUNCT_RE.sub("", str(cleaned[i + 1].get("zh") or ""))
                if n_next == ni:
                    chain = [i, i + 1]
                    j = i + 2
                    while j < n:
                        g2 = float(cleaned[j].get("start", 0.0)) - float(cleaned[chain[-1]].get("start", 0.0))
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


def _remove_periodic_30s_hallucinations(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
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
        gap = float(segments[i + 1].get("start", 0.0)) - float(segments[i].get("start", 0.0))
        if 25.0 <= gap <= 35.0:
            norm_next = _STRIP_PUNCT_RE.sub("", str(segments[i + 1].get("jp") or ""))
            if norm_next == norm_i:
                # Collect the full periodic chain
                chain = [i, i + 1]
                j = i + 2
                while j < n:
                    g2 = float(segments[j].get("start", 0.0)) - float(segments[chain[-1]].get("start", 0.0))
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

    norms = [_STRIP_PUNCT_RE.sub("", str(s.get(text_key) or "")).lower() for s in segments]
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
            trigger_high = (rep_len >= 5 and cnt >= 5) or (2 <= rep_len <= 4 and cnt >= 6)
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
    return [seg for idx, seg in enumerate(segments) if idx not in drop_indices], len(drop_indices)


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
        if _opt_float(seg.get("avg_prob")) is not None or _opt_float(seg.get("no_speech_prob")) is not None:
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
        max_repeat_extra = 1 if len(norm) <= 3 else 2  # allow max 2 consecutive short lines, 3 longer lines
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
    cleaned, dropped_window = _remove_window_stat_hallucinations(cleaned, window_sec=55.0, text_key="jp")
    before_periodic = len(cleaned)
    cleaned = _remove_periodic_30s_hallucinations(cleaned)
    dropped_rule += max(0, before_periodic - len(cleaned))
    if stats is not None:
        kept_probs = [v for v in (_opt_float(s.get("avg_prob")) for s in cleaned) if v is not None]
        stats.update(
            {
                "prob_segments": prob_segments,
                "dropped_prob": dropped_prob,
                "dropped_rule": dropped_rule,
                "dropped_window": dropped_window,
                "mean_prob_kept": round(sum(kept_probs) / len(kept_probs), 4) if kept_probs else None,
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
            elif prev_jp[-1] in ("の", "が", "を", "に", "で", "と", "は", "も", "て", "ば", "し"):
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
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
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
    return "\n".join(f"{jp}->{zh} #{note}" if note else f"{jp}->{zh}" for jp, zh, note in entries)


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


def sanitize_zh_line(text: str) -> str:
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
                s = v + s[len(k):]
            s = re.sub(rf"(^|[\s，,。.！!？?、]){re.escape(k)}(?=$|[\s，,。.！!？?、])", rf"\1{v}", s)
        s = _KANA_RE.sub("", s)
        s = re.sub(r"\s{2,}", " ", s)
        s = re.sub(r"([，,、])\s*([。.！!？?])", r"\2", s)
        s = re.sub(r"^[，,、\s]+", "", s)

    # Normalize common English spoken word before foreign-noise stripping
    s = re.sub(r"(?<![A-Za-z])sex(?![A-Za-z])", "做爱", s, flags=re.IGNORECASE)

    # Filter or strip stray Latin/accented foreign noise fragments from panting/hallucinated segments
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", s))
    if not has_cjk:
        if _ACCENTED_LATIN_RE.search(s):
            return ""
        words = _LATIN_WORD_RE.findall(s)
        if words and any(w.lower() not in _ALLOWED_LATIN_WORDS for w in words):
            return ""
    else:
        def _keep_latin(m: re.Match[str]) -> str:
            w = m.group(0)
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

    def ensure_running(self, timeout_sec: int = 120, cancel_event: Optional[threading.Event] = None) -> None:
        with self._lock:
            if is_default_llm_healthy(timeout=2.0):
                log.info("Default LLM server already running at %s", DEFAULT_TRANSLATE_URL)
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
                    raise RuntimeError(f"Local LLM exited unexpectedly with code {self._proc.returncode}")
            time.sleep(2.0)
        raise RuntimeError(f"Local LLM server did not become healthy within {timeout_sec}s")

    def stop_if_owned(self) -> bool:
        with self._lock:
            if not self._started_by_worker or self._proc is None:
                return False
            proc = self._proc
            self._proc = None
            self._started_by_worker = False

        if proc.poll() is not None:
            return False
        log.info("Queue empty; stopping worker-started LLM (pid=%s) to free memory...", proc.pid)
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
                timeout=120.0,
            )
            choices = resp.get("choices") or []
            if not choices:
                raise RuntimeError("Empty LLM response choices")
            return str((choices[0].get("message") or {}).get("content") or "").strip()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                delay = (2 ** attempt) + random.uniform(0.1, 0.9)
                log.warning(
                    "LLM request failed (attempt %d/%d): %s; retrying in %.1fs...",
                    attempt + 1,
                    retries + 1,
                    exc,
                    delay,
                )
                time.sleep(delay)
    raise last_exc if last_exc else RuntimeError("LLM request failed")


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
) -> List[str]:
    if not lines:
        return []
    next_ctx = list(next_src or [])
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
            out = [out[-1] if out else lines[0]]
        else:
            mid = len(lines) // 2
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
            )
            return left + right

    final: List[str] = []
    for idx, (jp, zh) in enumerate(zip(lines, out)):
        zh_clean = collapse_repeats(zh)
        if source_lang == "ja" and needs_retry_translation(jp, zh_clean):
            try:
                single_gloss = match_batch_glossary([jp], glossary, limit=8)
                single_prev = (prev_zh + final)[-context_window:] if context_window > 0 else []
                single_next = (lines[idx + 1:] + next_ctx)[:context_window] if context_window > 0 else []
                retry_raw = translate_chat_call(
                    endpoint_url,
                    model_name,
                    api_key,
                    [jp],
                    single_prev,
                    single_gloss,
                    next_src=single_next,
                    source_lang=source_lang,
                    context_window=context_window,
                    max_retries=min(2, max_retries),
                    proxy_url=proxy_url,
                    temperature=0.2,
                    frequency_penalty=0.25,
                )
                retry_lines = clean_model_lines(retry_raw)
                if retry_lines:
                    cand = collapse_repeats(retry_lines[0])
                    if cand and not _REPEAT_CHUNK_RE.search(cand) and not _PROMPT_LEAK_RE.search(cand):
                        zh_clean = cand
            except Exception as exc:
                log.warning("Single-line retry failed: %s", exc)
        final.append(sanitize_zh_line(zh_clean))
    return final


class WorkerState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.start_time = time.time()
        self.queue: Deque[str] = deque()
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.cancel_events: Dict[str, threading.Event] = {}
        self.current_job_id: Optional[str] = None
        self.wakeup = threading.Event()
        self.llm = ManagedLLMManager()
        self.shutdown_event = threading.Event()

    def enqueue(self, job_id: str, audio_path: Optional[Path], meta: Dict[str, Any]) -> Dict[str, Any]:
        whisper_model = str(meta.get("whisper_model") or "small").strip() or "small"
        source_language = str(meta.get("source_language") or "ja").strip().lower() or "ja"
        job = {
            "job_id": job_id,
            "status": "queued",
            "stage": "排队等待中",
            "progress": 0,
            "whisper_model": whisper_model,
            "source_language": source_language,
            "asr_mode": str(meta.get("asr_mode") or "whisper").strip(),
            "audio_normalize": bool(meta.get("audio_normalize", False)),
            "asr_seconds": {},
            "auto_review": bool(meta.get("auto_review", False)),
            "review": {},
            "detected_language": "",
            "translate_api_url": str(meta.get("translate_api_url") or "").strip(),
            "translate_api_key": str(meta.get("translate_api_key") or "").strip(),
            "translate_model": str(meta.get("translate_model") or "").strip(),
            "translate_proxy": str(meta.get("translate_proxy") or "").strip(),
            "batch_size": _clamp_int(meta.get("batch_size"), BATCH_SIZE, 1, 50),
            "context_window": _clamp_int(meta.get("context_window"), CONTEXT_LINES, 0, 10),
            "max_retries": _clamp_int(meta.get("max_retries"), 3, 0, 10),
            "vad_threshold": _clamp_float(meta.get("vad_threshold"), 0.0, 0.0, 0.9),
            "enable_checkpoint": bool(meta.get("enable_checkpoint", True)),
            "input_jp_srt": str(meta.get("input_jp_srt") or "").strip(),
            "number": str(meta.get("number") or ""),
            "title_zh": str(meta.get("title_zh") or ""),
            "actors": list(meta.get("actors") or []),
            "glossary": normalize_glossary(meta.get("glossary") or []),
            "audio_path": str(audio_path) if audio_path else "",
            "segments": 0,
            "whisper_sec": 0.0,
            "translate_sec": 0.0,
            "error": "",
            "srt_text": "",
            "jp_srt_text": "",
            "created_at": time.time(),
            "updated_at": time.time(),
            "finished_at": 0.0,
        }
        with self.lock:
            self.jobs[job_id] = job
            self.cancel_events[job_id] = threading.Event()
            self.queue.append(job_id)
            self._prune_old_jobs()
        self.wakeup.set()
        return self.public_job(job_id)  # type: ignore

    def _prune_old_jobs(self) -> None:
        cutoff = time.time() - 6 * 3600
        finished_ids = [jid for jid, j in self.jobs.items() if j["status"] in ("done", "error", "cancelled")]
        if len(finished_ids) <= 20:
            return
        finished_ids.sort(key=lambda jid: self.jobs[jid].get("finished_at", 0.0))
        for jid in finished_ids[:-20]:
            if self.jobs[jid].get("finished_at", 0.0) < cutoff or len(finished_ids) > 40:
                self.jobs.pop(jid, None)
                self.cancel_events.pop(jid, None)

    def public_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            j = self.jobs.get(job_id)
            if not j:
                return None
            return {
                "job_id": j["job_id"],
                "status": j["status"],
                "stage": j["stage"],
                "progress": int(j["progress"]),
                "whisper_model": j["whisper_model"],
                "source_language": j.get("source_language", "ja"),
                "asr_mode": j["asr_mode"],
                "asr_seconds": j["asr_seconds"],
                "review": j.get("review", {}),
                "detected_language": j.get("detected_language", ""),
                "translate_model": j["translate_model"] or DEFAULT_TRANSLATE_MODEL,
                "number": j["number"],
                "title_zh": j["title_zh"],
                "segments": j["segments"],
                "whisper_sec": round(float(j["whisper_sec"]), 1),
                "translate_sec": round(float(j["translate_sec"]), 1),
                "error": j["error"],
                "srt_text": j["srt_text"],
                "jp_srt_text": j["jp_srt_text"],
                "created_at": j["created_at"],
                "updated_at": j["updated_at"],
                "finished_at": j["finished_at"],
            }

    def update(self, job_id: str, **kwargs: Any) -> None:
        with self.lock:
            j = self.jobs.get(job_id)
            if not j:
                return
            j.update(kwargs)
            j["updated_at"] = time.time()

    def cancel(self, job_id: str) -> bool:
        with self.lock:
            if job_id not in self.jobs:
                return False
            ev = self.cancel_events.get(job_id)
            if ev:
                ev.set()
            j = self.jobs[job_id]
            if j["status"] == "queued":
                j["status"] = "cancelled"
                j["stage"] = "已取消"
                j["finished_at"] = time.time()
                self._cleanup_audio(j.get("audio_path", ""))
            return True

    def health(self) -> Dict[str, Any]:
        with self.lock:
            cur = None
            if self.current_job_id and self.current_job_id in self.jobs:
                cj = self.jobs[self.current_job_id]
                cur = {
                    "job_id": cj["job_id"],
                    "number": cj["number"],
                    "title_zh": cj["title_zh"],
                    "status": cj["status"],
                    "stage": cj["stage"],
                    "progress": int(cj["progress"]),
                    "whisper_model": cj["whisper_model"],
                    "asr_mode": cj["asr_mode"],
                    "translate_model": cj["translate_model"] or DEFAULT_TRANSLATE_MODEL,
                }
            q_size = sum(1 for jid in self.queue if self.jobs.get(jid, {}).get("status") == "queued")
            busy = self.current_job_id is not None
        scene_ready = bool(jp_review and getattr(jp_review, "scene_ready", lambda: False)())
        return {
            "ok": True,
            "busy": busy,
            "queue_size": q_size,
            "current_job": cur,
            "sakura_running": is_default_llm_healthy(timeout=1.5),
            "whisper_models": PRESET_WHISPER_MODELS,
            "asr_modes": available_asr_modes(),
            "review_ready": bool(jp_review and jp_review.ready()),
            "scene_review_ready": scene_ready,
            "dialogue_review_ready": scene_ready and bool(getattr(jp_review, "DIALOGUE_REVIEW", False)),
            "whisper_backend": resolve_whisper_backend(),
            "custom_models_supported": True,
            "retranslate_from_srt_supported": True,
            "default_translate_model": DEFAULT_TRANSLATE_MODEL,
            "uptime_sec": int(time.time() - self.start_time),
        }

    @staticmethod
    def _cleanup_audio(path_str: str) -> None:
        if not path_str:
            return
        try:
            p = Path(path_str)
            if p.exists():
                p.unlink()
        except Exception:
            pass

    def _whisper_progress(self, job_id: str, percent: int, count: int) -> None:
        if self.jobs[job_id]["asr_mode"] != "whisper":
            percent = 5 + (percent - 5) // 4
        self.update(job_id, progress=percent, segments=count)

    def _transcribe_with_whispercpp(
        self,
        job_id: str,
        audio_path: str,
        whisper_model: str,
        whisper_lang_arg: Optional[str],
        cancel_ev: Optional[threading.Event],
        checkpoint_dir: Optional[Path] = None,
    ) -> Tuple[List[Dict[str, Any]], str]:
        lang_label = "自动检测" if whisper_lang_arg is None else whisper_lang_arg
        self.update(job_id, stage=f"Whisper ({whisper_model}/{lang_label}, Metal GPU) 听写字幕中...", progress=5)
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--whispercpp-worker",
            str(audio_path),
            str(whisper_model),
            str(WHISPER_CPP_MODELS_DIR),
            str(whisper_lang_arg or ""),
        ]
        if checkpoint_dir is not None:
            cmd.append(str(checkpoint_dir))
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        raw_segments: List[Dict[str, Any]] = []
        duration = 1.0
        detected_lang = str(whisper_lang_arg or "ja").lower()
        stderr_lines: List[str] = []

        def _drain_stderr() -> None:
            if not proc.stderr:
                return
            for line in proc.stderr:
                if len(stderr_lines) < 40:
                    stderr_lines.append(line.rstrip())

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if cancel_ev and cancel_ev.is_set():
                    proc.terminate()
                    raise RuntimeError("cancelled")
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                etype = ev.get("type")
                if etype == "meta":
                    duration = max(1.0, float(ev.get("duration") or 1.0))
                    detected_lang = str(ev.get("language") or detected_lang).lower()
                    total_chunks = int(ev.get("chunks") or 0)
                    log.info("[%s] whispercpp plan: duration=%.1fs, chunks=%d", job_id, duration, total_chunks)
                    self.update(job_id, detected_language=detected_lang)
                elif etype == "chunk_resumed":
                    comp = int(ev.get("completed") or 0)
                    tot = int(ev.get("total") or 1)
                    log.info("[%s] resumed whispercpp checkpoint: %d/%d chunks", job_id, comp, tot)
                    self.update(
                        job_id,
                        stage=f"命中听写断点，跳过已完成分块 {comp}/{tot}...",
                        segments=int(ev.get("merged_segs") or 0),
                    )
                elif etype == "chunk_start":
                    idx = int(ev.get("index") or 1)
                    tot = int(ev.get("total") or 1)
                    self.update(
                        job_id,
                        stage=f"Whisper ({whisper_model}/{lang_label}, Metal GPU) 分块 {idx}/{tot} 听写中...",
                    )
                elif etype == "retry":
                    idx = int(ev.get("index") or 1)
                    tot = int(ev.get("total") or 1)
                    log.warning(
                        "[%s] chunk %d/%d health retry: reason=%s, mode=%s",
                        job_id,
                        idx,
                        tot,
                        ev.get("reason"),
                        ev.get("mode"),
                    )
                    self.update(
                        job_id,
                        stage=f"Whisper ({whisper_model}, Metal GPU) 分块 {idx}/{tot} 自动降级重试中...",
                    )
                elif etype == "vad_skip_retry":
                    log.info(
                        "[%s] chunk %s/%s skipped retry via FireRedVAD: reason=%s, vad_speech=%s",
                        job_id,
                        ev.get("index"),
                        ev.get("total"),
                        ev.get("reason"),
                        ev.get("vad_speech"),
                    )
                elif etype == "warn":
                    log.warning("[%s] whispercpp chunk %s warn: %s", job_id, ev.get("index"), ev.get("message"))
                elif etype == "chunk_done":
                    idx = int(ev.get("index") or 1)
                    tot = int(ev.get("total") or 1)
                    end_sec = float(ev.get("end") or 0.0)
                    pct = 5 + int(min(1.0, end_sec / duration) * 43)
                    log.info(
                        "[%s] chunk %d/%d done: mode=%s, health=%s, raw=%s, merged=%s",
                        job_id,
                        idx,
                        tot,
                        ev.get("mode"),
                        ev.get("health"),
                        ev.get("raw_segs"),
                        ev.get("merged_segs"),
                    )
                    self._whisper_progress(job_id, pct, int(ev.get("merged_segs") or 0))
                elif etype == "seg":
                    raw_segments.append(
                        _copy_prob_meta(
                            ev,
                            {
                                "start": float(ev.get("start", 0.0)),
                                "end": float(ev.get("end", 0.0)),
                                "text": str(ev.get("text") or "").strip(),
                            },
                        )
                    )
            rc = proc.wait()
            err_thread.join(timeout=2.0)
            if rc != 0:
                tail = " | ".join(stderr_lines[-5:])
                raise RuntimeError(f"whispercpp exited with code {rc}: {tail}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except Exception:
                    proc.kill()
            self._cleanup_audio(audio_path)
        return raw_segments, detected_lang

    def _transcribe_with_faster_whisper(
        self,
        job_id: str,
        audio_path: str,
        whisper_model: str,
        whisper_lang_arg: Optional[str],
        vad_threshold: float,
        cancel_ev: Optional[threading.Event],
    ) -> Tuple[List[Dict[str, Any]], str]:
        from faster_whisper import WhisperModel

        kwargs: Dict[str, Any] = {
            "device": WHISPER_DEVICE,
            "compute_type": WHISPER_COMPUTE_TYPE,
        }
        if WHISPER_DEVICE == "cpu":
            kwargs["cpu_threads"] = CPU_THREADS
        model = WhisperModel(whisper_model, **kwargs)
        lang_label = "自动检测" if whisper_lang_arg is None else whisper_lang_arg
        try:
            self.update(job_id, stage=f"Whisper ({whisper_model}/{lang_label}) 听写字幕中...", progress=5)
            tx_kwargs: Dict[str, Any] = {
                "language": whisper_lang_arg,
                "beam_size": 5,
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.65,
                "compression_ratio_threshold": 2.4,
                "log_prob_threshold": -1.0,
                "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            }
            if str(whisper_lang_arg or "").strip().lower() == "ja" and DEFAULT_JA_INITIAL_PROMPT:
                tx_kwargs["initial_prompt"] = DEFAULT_JA_INITIAL_PROMPT
            if vad_threshold <= 0.0:
                tx_kwargs["vad_filter"] = False
            else:
                tx_kwargs["vad_filter"] = True
                tx_kwargs["vad_parameters"] = {
                    "threshold": vad_threshold,
                    "min_silence_duration_ms": 700,
                    "speech_pad_ms": 300,
                }
            seg_iter, info = model.transcribe(audio_path, **tx_kwargs)
            detected_lang = str(getattr(info, "language", "") or whisper_lang_arg or "ja").lower()
            self.update(job_id, detected_language=detected_lang)
            duration = max(1.0, float(getattr(info, "duration", 1.0) or 1.0))
            raw_segments: List[Dict[str, Any]] = []
            for seg in seg_iter:
                if cancel_ev and cancel_ev.is_set():
                    raise RuntimeError("cancelled")
                seg_item: Dict[str, Any] = {
                    "start": float(seg.start),
                    "end": float(seg.end),
                    "text": str(seg.text or "").strip(),
                }
                fw_logprob = _opt_float(getattr(seg, "avg_logprob", None))
                if fw_logprob is not None:
                    seg_item["avg_logprob"] = round(fw_logprob, 4)
                    seg_item["avg_prob"] = round(math.exp(max(-20.0, fw_logprob)), 4)
                fw_nsp = _opt_float(getattr(seg, "no_speech_prob", None))
                if fw_nsp is not None:
                    seg_item["no_speech_prob"] = round(fw_nsp, 4)
                fw_cr = _opt_float(getattr(seg, "compression_ratio", None))
                if fw_cr is not None:
                    seg_item["compression_ratio"] = round(fw_cr, 4)
                raw_segments.append(seg_item)
                pct = 5 + int(min(1.0, float(seg.end) / duration) * 43)
                self._whisper_progress(job_id, pct, len(raw_segments))
            return raw_segments, detected_lang
        finally:
            del model
            gc.collect()
            self._cleanup_audio(audio_path)

    def _run_job(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            cancel_ev = self.cancel_events.get(job_id)
            if not job or job["status"] == "cancelled":
                return
            audio_path = job["audio_path"]
            whisper_model = job["whisper_model"]
            source_language = job.get("source_language", "ja")
            mode = job["asr_mode"]
            normalize = job["audio_normalize"]
            custom_api_url = job["translate_api_url"]
            custom_api_key = job["translate_api_key"]
            custom_model = job["translate_model"]
            translate_proxy = job.get("translate_proxy", "")
            batch_size = int(job.get("batch_size", BATCH_SIZE))
            context_window = int(job.get("context_window", CONTEXT_LINES))
            max_retries = int(job.get("max_retries", 3))
            vad_threshold = float(job.get("vad_threshold", 0.0))
            enable_checkpoint = bool(job.get("enable_checkpoint", True))
            input_jp_srt = str(job.get("input_jp_srt") or "").strip()
            glossary = list(job["glossary"])
            number = job["number"]
            self.current_job_id = job_id

        review = {}
        review_tmp = None
        requested = job["auto_review"] and mode == "quiet" and source_language == "ja" and not input_jp_srt
        if requested:
            if custom_api_url:
                review = {"state": "custom_model"}
            elif not jp_review or not jp_review.ready():
                review = {"state": "unavailable"}
        review_enabled = requested and not review
        ckpt_dir: Optional[Path] = None
        if enable_checkpoint and not input_jp_srt and audio_path:
            try:
                prune_expired_checkpoints(CHECKPOINT_DIR, CHECKPOINT_TTL_SEC)
                tx_model_key = custom_model or DEFAULT_TRANSLATE_MODEL
                fp = compute_audio_fingerprint(audio_path, whisper_model, source_language, vad_threshold,
                                               tx_model_key, mode, normalize)
                ckpt_dir = CHECKPOINT_DIR / fp
                ckpt_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                log.warning("[%s] Checkpoint init skipped: %s", job_id, exc)
                ckpt_dir = None

        log.info(
            "[%s] Starting job %s (whisper=%s, lang=%s, vad=%.2f, ckpt=%s, reuse_srt=%s, custom_llm=%s, batch=%d, ctx=%d, retries=%d, glossary=%d)",
            job_id,
            number,
            whisper_model,
            source_language,
            vad_threshold,
            ckpt_dir.name if ckpt_dir else "off",
            bool(input_jp_srt),
            bool(custom_api_url),
            batch_size,
            context_window,
            max_retries,
            len(glossary),
        )
        try:
            asr_dir = ckpt_dir
            if review_enabled and asr_dir is None:
                review_tmp = tempfile.TemporaryDirectory(prefix="review-", dir=TMP_DIR)
                asr_dir = Path(review_tmp.name)
            # --- Stage A: Whisper Transcription (with checkpoint / .ja.srt reuse) ---
            stage_a_file = (ckpt_dir / "stage_a.json") if ckpt_dir else None
            segments: List[Dict[str, Any]] = []
            detected_lang = ""
            jp_srt = ""
            t0 = time.time()
            min_seconds = 0.0 if mode == "quiet" else 0.3
            resumed_stage_a = False
            if input_jp_srt:
                parsed_segs = parse_srt_to_segments(input_jp_srt)
                if not parsed_segs:
                    raise RuntimeError("传入的原文 .ja.srt 未包含有效台词")
                detected_lang = source_language if source_language not in ("", "auto") else "ja"
                if detected_lang == "ja" and mode != "quiet":
                    parsed_segs = merge_fragmented_jp_segments(parsed_segs)
                segments = parsed_segs
                jp_srt = build_srt(segments, text_key="jp", min_seconds=min_seconds)
                resumed_stage_a = True
                log.info("[%s] Reused input .ja.srt: %d segments after merge/dedup (skipped Whisper)", job_id, len(segments))
                self.update(
                    job_id,
                    status="transcribing",
                    stage="复用原文 .ja.srt 缓存，跳过听写...",
                    detected_language=detected_lang,
                    whisper_sec=0.0,
                    segments=len(segments),
                    progress=49,
                )
            elif stage_a_file is not None and stage_a_file.is_file():
                try:
                    sa = json.loads(stage_a_file.read_text(encoding="utf-8"))
                    saved_segs = sa.get("segments") or []
                    if isinstance(saved_segs, list) and saved_segs:
                        segments = saved_segs
                        detected_lang = str(sa.get("detected_lang") or source_language or "ja").lower()
                        jp_srt = str(sa.get("jp_srt") or build_srt(segments, text_key="jp", min_seconds=min_seconds))
                        resumed_stage_a = True
                        if not review_enabled:
                            self._cleanup_audio(audio_path)
                        log.info("[%s] Resumed Stage A checkpoint: %d segments (skipped Whisper)", job_id, len(segments))
                        self.update(job_id, status="transcribing", detected_language=detected_lang, whisper_sec=0.0, segments=len(segments), progress=49)
                except Exception as exc:
                    log.warning("[%s] Failed to load Stage A checkpoint: %s", job_id, exc)

            if not resumed_stage_a:
                # Unload any previously started Sakura LLM before running Whisper on unified-memory GPUs
                self.llm.stop_if_owned()
                self.update(job_id, status="transcribing", stage="准备听写模型...", progress=3)
                lang_arg = None if source_language in ("", "auto") else source_language
                use_cpp = resolve_whisper_backend() == "whispercpp" and _can_use_whispercpp(whisper_model, vad_threshold)

                def original(path: str) -> List[Dict[str, Any]]:
                    nonlocal detected_lang
                    if use_cpp:
                        raw, detected_lang = self._transcribe_with_whispercpp(
                            job_id, path, whisper_model, lang_arg, cancel_ev, checkpoint_dir=ckpt_dir
                        )
                    else:
                        raw, detected_lang = self._transcribe_with_faster_whisper(
                            job_id, path, whisper_model, lang_arg, vad_threshold, cancel_ev
                        )
                    stats: Dict[str, Any] = {}
                    rows = filter_segments(raw, stats=stats)
                    if str(detected_lang or source_language).lower() == "ja":
                        rows = merge_fragmented_jp_segments(rows)
                    log.info("[%s] Whisper raw=%d merged=%d stats=%s", job_id, len(raw), len(rows), stats)
                    return rows

                if mode == "whisper":
                    segments = original(audio_path)
                else:
                    if source_language != "ja" or mode not in available_asr_modes():
                        raise RuntimeError("听写方案不可用，请确认源语言为日语并安装多路 Worker")
                    def report(title: str, progress: int, seconds: dict) -> None:
                        self.update(job_id, stage=title, progress=progress, asr_seconds=seconds)
                        log.info("[%s] %s %s elapsed=%s", job_id, mode, title, seconds)

                    model_path = Path(WHISPER_CPP_MODELS_DIR) / f"ggml-{whisper_model}.bin"
                    if whisper_model.endswith(".bin"):
                        model_path = Path(whisper_model).resolve()
                    segments = jp_ensemble.transcribe(
                        audio_path, mode, normalize, original, model_path if use_cpp else None,
                        cancel_ev, asr_dir, report, parse_srt_to_segments, filter_segments
                    )
                    if not review_enabled:
                        self._cleanup_audio(audio_path)
                    detected_lang = "ja"
                whisper_sec = time.time() - t0
                self.update(job_id, whisper_sec=whisper_sec, segments=len(segments), progress=49)

                if not segments:
                    raise RuntimeError("听写未识别到有效台词")

                jp_srt = build_srt(segments, text_key="jp", min_seconds=min_seconds)
                if stage_a_file is not None:
                    try:
                        _atomic_write_json(
                            stage_a_file,
                            {"detected_lang": detected_lang, "segments": segments, "jp_srt": jp_srt},
                        )
                    except Exception as exc:
                        log.warning("[%s] Failed to save Stage A checkpoint: %s", job_id, exc)

            # --- Stage B: LLM Translation (custom API or managed default local LLM) ---
            t1 = time.time()
            if custom_api_url:
                endpoint_url = normalize_chat_completions_url(custom_api_url)
                model_name = custom_model or DEFAULT_TRANSLATE_MODEL
                api_key = custom_api_key
                self.update(job_id, status="translating", stage=f"调用自定义模型 {model_name} 精翻中...", progress=50)
            else:
                endpoint_url = normalize_chat_completions_url(DEFAULT_TRANSLATE_URL)
                model_name = custom_model or DEFAULT_TRANSLATE_MODEL
                api_key = custom_api_key or DEFAULT_TRANSLATE_API_KEY
                self.update(job_id, status="translating", stage=f"正在按需准备 {model_name}...", progress=50)
                self.llm.ensure_running(timeout_sec=120, cancel_event=cancel_ev)

            def _translate_chunk(batch_src: List[str], prev_ctx: List[str], next_ctx: List[str]) -> List[str]:
                return translate_batch_aligned(
                    endpoint_url,
                    model_name,
                    api_key,
                    batch_src,
                    prev_ctx,
                    glossary,
                    next_src=next_ctx,
                    source_lang=detected_lang,
                    context_window=context_window,
                    max_retries=max_retries,
                    proxy_url=translate_proxy,
                )

            def _on_tx_progress(first_num: int, last_num: int, total_num: int) -> None:
                self.update(
                    job_id,
                    stage=f"{model_name} 精翻中 ({first_num}-{last_num}/{total_num}, 语言={detected_lang})",
                    progress=50 + int(((first_num - 1) / max(1, total_num)) * 47),
                )

            raw_tx_count = len(segments)
            if mode == "quiet":
                fills = [s for s in segments if s.get("fill")]
                segments = [s for s in segments if not s.get("fill")]
            stage_b_file = (ckpt_dir / "stage_b.json") if ckpt_dir else None
            segments, cache_hits = translate_segments_with_cache(
                segments=segments,
                batch_size=batch_size,
                context_window=context_window,
                translate_fn=_translate_chunk,
                progress_cb=_on_tx_progress,
                cancel_ev=cancel_ev,
                source_lang=detected_lang,
                checkpoint_path=stage_b_file,
            )
            if mode == "quiet":
                self.update(job_id, stage=f"精翻空档补句（{len(fills)} 条）", progress=97)
                segments = translate_fills(segments, fills, _translate_chunk, cancel_ev,
                                           ckpt_dir / "fills.json" if ckpt_dir else None)
            else:
                segments = postprocess_zh_segments(segments, min_display_sec=0.85)

            translate_sec = time.time() - t1
            zh_srt = build_srt(segments, text_key="zh", min_seconds=min_seconds)
            if review_enabled:
                def review_progress(label):
                    self.update(job_id, stage=f"自动复核 · {label}", progress=98)
                try:
                    self.llm.stop_if_owned()
                    if is_default_llm_healthy(timeout=1.0):
                        review = {"state": "external_llm"}
                    else:
                        jp_srt, zh_srt, review = jp_review.run(
                            audio_path, jp_srt, zh_srt, asr_dir, cancel_ev, review_progress,
                            parse_srt_to_segments, build_srt,
                        )
                except Exception as exc:
                    if cancel_ev.is_set() or str(exc) == "cancelled":
                        raise RuntimeError("cancelled") from exc
                    log.warning("[%s] Review skipped, retaining both original tracks (%s)", job_id, type(exc).__name__)
                    review = {"state": "fallback", "error_type": type(exc).__name__}
                finally:
                    self._cleanup_audio(audio_path)
                if cancel_ev.is_set():
                    raise RuntimeError("cancelled")
            if ckpt_dir is not None and ckpt_dir.exists():
                shutil.rmtree(ckpt_dir, ignore_errors=True)
            log.info(
                "[%s] Translation finished in %.1fs (%d -> %d segments, cache_hits=%d, batch=%d, model=%s)",
                job_id,
                translate_sec,
                raw_tx_count,
                len(segments),
                cache_hits,
                batch_size,
                model_name,
            )
            self.update(
                job_id,
                status="done",
                stage=("精翻完成" if not review else
                       f"自动复核完成，修改 {review['changed']} 处" if review.get("state") == "done" else
                       "未完成自动复核，保留精翻底稿"),
                review=review,
                progress=100,
                segments=len(segments) - review.get("merged", 0),
                translate_sec=translate_sec,
                srt_text=zh_srt,
                jp_srt_text=jp_srt,
                finished_at=time.time(),
            )
        except Exception as exc:
            err_msg = str(exc)
            status = "cancelled" if err_msg == "cancelled" else "error"
            log.error("[%s] Job %s: %s", job_id, status, err_msg)
            self._cleanup_audio(audio_path)
            self.update(
                job_id,
                status=status,
                stage="已取消" if status == "cancelled" else f"失败: {err_msg[:80]}",
                error="" if status == "cancelled" else err_msg,
                finished_at=time.time(),
            )
        finally:
            if review_tmp:
                review_tmp.cleanup()
            with self.lock:
                self.current_job_id = None

    def worker_loop(self) -> None:
        log.info(
            "SubWorker background loop started (backend=%s, device=%s, compute=%s).",
            resolve_whisper_backend(),
            WHISPER_DEVICE,
            WHISPER_COMPUTE_TYPE,
        )
        while not self.shutdown_event.is_set():
            next_id: Optional[str] = None
            with self.lock:
                while self.queue:
                    cand = self.queue.popleft()
                    if self.jobs.get(cand, {}).get("status") == "queued":
                        next_id = cand
                        break
            if next_id:
                self._run_job(next_id)
                continue

            if self.llm.started_by_worker:
                self.wakeup.wait(timeout=SAKURA_STOP_GRACE_SEC)
                self.wakeup.clear()
                with self.lock:
                    has_more = any(self.jobs.get(jid, {}).get("status") == "queued" for jid in self.queue)
                if not has_more:
                    self.llm.stop_if_owned()
            else:
                self.wakeup.wait(timeout=5.0)
                self.wakeup.clear()


STATE = WorkerState()


class SubWorkerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        if args and isinstance(args[0], str) and ("/health" in args[0] or args[0].startswith("GET /jobs/")):
            return
        log.info("%s - %s", self.client_address[0], format % args)

    def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "/health" or path == "":
            self._send_json(200, STATE.health())
            return
        if path.startswith("/jobs/"):
            job_id = path[len("/jobs/"):].strip()
            info = STATE.public_job(job_id)
            if not info:
                self._send_json(404, {"ok": False, "error": "job not found"})
                return
            self._send_json(200, {"ok": True, **info})
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/")
        if path.startswith("/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/jobs/"):-len("/cancel")].strip("/")
            ok = STATE.cancel(job_id)
            self._send_json(200 if ok else 404, {"ok": ok, "job_id": job_id})
            return

        if path != "/jobs":
            self._send_json(404, {"ok": False, "error": "not found"})
            return

        try:
            content_len = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json(400, {"ok": False, "error": "invalid Content-Length"})
            return
        if content_len <= 0:
            self._send_json(400, {"ok": False, "error": "empty body"})
            return
        if content_len > 1024 * 1024 * 1024:
            self._send_json(413, {"ok": False, "error": "audio file too large"})
            return

        content_type = (self.headers.get("Content-Type") or "").lower()
        meta: Dict[str, Any] = {}
        meta_b64 = self.headers.get("X-Job-Meta") or ""
        if meta_b64:
            try:
                meta = json.loads(base64.b64decode(meta_b64).decode("utf-8"))
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"invalid X-Job-Meta: {exc}"})
                return

        job_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(meta.get("job_id") or "")) or uuid.uuid4().hex[:12]
        audio_path: Optional[Path] = TMP_DIR / f"{job_id}.wav"

        if "application/json" in content_type:
            raw = self.rfile.read(content_len)
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"invalid json: {exc}"})
                return
            meta.update({k: v for k, v in body.items() if k not in ("audio_b64", "audio_path", "jp_srt_text")})
            if body.get("job_id"):
                job_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("job_id"))) or job_id
                audio_path = TMP_DIR / f"{job_id}.wav"
            jp_srt_in = str(body.get("jp_srt_text") or "").strip()
            if jp_srt_in:
                meta["input_jp_srt"] = jp_srt_in
                audio_path = None
            elif body.get("audio_b64"):
                audio_path.write_bytes(base64.b64decode(body["audio_b64"]))
            elif body.get("audio_path") and Path(body["audio_path"]).is_file():
                import shutil

                shutil.copy2(body["audio_path"], audio_path)
            else:
                self._send_json(400, {"ok": False, "error": "missing audio_b64, audio_path, or jp_srt_text"})
                return
        else:
            remaining = content_len
            with open(audio_path, "wb") as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining > 0:
                audio_path.unlink(missing_ok=True)
                self._send_json(400, {"ok": False, "error": "incomplete upload"})
                return

        info = STATE.enqueue(job_id, audio_path, meta)
        self._send_json(202, {"ok": True, "job_id": job_id, "job": info})


class FastThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


def main() -> None:
    if len(sys.argv) >= 5 and sys.argv[1] == "--whispercpp-worker":
        audio_path = sys.argv[2]
        model_name = sys.argv[3]
        models_dir = sys.argv[4]
        lang = sys.argv[5] if len(sys.argv) >= 6 and sys.argv[5] else None
        ckpt_dir = sys.argv[6] if len(sys.argv) >= 7 and sys.argv[6] else None
        raise SystemExit(run_whispercpp_worker(audio_path, model_name, models_dir, lang, ckpt_dir))

    prune_expired_checkpoints(CHECKPOINT_DIR, CHECKPOINT_TTL_SEC)
    worker_thread = threading.Thread(target=STATE.worker_loop, daemon=True)
    worker_thread.start()

    server = FastThreadingHTTPServer((HOST, PORT), SubWorkerHandler)
    log.info("SubWorker HTTP server listening on http://%s:%d", HOST, PORT)

    def _handle_signal(signum: int, _frame: Any) -> None:
        log.info("Received signal %s, shutting down...", signum)
        STATE.shutdown_event.set()
        if STATE.current_job_id:
            STATE.cancel(STATE.current_job_id)
        STATE.wakeup.set()
        STATE.llm.stop_if_owned()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    server.serve_forever()
    worker_thread.join(timeout=8)


if __name__ == "__main__":
    main()
