"""Temporal, phonetic voting for Japanese ASR. No model dependencies."""
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache


def midpoint(row):
    return (row["start"] + row["end"]) / 2


def overlap(a, b):
    return min(a["end"], b["end"]) - max(a["start"], b["start"])


@lru_cache(maxsize=8192)
def agrees(a, b):
    """Compare readings. Short replies require an exact match."""
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    if min(len(a), len(b)) >= 5 and (a in b or b in a):
        return max(len(a), len(b)) <= 1.6 * min(len(a), len(b))
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= .78


class Timeline:
    def __init__(self, rows=()):
        self.buckets = defaultdict(list)
        for row in rows:
            self.add(row)

    def add(self, row):
        self.buckets[int(midpoint(row))].append(row)

    def near(self, row):
        t = int(midpoint(row))
        for sec in range(t - 10, t + 11):
            yield from self.buckets.get(sec, ())

    def supporters(self, row):
        for other in self.near(row):
            if abs(midpoint(row) - midpoint(other)) > 2.5 or overlap(row, other) < -.4:
                continue
            if agrees(row["key"], other["key"]):
                yield other


def review_ranges(tracks, duration):
    """Re-decode unresolved gaps and conflicts on the original waveform."""
    full = Timeline(tracks["A"] + tracks["B"] + tracks["C"])
    # A one-second shift can change an entire Whisper transcription. Keep
    # the strongest acoustic anchor fixed instead of stretching nearby windows.
    anchors = []
    for source in ("D", "B", "C"):
        for row in tracks.get(source, []):
            if len(row["key"]) < 3:
                continue
            hits = {r["src"] for r in full.supporters(row)}
            if "A" in hits or {"B", "C"} <= hits:
                continue
            anchors.append((row.get("count", 1), len(row["key"]), round(midpoint(row))))
    centers = set()
    for _, _, t in sorted(anchors, reverse=True):
        if not any(i in centers for i in range(t - 3, t + 4)):
            centers.add(t)
    return [[max(0, t - 9), min(duration, t + 9)] for t in sorted(centers)]


def fuse(tracks, protect=False):
    """Whisper is the fallback. D supplies evidence only, never text or timings."""
    base = tracks["A"]
    timeline = Timeline(row for rows in tracks.values() for row in rows)
    proposals = []
    # A local re-decode is still the same model family as its full pass.
    family = {"W": "A", "Q": "B"}

    def votes(row):
        return {family.get(hit["src"], hit["src"]) for hit in timeline.supporters(row)}

    for source in ("B", "C", "W", "Q"):
        for row in tracks.get(source, []):
            support = votes(row)
            if len(support) < 2:
                continue
            # Prefer two full, timestamped passes over uncertain window anchors.
            score = (len(support), len(support - {"D"}), source == "B", source == "C")
            proposals.append((score, row))
    chosen = Timeline(base)
    removed = set()
    output = list(base)
    for score, row in sorted(proposals, key=lambda x: x[0], reverse=True):
        nearby = [r for r in chosen.near(row) if id(r) not in removed]
        if any(agrees(row["key"], r["key"]) and overlap(row, r) > -.6 for r in nearby):
            continue
        conflicts = [r for r in nearby if overlap(row, r) > .12]
        if conflicts:
            # Never replace several lines with one, or erase a brief original reply.
            if protect or len(conflicts) != 1 or score[1] < 2:
                continue
            old = conflicts[0]
            if old["src"] != "A" or len(old["key"]) <= 3 or len(votes(old)) >= score[0]:
                continue
            if overlap(row, old) < .55 * (old["end"] - old["start"]):
                continue
            removed.add(id(old))
        chosen.add(row)
        output.append(row)
    result = []
    for row in sorted(output, key=lambda r: r["start"]):
        if id(row) in removed:
            continue
        item = {k: row[k] for k in ("start", "end", "jp")}
        if result:
            item["start"] = max(result[-1]["end"], item["start"])
        if item["end"] - item["start"] >= .25:
            result.append(item)
    return result
