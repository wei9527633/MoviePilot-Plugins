"""Blank-only Japanese speech recovery. Worker input/output uses seconds.
Internally observations use [start_ms, end_ms, Japanese, reading, family, window_ms].
Each pass runs in the isolated ASR interpreter, never in the HTTP server.
"""

import json
import re
import statistics as st
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy.signal as sig

from ensemble_runner import reading


def cues(segments):
    return [
        (
            round(r["start"] * 1000),
            round(r["end"] * 1000),
            r.get("jp") or r.get("text", ""),
        )
        for r in segments
    ]


def openings(base, duration, minimum=500):
    result = []
    last = 0
    for a, b, _ in sorted(base):
        if a - last >= minimum:
            result.append((last, a))
        last = max(last, b)
    if duration - last >= minimum:
        result.append((last, duration))
    return result


def overlap(x, y):
    return min(x[1], y[1]) - max(x[0], y[0])


def center(x):
    return (x[0] + x[1]) / 2


@lru_cache(32768)
def key(t):
    return reading(t).replace("ー", "")


@lru_cache(100000)
def sim(a, b):
    if not a or not b:
        return 0
    if a == b:
        return 1
    if min(len(a), len(b)) < 3:
        return 0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def clean(t):
    return re.sub(
        r"[^一-龥あ-んァ-ヴー々？！、。]", "", unicodedata.normalize("NFKC", t)
    )


def norm(t):
    k = key(clean(t)).replace("っっ", "っ")
    return re.sub(r"^([あえおぁぇぉん])\1+", "", k)


def eligible(k):
    if not 2 <= len(k) <= 32:
        return False
    if k in ["いや", "いい", "ねえ", "はい", "うん", "いいえ", "えっ", "ううん"]:
        return True
    return not re.fullmatch(
        "[ふへほあぃいうえおぁぇぉぅはっんゃや]+", k
    ) and not re.search("ごしちょう|ちゃんねる|おんがく|(.{2,})\\1{3,}", k)


def family(t):
    if len(t) < 3:
        return "short"
    if t in (
        "ちょっと",
        "せんせい",
        "ごめん",
        "なるほど",
        "わかった",
        "わかる",
        "やめて",
        "だめだ",
        "ちがう",
        "すごい",
        "ほんと",
        "まって",
        "そうそう",
        "そうだね",
        "どうした",
        "どうして",
        "おねがい",
        "いいよ",
        "だいじょうぶ",
        "やだよ",
    ):
        return "short"
    return "long" if len(t) >= 4 else "short"


def rows(r, m):
    lo, _txt, units, _ev = r
    if not units:
        return
    # Correct the spurious t=0 of isolated RNN-T initial tokens using following token.
    units = [(a, c.replace("▁", "")) for a, c in units if clean(c)]
    if (
        m == "R"
        and len(units) > 1
        and units[0][0] - lo <= 100
        and units[1][0] - lo > 580
    ):
        units[0] = (
            max(lo, units[1][0] - min(520, 115 * max(1, len(key(units[0][1]))))),
            units[0][1],
        )
    parts = []
    for i, (a, c) in enumerate(units):
        parts.append((a, c))
        if (
            i + 1 < len(units)
            and units[i + 1][0] - a < 690
            and c not in "、。？！"
            and a - parts[0][0] < 3800
        ):
            continue
        b = parts[0][0]
        t = clean("".join(c for _, c in parts)).strip("。！？、")
        k = norm(t)
        parts = []
        if not eligible(k):
            continue
        if a - b > max(1100, len(k) * 315):
            continue
        if m == "R" and a == lo and len(k) < 4:
            continue
        # acoustic landmarks in ms
        yield [b, a + min(480, max(160, len(key(c)) * 105)), t, k, m, lo]


def same(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) <= 3:
        return False
    neg = r"ない|なくて|ません"
    if bool(re.search(neg, a)) != bool(re.search(neg, b)):
        return False
    return sim(a, b) >= 0.74


def bysec(data):
    idx = defaultdict(list)
    for x in data:
        z = int(center(x) // 1000)
        for i in (z - 1, z, z + 1):
            idx[i].append(x)
    return idx


def near(x, y):
    return (
        abs(center(x) - center(y)) < min(830, 310 + len(x[3]) * 74)
        and overlap(x, y) > -240
    )


def noisy(k):
    return k in ["うん", "いい", "ねえ", "はい", "えっ", "ううん", "いや"]


def compress(x):
    # 40 ms RMS, 160 ms gain smoothing. Never more than 12 dB boost.
    power = sig.fftconvolve(x * x, np.ones(640, dtype="f") / 640, mode="same")
    gain = np.clip((0.052 / np.sqrt(np.maximum(power, 1e-7))) ** 0.68, 0.38, 4)
    g = sig.fftconvolve(
        np.pad(gain, (1280, 1280), mode="edge"),
        np.ones(2561, dtype="f") / 2561,
        mode="valid",
    )
    return np.tanh(x * g).astype("f")


def eq(x):
    f, _, z = sig.stft(x, 16000, nperseg=512, noverlap=384)
    g = np.interp(
        f, [0, 80, 220, 600, 1800, 3800, 6800, 8000], [-8, -5, -1, 0, 3, 3, 0, -2]
    )
    y = sig.istft(z * 10 ** (g[:, None] / 20), 16000, nperseg=512, noverlap=384)[1]
    return np.clip(y[: len(x)], -1, 1).astype("f")


def mild(x):
    _f, _, z = sig.stft(x, 16000, nperseg=512, noverlap=384)
    p = np.abs(z) ** 2
    floor = np.quantile(p, 0.25, axis=1)[:, None]
    g = np.sqrt(np.maximum(0.25, 1 - 1.3 * floor / (p + 1e-11)))
    y = sig.istft(z * g, 16000, nperseg=512, noverlap=384)[1]
    return np.clip(y[: len(x)], -1, 1).astype("f")


def recognizers(root):
    import sherpa_onnx as so

    folder = root / "sense"
    root = root / "rz"
    r = so.OfflineRecognizer.from_transducer(
        encoder=str(root / "encoder-epoch-99-avg-1.int8.onnx"),
        decoder=str(root / "decoder-epoch-99-avg-1.onnx"),
        joiner=str(root / "joiner-epoch-99-avg-1.int8.onnx"),
        tokens=str(root / "tokens.txt"),
        num_threads=3,
        decoding_method="modified_beam_search",
    )
    return r, so.OfflineRecognizer.from_sense_voice(
        model=str(folder / "model.int8.onnx"),
        tokens=str(folder / "tokens.txt"),
        num_threads=3,
        language="ja",
        use_itn=True,
    )


def decode(model, lo, x):
    st = model.create_stream()
    st.accept_waveform(16000, np.pad(x, (0, 6400)))
    model.decode_stream(st)
    r = st.result
    return [
        lo,
        r.text,
        [
            (lo + round(t * 1000), c)
            for t, c in zip(r.timestamps, r.tokens)
            if t * 16000 < len(x)
        ],
        r.event,
    ]


def window_batches(folder, stage, positions, decode_batch, size=64):
    """Reuse complete groups within a single audio fingerprint. Do not save PCM."""
    if folder:
        folder.mkdir(exist_ok=True, parents=True)
    for offset in range(0, len(positions), size):
        starts = positions[offset : offset + size]
        path = folder / f"{stage}-{offset}.json" if folder else None
        rows = None
        if path and path.is_file():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if (
                    isinstance(saved, dict)
                    and saved.get("starts") == starts
                    and isinstance(saved.get("rows"), list)
                ):
                    rows = saved["rows"]
            except (ValueError, OSError):
                pass
        if rows is None:
            rows = list(decode_batch(starts))
            if path:
                temp = path.with_suffix(".tmp")
                temp.write_text(
                    json.dumps({"starts": starts, "rows": rows}, ensure_ascii=False),
                    encoding="utf-8",
                )
                temp.replace(path)
        yield from rows


class Recovery:
    def __init__(self, base, duration):
        self.ja = base
        self.free = openings(base, duration)
        self.starts = [l for l, h in self.free]
        self.duration = duration

    def which(self, t):
        i = bisect_right(self.starts, t) - 1
        return i if i >= 0 and t < self.free[i][1] else -1

    def inrange(self, x):
        i = self.which(center(x))
        return i >= 0 and overlap(x, self.free[i]) > 0.54 * (x[1] - x[0])

    def signals(self, scan, voice, hints):
        def valid(data, m):
            return [x for rec in data for x in rows(rec, m) if self.inrange(x)]

        extra = []
        for m, track in hints.items():
            for i, (a, b, t) in enumerate(cues(track)):
                t = clean(t).strip("。？！、")
                k = norm(t)
                x = [a, b, t, k, m, -1 - i]
                if (
                    eligible(k)
                    and 120 <= b - a <= max(1500, len(k) * 420)
                    and (track[i].get("avg_prob") or 1) > 0.39
                    and self.inrange(x)
                ):
                    extra.append(x)
        return valid(scan, "R"), valid(voice, "S"), extra

    def plan(self, signals, get):
        rr, ss, h = signals
        # Localise short utterances, preserving one trigger per vicinity.
        bins = bysec(rr + ss + h)
        tiny = {}
        hard = {}
        for x in ss + rr + h:
            a, b, _txt, k, m, _ = x
            at = int(center(x))
            pp = [y for y in bins[at // 1000] if near(x, y) and same(x[3], y[3])]
            support = len({y[4] for y in pp})
            hits = len({y[5] for y in pp if y[4] == "R"})
            if family(k) == "short" and (m != "R" or hits >= 2 or not noisy(k)):
                tiny[at] = (support, hits, len(k))
            if support >= 2:
                continue
            if noisy(k) or len(k) < 3:
                continue
            lev = float(np.sqrt(np.mean(get(a - 120, b + 120) ** 2)))
            if lev > 0.065:
                continue
            hard[at] = (int(m == "S" or hits >= 2), min(10, len(k)), -lev)

        def spaced(pos, dist):
            keep = []
            for t in sorted(pos, key=pos.get, reverse=True):
                if all(abs(t - c) > dist for c in keep):
                    keep.append(t)
            return sorted(keep)

        tiny = spaced(tiny, 1750)
        hard = spaced(hard, 3200)
        # Include low-energy regions with no usable proposal, independently of reference times.
        blank = []
        for l, r in self.free:
            if r - l < 10500:
                continue
            for p in range(l + 4200, r - 1900, 15500):
                if any(abs(c - p) < 3800 for c in hard):
                    continue
                sample = get(p - 2200, p + 2200)
                lev = np.sqrt(np.mean(sample**2))
                if 0.001 < lev < 0.026:
                    blank.append(p)

        return tiny, sorted(set(hard + blank))

    def paired(self, pairs):
        rr, ss = [], []
        for sv, rz in pairs:
            if "Speech" in sv[3]:
                ss.extend(x for x in rows(sv, "S") if self.inrange(x))
            rr.extend(x for x in rows(rz, "R") if self.inrange(x))
        return rr + ss

    def rank(self, rows0, chosen, stage, additional=None, shorts=False):
        # Same model at different offsets = one family. Only aligned whole-clause pairs.
        idx = bysec(rows0)
        possible = []
        for x in rows0 if additional is None else additional:
            a, b, txt, k, m, _lo = x
            if not self.inrange(x) or m not in ("R", "S"):
                continue
            small = family(k) == "short"
            if small and not shorts:
                continue
            if stage == "D" and not small:
                continue
            if len(k) <= 1:
                continue
            g = self.which(center(x))
            left, right = self.free[g]
            group = [
                y
                for y in idx[int(center(x) // 1000)]
                if self.which(center(y)) == g and near(x, y) and same(k, y[3])
            ]
            fam = {y[4] for y in group}
            if len(fam) < 2 or not fam.intersection("RS"):
                continue
            if stage == "C" and "R" not in fam:
                continue
            count = len({y[5] for y in group if y[4] == "R"})
            exact = {y[4] for y in group if k == y[3]}
            if small and len(exact) < 2:
                continue
            if small and ("S" not in fam and count < 2):
                continue
            if noisy(k) and (
                len(exact) < 3
                and (
                    count < 3
                    or "S" not in fam
                    or min(abs(center(x) - left), abs(right - center(x))) > 2400
                )
            ):
                continue
            if not small and count < 2 and len(fam) < 3 and "S" not in fam:
                continue
            if len(k) > 5 and b - a < len(k) * 41:
                continue
            if (
                k
                in (
                    "ありがとうございます",
                    "ごしちょうありがとうございました",
                    "おやすみなさい",
                    "おつかれさまでした",
                    "ありがとうございました",
                )
                and len(fam) < 3
            ):
                continue
            # Keep word-level observations separate from subtitle display padding.
            timed = [y for y in group if y[4] in ("S", "R") and y[5] >= 0] or group
            st0 = int(st.median(y[0] for y in timed))
            en0 = int(st.median(y[1] for y in timed))
            if en0 <= st0 or en0 - st0 > max(1500, len(k) * 360):
                continue
            if center((st0, en0)) < left or center((st0, en0)) >= right:
                continue
            # reject text already in the immediately preceding or following line
            if any(
                (
                    min(abs(s - en0), abs(e - st0)) < 1500
                    and (
                        k == norm(t)
                        or (len(k) >= 3 and (k in norm(t) or sim(k, norm(t)) > 0.8))
                    )
                )
                for s, e, t in self.ja
            ):
                continue
            start = max(left, st0 - 120)
            end = min(
                right, max(start + 900, en0 + 235, start + min(4000, 150 * len(k)))
            )
            if end - start < max(550, len(k) * 65):
                continue
            if any(
                overlap((start, end), z[:2]) > 0
                or overlap((start, end), z[:2]) > -1500
                and same(z[3], k)
                for z in chosen
            ):
                continue
            score = (len(fam), len(exact), min(count, 4), m == "S", len(k))
            possible.append(
                (
                    score,
                    [start, end, txt, k, stage, "".join(sorted(fam)), count, st0, en0],
                )
            )
        for score, row in sorted(possible, key=lambda p: p[0], reverse=True):
            if any(
                overlap(row, z) > 0 or (overlap(row, z) > -1500 and same(z[3], row[3]))
                for z in chosen
            ):
                continue
            chosen.append(row)
        chosen.sort()

    def choose(self, signals, windows):
        rr, ss, h = signals
        base = rr + ss + h
        chosen = []
        self.rank(base, chosen, "C")
        base += self.paired(windows["tiny"])
        self.rank(base, chosen, "D", shorts=True)
        # Each enhancement is evaluated against D alone. Variants cannot vote for each other.
        merged = chosen.copy()
        for stage in ("plain", "comp", "eq", "mild"):
            extra = self.paired(windows[stage])
            branch = chosen.copy()
            self.rank(base + extra, branch, stage, extra, True)
            for x in branch:
                if x[4] != stage:
                    continue
                if not any(
                    overlap(x, z) > 0 or (overlap(x, z) > -1500 and same(z[3], x[3]))
                    for z in merged
                ):
                    merged.append(x)
        return sorted(merged)

    def grid(self):
        rz, sv = set(), set()
        for a, b in self.free:
            rz.update(
                t * 1000
                for t in range(
                    max(0, a // 1000 - 3),
                    min(max(1, (self.duration - 4000) // 1000 + 1), b // 1000),
                )
            )
            sv.update(
                max(0, min(self.duration - 7000, t * 5000 - 1000))
                for t in range(a // 5000, (b - 1) // 5000 + 1)
            )
        return sorted(rz), sorted(sv)

    def scan(self, wav, root, hints, checkpoint=None):
        if not self.free:
            return []

        def get(a, b):
            wav.setpos(min(wav.getnframes(), max(a, 0) * 16))
            return (
                np.frombuffer(
                    wav.readframes(16 * max(0, b - max(a, 0))), dtype="<i2"
                ).astype("f")
                / 32768
            )

        r, s = recognizers(root)
        raw, voice = self.grid()

        def observe(model, starts, width):
            for lo in starts:
                rec = decode(model, lo, get(lo, lo + width))
                if rec[1] and (model is r or "Speech" in rec[3]):
                    yield rec

        signals = self.signals(
            window_batches(
                checkpoint, "rz", raw, lambda starts: observe(r, starts, 5000)
            ),
            window_batches(
                checkpoint, "sense", voice, lambda starts: observe(s, starts, 7000)
            ),
            hints,
        )
        tiny, hard = self.plan(signals, get)

        def pairs(pos, width, transform):
            for c in pos:
                lo = (
                    max(0, c - 1580)
                    if width == 3200
                    else max(0, min(self.duration - width, c - 2500))
                )
                sample = transform(get(lo, lo + width))
                yield [decode(m, lo, sample) for m in (s, r)]

        windows = {
            "tiny": window_batches(
                checkpoint,
                "tiny",
                tiny,
                lambda starts: pairs(starts, 3200, lambda x: x),
            )
        }
        for name, fn in [
            ("plain", lambda x: x),
            ("comp", compress),
            ("eq", eq),
            ("mild", mild),
        ]:
            windows[name] = window_batches(
                checkpoint,
                name,
                hard,
                lambda starts, transform=fn: pairs(starts, 5000, transform),
            )
        return self.choose(signals, windows)


def ballot(base, duration, donors, evidence):
    """B2. Accept multiple archived tracks or freshly fused Japanese rows."""
    gaps = openings(base, duration, 1500)
    candidate = []
    for label, ja, subtitles in donors:
        for a, b, c in subtitles:
            loc = next(((l, h) for l, h in gaps if l <= (a + b) / 2 < h), None)
            if not loc:
                continue
            l, h = loc
            lo = max(l, a)
            hi = min(b, h)
            if hi - lo < max(500, 0.7 * (b - a)):
                continue
            linked = [
                j
                for j in ja
                if overlap((a, b), j) > 0.4 * (j[1] - j[0])
                or (abs(a - j[0]) < 180 and overlap((a, b), j) > 0)
            ]
            if not linked:
                continue
            text = "".join(z[2] for z in linked)
            k = key(text)
            if not k or any(
                sim(k, key(z)) >= 0.82
                for x, y, z in base
                if min(abs(y - lo), abs(x - hi)) < 700
            ):
                continue
            support = set()
            for x, y, u, m in evidence:
                if overlap((x, y), (lo, hi)) <= 0 or abs((x + y - lo - hi) / 2) > max(
                    1300, (hi - lo) * 0.48
                ):
                    continue
                if sim(k, u) >= 0.75 or (
                    len(k) >= 5 and k in u and len(u) <= 1.5 * len(k)
                ):
                    support.add(m)
            candidate.append([lo, hi, c, text, label, "".join(sorted(support)), k])
    consensus = []
    for x in sorted(candidate, key=lambda x: (-len(x[5]), -len(x[6]), x[0])):
        if any(
            overlap(x, y) > 0 or (overlap(x, y) > -700 and sim(x[6], y[6]) >= 0.82)
            for y in consensus
        ):
            continue
        consensus.append(x)
    consensus.sort()
    return consensus


def combine(dense, ballots):
    # Prefer timestamped, token-aligned observations over padded recognizer cues.
    picked = [row[:5] for row in dense]
    for a, b, _, text, _, support, k in ballots:
        if len(support) < 2 or b - a > max(1800, len(k) * 460):
            continue
        if any(
            overlap((a, b), z) > 0 or (overlap((a, b), z) > -1500 and same(k, z[3]))
            for z in picked
        ):
            continue
        picked.append([a, b, text, k, "B"])
    return [
        {"start": a / 1000, "end": b / 1000, "jp": t, "fill": stage}
        for a, b, t, _, stage in sorted(picked)
    ]


def run(wav, root, data):
    duration = round(wav.getnframes() / 16)
    base = cues(data["main"])
    tracks = data["tracks"]
    job = Recovery(base, duration)
    cache = Path(data["checkpoint"]) / "quiet-v1" if data.get("checkpoint") else None
    dense = job.scan(
        wav, root, {"W": tracks.get("W", []), "Q": tracks.get("Q", [])}, cache
    )
    evidence = []
    for source, group in [("A", "W"), ("B", "Q"), ("C", "C"), ("W", "W"), ("Q", "Q")]:
        evidence.extend(
            (a, b, key(t), group) for a, b, t in cues(tracks.get(source, []))
        )
    for row in tracks.get("D", []):
        evidence.append(
            (
                round(row["start"] * 1000),
                round(row["end"] * 1000),
                row["key"].replace("ー", ""),
                "R",
            )
        )
    donor = cues(data["quad"])
    votes = ballot(base, duration, [("quad", donor, donor)], evidence)
    return combine(dense, votes)
