"""One inference stage per process, so Metal memory is freed before the next model."""
from collections import defaultdict
import difflib
import functools
import json
import os
from pathlib import Path
import re
import sys
import wave

import numpy as np

from jp_fusion import fuse, review_ranges

SR = 16000


@functools.lru_cache(maxsize=8192)
def reading(text):
    import pykakasi
    if not hasattr(reading, "kakasi"):
        reading.kakasi = pykakasi.kakasi()
    return "".join(c for unit in reading.kakasi.convert(text) for c in unit["hira"]
                   if "ぁ" <= c <= "ん" or c == "ー")


def scan(wav, root):
    import sherpa_onnx as sherpa

    model = sherpa.OfflineRecognizer.from_transducer(
        encoder=str(root / "rz/encoder-epoch-99-avg-1.int8.onnx"),
        decoder=str(root / "rz/decoder-epoch-99-avg-1.onnx"),
        joiner=str(root / "rz/joiner-epoch-99-avg-1.int8.onnx"),
        tokens=str(root / "rz/tokens.txt"), num_threads=3, decoding_method="modified_beam_search")
    def decode(pcm):
        stream = model.create_stream()
        x = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
        stream.accept_waveform(SR, np.pad(x, (0, SR // 2)))
        model.decode_stream(stream)
        return reading(stream.result.text)

    rows = []
    pcm = wav.readframes(5 * SR)
    while pcm:
        rows.append(decode(pcm))
        pcm = pcm[2 * SR:] + wav.readframes(SR)
    duration = wav.getnframes() / SR
    found = candidates(rows, duration)
    # A cut can truncate a quiet consonant. Retry unmatched readings half a
    # second off-grid. These windows still count as a single model.
    nearby = defaultdict(list)
    for r in found:
        center = (r["start"] + r["end"]) / 2
        for pos in range(int(center) - 5, int(center) + 2):
            if abs(pos + 2.5 - center) < 3:
                nearby[pos].append(r["key"])
    starts = set()
    for i, key in enumerate(rows):
        if len(key) < 4 or len(set(key)) < 3:
            continue
        if any(k in key and len(k) >= .7 * len(key) for k in nearby[i]):
            continue
        for shift in (-1.5, -.5, .5, 1.5):
            if 0 <= i + shift < duration - 4:
                starts.add(i + shift)
    if starts:
        grid = [""] * (2 * len(rows))
        grid[::2] = rows
        for start in sorted(starts):
            wav.setpos(int(start * SR))
            grid[int(2 * start)] = decode(wav.readframes(5 * SR))
        found = candidates(grid, duration, step=.5)
    unique = {}
    for row in found:
        key = (row["key"], round((row["start"] + row["end"]) / 4))
        if key not in unique or unique[key]["count"] < row["count"]:
            unique[key] = row
    return list(unique.values())


def candidates(rows, duration, step=1):
    """Only the common reading in two or more overlapping windows is evidence."""
    span = int(5 / step)
    found = []
    for i, s in enumerate(rows):
        if len(s) < 4:
            continue
        for j in range(i + 1, min(i + span, len(rows))):
            match = difflib.SequenceMatcher(None, s, rows[j], autojunk=False).find_longest_match()
            key = s[match.a:match.a + match.size]
            if len(key) < 4 or len(set(key)) < 3:
                continue
            starts = [n for n in range(max(0, j - span + 1), min(i + span, len(rows))) if key in rows[n]]
            votes = max(([n for n in starts if h <= n < h + span] for h in starts if h <= i), key=len)
            lo, hi = max(votes) * step, min(duration, min(votes) * step + 5)
            if hi > lo:
                found.append(dict(start=lo, end=hi, key=key, src="D", count=len(votes)))
    return found


def clip(wav, start, end):
    wav.setpos(int(start * SR))
    return np.frombuffer(wav.readframes(int((end - start) * SR)), dtype="<i2").astype("float32") / 32768


def review_whisper(wav, windows, path):
    from pywhispercpp.model import Model
    model = Model(path, redirect_whispercpp_logs_to=os.devnull, print_progress=False,
                  print_realtime=False, n_threads=4)
    results = []
    for lo, hi in windows:
        for s in model.transcribe(clip(wav, lo, hi), language="ja", no_context=True,
                                  n_max_text_ctx=0, temperature=0., suppress_non_speech_tokens=True,
                                  extract_probability=True):
            results.append(dict(start=lo + s.t0 / 100, end=min(hi, lo + s.t1 / 100),
                                text=s.text, avg_prob=getattr(s, "probability", None)))
    return results


def review_qwen(wav, windows, root):
    from whisperjav.crispasr.aligner import CrispAligner
    from whisperjav.crispasr.engine import BindingEngine

    path = next((root / "hf/hub").glob("*/snapshots/*/qwen3-asr-1.7b-f16.gguf"))
    # The general model uses a tighter crop than Whisper to isolate weak replies.
    windows = [(max(lo, (lo + hi) / 2 - 4), min(hi, (lo + hi) / 2 + 4)) for lo, hi in windows]
    model = BindingEngine(path, "qwen3", use_gpu=True, n_threads=4, tokens_per_second=12)
    model.open()
    texts = []
    try:
        for lo, hi in windows:
            texts.append("".join(s.text for s in model.transcribe(clip(wav, lo, hi))))
    finally:
        model.close()
    aligner = CrispAligner(temp_dir=Path.cwd())
    aligner.load()
    results = []
    try:
        for (lo, hi), text in zip(windows, texts):
            units = aligner.align(clip(wav, lo, hi), text)
            group = []
            for i, unit in enumerate(units):
                group.append(unit)
                if (i + 1 == len(units) or units[i + 1].start - unit.end > .55
                        or re.search(r"[。！？?!]", unit.text)):
                    results.append(dict(start=lo + group[0].start, end=min(hi, lo + unit.end),
                                        text="".join(u.text for u in group)))
                    group = []
    finally:
        aligner.unload()
    return results


def main():
    stage, audio, request, output = sys.argv[1:5]
    data = json.loads(Path(request).read_text())
    root = Path(os.environ["SUB_ENSEMBLE_DIR"])
    with wave.open(audio, "rb") as wav:
        if wav.getparams()[:3] != (1, 2, SR):
            raise ValueError("expected mono PCM16 at 16 kHz")
        if stage == "quiet":
            from jp_quiet import run
            result = run(wav, root, data)
        elif stage == "scan":
            result = scan(wav, root)
        elif stage == "W":
            result = review_whisper(wav, data, sys.argv[5])
        elif stage == "Q":
            result = review_qwen(wav, data, root)
        else:
            for src, rows in data.items():
                if src != "D":
                    for row in rows:
                        row.update(key=reading(row["jp"]), src=src)
            if stage == "plan":
                result = review_ranges(data, wav.getnframes() / SR)
            else:
                result = fuse(data, protect=stage == "gap")
    Path(output).write_text(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
