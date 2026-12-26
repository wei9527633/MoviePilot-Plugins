"""Recover an isolated truncated cue, a split question, or a predicate with disputed subject."""

import itertools
import re
from collections import Counter
from difflib import SequenceMatcher

from decide import norm
from scene_audio import japanese_windows
from textbase import kana


def scan(j, idx):
    for i, (l, r) in enumerate(itertools.pairwise(j)):
        if r.a - l.b > 750 or not 2 <= len(r.sound) <= 7 or len(l.sound) < 5:
            continue
        others = [
            (n, x)
            for n, x in idx.near(l)
            if x.b >= r.a + 300
            and abs(x.a - l.a) < 1200
            and len(x.sound) > len(l.sound) + 1
            and SequenceMatcher(None, x.sound[: len(l.sound)], l.sound).ratio() >= 0.73
            and r.sound not in x.sound
        ]
        if others:
            yield i, l, r, others


def cases(j, idx, jp):
    for i, x in enumerate(j):
        t = [
            (n, y)
            for n, y in idx.near(x)
            if n.startswith("Qwen")
            and len(y.sound) >= 4
            and min(x.b, y.b) - max(x.a, y.a) > 0.6 * (x.b - x.a)
        ]
        if len(t) != 2 or len({n for n, y in t}) != 2:
            continue
        u = t[0][1].sound
        if (
            u != t[1][1].sound
            or SequenceMatcher(None, u, x.sound).ratio() >= 0.6
            or x.sound in u
        ):
            continue
        if any(
            u in v.sound or v.sound in u and len(v.sound) >= 4
            for v in j[max(i - 1, 0) : i] + j[i + 1 : i + 2]
            if abs(x.a - v.a) < 5500
        ):
            continue
        a = max(y.a for n, y in t)
        b = min(y.b for n, y in t)
        if abs(a - x.a) > 1200 or b - x.a > 4100 or x.b - x.a > 1600:
            continue
        if any(x.b < z.a < b for z in jp):
            continue
        yield (
            "single",
            i,
            i,
            max(x.a - 700, a, j[i - 1].b if i else 0),
            max(b, x.b),
            t[0][1].text,
        )
    for i, x, y, opts in scan(j, idx):
        if {"QwenJP", "Qwen"} <= {n for n, v in opts} and all(
            v.sound.startswith(x.sound) for _, v in opts
        ):
            yield "join", i, i + 1, x.a, min(v.b for _, v in opts), x.text


def join(idx, x, y, c):
    # Use the stable end of the question to align variant openings.
    head = norm(x.text)
    if not re.search("なぜ|どうして|なんで|何で", head):
        return
    anchor = head[-4:]

    def tail(t):
        t = norm(t)
        return t.split(anchor, 1)[1] if t.count(anchor) == 1 else ""

    opts = Counter(tail(t) for t in c["JP"] if len(tail(t)) >= 5)
    matches = [
        s
        for s, count in opts.items()
        if count >= 2
        and any(tail(t) == s for t in c["R"] + c["S"])
        and any(
            tail(v.text).startswith(s[0])
            for n, v in idx.near(y)
            if n.startswith("Qwen")
        )
    ]
    if len(matches) != 1:
        return
    s = matches[0]
    if not s.endswith(("の", "か", "んだ", "んだよ")):
        return
    return head + s + "？"


def topic(c, prior):
    # Keep only the corroborated predicate when the topic is unclear.
    old, alt = c["opts"][:2]
    if alt.count("って") != 1 or old.count("って") != 1:
        return
    pred = alt.split("って")[1]
    if len(pred) < 7 or not pred.endswith(("ね", "よ")):
        return
    if any(d.get(alt, -100) < d.get(old, 0) + 0.03 for d in c["ph"]):
        return
    words = re.findall("[一-龥]{2,}", pred)
    if not words or not all(
        any(w in t for k, t in prior.items() if k.startswith(("长窗", "定位")))
        for w in words
    ):
        return
    if not kana(old).endswith(kana(pred)[-4:]):
        return
    return pred + "。"


def boundaries(j, idx, jp, prior, names, ev, checked):
    questions = {}
    joins = {}
    duration = ev.wav.getnframes() // 16
    for kind, i, k, a, b, h in cases(j, idx, jp):
        if (
            b > duration
            or b < j[k].b
            or b - a > 7500
            or any(t.a < b and a < t.b and t not in j[i : k + 1] for t in jp)
        ):
            continue
        if kind == "single":
            a = min(a, j[i].a)
            old = j[i].text
            ph = ev.scores(a, b, [old, h], [(160, 200), (650, 650), (0, 0)])
            checked.add(i)
            if all(h in d and old in d and d[h] > d[old] + 0.055 for d in ph):
                yield dict(
                    i=i + 1, k=k + 1, a=a, b=b, new=norm(h) + "。", action="短句扩窗"
                )
        elif re.search("なぜ|どうして|なんで|何で", h) and len(questions) < 20:
            questions[i] = [
                (
                    max(0, a // 1000 * 1000 - n),
                    min(duration, ((b + 999) // 1000 + 1) * 1000),
                )
                for n in (1000, 3000, 5000)
            ]
            joins[i] = (a, b)
    for i, x in enumerate(j):
        if (
            x.a not in prior
            or "って" not in x.text
            or x.b - x.a > 15000
            or not 3 <= len(kana(x.text.split("って")[0])) <= 9
        ):
            continue
        if any(w in x.text for w in names):
            continue
        for n, y in idx.near(x):
            if (
                n != "Qwen"
                or "って" not in y.text
                or y.sound.split("って")[0] == x.sound.split("って")[0]
                or len(y.sound.split("って")[-1]) < 5
            ):
                continue
            opts = [norm(t.text) for t in (x, y)]
            ph = ev.scores(x.a, x.b, opts, [(150, 150), (700, 700), (1450, 1450)])
            checked.add(i)
            new = topic(dict(opts=opts, ph=ph), prior[x.a])
            if new:
                yield dict(i=i + 1, k=i + 1, new=new, action="话题存疑")
                break
    if questions:
        replies = ev.listen(questions)
        readings = japanese_windows(ev.wav, questions)
        for i, (a, b) in joins.items():
            checked.update([i, i + 1])
            new = join(idx, j[i], j[i + 1], dict(replies[i], JP=readings[i]))
            if new:
                yield dict(i=i + 1, k=i + 2, a=a, b=b, new=new, action="问句合并")
