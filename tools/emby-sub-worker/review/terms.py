"""Find within-title term conflicts without editing the transcript."""

from collections import defaultdict
from difflib import SequenceMatcher
import re

WORD = re.compile(r"[一-龥々]{2,6}|[ァ-ヶー]{3,12}")


def conflicts(primary, alternates, reading):
    """Tracks are (start_ms, end_ms, jp) arrays. No reference or Chinese input."""
    seen = defaultdict(set)
    timed = defaultdict(list)
    for name, track in [("main", primary), *alternates.items()]:
        for a, b, jp in track:
            for token in WORD.findall(jp):
                if len(reading(token)) >= 3:
                    seen[token].add((name, a))
            if name != "main":
                for sec in range(a // 1000, b // 1000 + 1):
                    timed[sec].append((a, b, jp))
    terms = sorted(seen.items(), key=lambda item: -len(item[0]))
    for a, b, jp in primary:
        u = reading(jp)
        if not u:
            continue
        nearby = {
            s
            for sec in range(a // 1000, b // 1000 + 1)
            for c, d, s in timed[sec]
            if min(b, d) - max(a, c) >= min(300, 0.5 * (b - a))
        }
        found = set()
        existing = {reading(w) for w in WORD.findall(jp)}
        for text in sorted(nearby):
            kana = " ".join(reading(w) for w in re.findall(r"[ぁ-んァ-ヶー]+", text))
            for term, occurrences in terms:
                if term in jp:
                    continue
                v = reading(term)
                if any(v in prior for prior in found):
                    continue
                if re.fullmatch(r"(.{1,6})\1+", v) or re.fullmatch(r"(.+)\1+", term):
                    continue
                if re.fullmatch(r"[ァ-ヶー]+", term) and v in u:
                    continue
                if v in jp or v in existing:
                    continue
                if term not in text:
                    # Don't treat syllables inside an unrelated word as a term.
                    if len(v) < 4 or not (
                        v in kana
                        or u == v
                        or (reading(text).startswith(v) and len(occurrences) >= 2)
                    ):
                        continue
                evidence = [t for _, t in occurrences if t < a - 4000 or t > b + 4000]
                if not evidence:
                    continue
                # Avoid suggesting adjacent lines from long, merged windows.
                if len(v) > len(u) + 1:
                    continue
                score = max(
                    SequenceMatcher(None, v, u[k : k + n], autojunk=False).ratio()
                    for n in (len(v) - 1, len(v), len(v) + 1)
                    for k in range(max(1, len(u) - n + 1))
                )
                if score >= 0.72 and (len(v) > 3 or score == 1):
                    found.add(v)
                    yield (
                        a,
                        b,
                        jp,
                        term,
                        text,
                        min(evidence, key=lambda t: (abs(t - a), t)),
                        round(score, 3),
                    )
