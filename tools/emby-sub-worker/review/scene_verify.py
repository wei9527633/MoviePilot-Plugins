"""Review competing readings, keeping recognizer families and acoustic models separate."""

import re
from collections import defaultdict
from itertools import pairwise

from decide import norm
from scene_decide import protected, sim
from scene_rank import content, family, near
from textbase import kana


def collect(x, idx, local):
    # Include long ASR rows whose trailing silence hid a lexical disagreement.
    voices = defaultdict(set)
    for n, y in idx.near(x):
        overlap = min(x.b, y.b) - max(x.a, y.a)
        if overlap < 0.45 * (x.b - x.a):
            continue
        if overlap < 0.36 * (y.b - y.a) and (
            abs(x.a - y.a) > 500 or sim(x.sound, y.sound) < 0.65
        ):
            continue
        if len(y.text) <= 70 and y.sound:
            voices[norm(y.text)].add(family(n))
    for n, lines in local.items():
        for line in lines:
            if kana(line) and len(line) <= 70:
                voices[norm(line)].add(n)
    return {t: sorted(v) for t, v in voices.items()}


def prior_local(sounds):
    return {
        k[0]: [
            v
            for n, v in sounds.items()
            if n.endswith(k) and n.startswith(("定位", "增益", "短窗"))
        ]
        for k in ("Reazon", "Sense")
    }


def risks(j, zh, i, voices):
    x = j[i]
    z = zh[i].text
    flags = []
    if re.search(
        "どうかな|どう思|どうでしょう|どうですか|どんな|どのくらい", x.text
    ) and not re.search("怎么|如何|什么|哪|怎样|[?？]|多[少久]|吗", z):
        flags.append("问意丢失")
    if re.search("^(她|他(?!们|人))", z) and not re.search(
        "彼|あいつ|あの|あの子|その子|この子|あの人|さん|ちゃん|先生", x.text
    ):
        flags.append("第三人称缺依据")
    if (
        i
        and x.a - j[i - 1].b < 1200
        and re.search("くれた|もらえた|できた", x.text)
        and re.search("[?？]", z)
        and re.search("と思|なら|たら|から|だろ", j[i - 1].text)
    ):
        flags.append("上句推测与后置条件存疑")
    for t in voices:
        s = kana(t)
        if s == x.sound or len(s) < 4:
            continue
        if (
            len(s) == len(x.sound)
            and sum(a != b for a, b in zip(s, x.sound)) == 1
            and content(t) != content(x.text)
        ):
            flags.append("一音之差改变实词")
        if re.search("ないで|やめて|ください|できない|だめ", s) and not re.search(
            "ないで|やめて|ください|できない|だめ", x.sound
        ):
            flags.append("请求或否定冲突")
        if re.search(
            "に(見つか|見られ|聞かれ|気づか|気付か|バレ|ばれ)", t
        ) and re.search("也会被|也被", z):
            flags.append("被动句施受存疑")
    return list(dict.fromkeys(flags))


def contextual(j, zh, i, voices, flags, idx):
    x = j[i]
    t = norm(x.text)
    old = zh[i].text
    agrees = set(voices.get(t, []))
    if {"R", "S"} <= agrees and len(agrees) >= 3:
        if "问意丢失" in flags and re.search("どうかな(って|と)思", t):
            yield {"i": i + 1, "k": i + 1, "new": x.text, "action": "还原间接询问"}
        if (
            "第三人称缺依据" in flags
            and re.fullmatch("どうしたい(の|んだ|んだろう|ですか)?", t)
            and re.fullmatch("[他她]想(干|做)什么[呀啊呢吗？?。]*", old)
        ) and not any(
            re.search(
                "彼|あの人|あいつ|她|(?<!其)他|さん|ちゃん|あの子",
                j[k].text + zh[k].text,
            )
            for k in near(j, i, limit=3, sec=10000)
        ):
            yield {
                "i": i + 1,
                "k": i + 1,
                "new": x.text,
                "action": "省略无依据的第三人称",
            }
    for v, ns in voices.items():
        if not {"R", "S"} <= set(ns) or v == t or protected(t, v) or len(kana(v)) < 5:
            continue
        # A postposition determines who discovers whom. Check the predicate
        # separately in a time-overlapping side track before allowing a change.
        passive = re.search(
            r"(あいつら|彼ら|あの人たち)に((?:見つか|見られ|聞かれ|気づか|気付か|バレ|ばれ).+)$",
            v,
        )
        if (
            passive
            and passive[1] + "も" + passive[2] in t
            and re.search("他[们俩]+也会被|他们也被", old)
        ) and any(
            n in ("Qwen", "QwenJP", "Whisper") and "に" + passive[2] in norm(y.text)
            for n, y in idx.near(x)
        ):
            yield {
                "i": i + 1,
                "k": i + 1,
                "new": v + "。",
                "action": "核对被动句施受",
            }


def repeated_prefix(x, voices):
    for v, ns in voices.items():
        m = re.fullmatch(r"(.{2,5})\1(.{5,})", v)
        if not m or len(ns) < 2 or "S" not in ns:
            continue
        single = m[1] + m[2]
        if not {"Whisper", "R"} <= set(voices.get(single, [])) or not norm(
            x.text
        ).endswith(single):
            continue
        if not norm(x.text).startswith(m[1][:-1]):
            continue
        if not m[1].endswith("の") or not 1 <= len(norm(x.text)) - len(single) <= 5:
            continue
        yield v, single


def cross_questions(j, idx, jp, ev, checked):
    pairs = {}
    windows = {}
    duration = ev.wav.getnframes() // 16
    for i, (x, y) in enumerate(pairwise(j)):
        if (
            y.a - x.b > 750
            or y.b - x.a > 7500
            or y.b > duration
            or not re.search("ですと$|って$|なら$|では$", norm(x.text))
        ):
            continue
        if not re.search("どう|どの|何|いくら|いつ|どれ", y.text) or not re.search(
            "ですか$|ますか$|かな$", norm(y.text)
        ):
            continue
        if any(x.b <= u.a < y.a for u in jp):
            continue
        opts = defaultdict(set)
        for n, z in idx.near(x):
            t = norm(z.text)
            if (
                z.b >= y.a + 300
                and abs(z.a - x.a) < 1100
                and t.endswith(norm(y.text))
                and t.startswith(norm(x.text)[:2])
                and len(kana(t)) >= len(y.sound) + 2
            ):
                opts[t].add(family(n))
        options = [v for v, names in opts.items() if len(names) >= 2 and "って" in v]
        if len(options) == 1:
            pairs[i] = options[0]
            windows[i] = [
                (max(x.a - l, 0), min(y.b + r, duration))
                for l, r in ((180, 260), (550, 630), (1600, 1350))
            ]
        if len(pairs) >= 20:
            break
    for i, rec in ev.listen(windows).items():
        checked.update((i, i + 1))
        t = pairs[i]
        if all(any(norm(s).startswith(t) for s in rec[f]) for f in ("R", "S")):
            yield {"i": i + 1, "k": i + 2, "new": t + "？", "action": "话题与问句重断"}


def stable_options(x, voices):
    for v, ns in voices.items():
        if (
            not {"R", "S"} <= set(ns)
            or len(ns) < 3
            or kana(v) == x.sound
            or len(kana(v)) < 5
            or protected(x.text, v)
        ):
            continue
        if not set(ns).intersection(("Qwen", "Whisper")):
            continue
        if (
            kana(v) in x.sound
            or x.sound in kana(v)
            or not 0.6 <= len(kana(v)) / max(1, len(x.sound)) <= 1.6
        ):
            continue
        if content(v) == content(x.text):
            continue
        yield v, ns


def review_more(j, zh, idx, prior, readings, ev, checked):
    review = []
    todo = []
    for i, x in enumerate(j):
        local = prior_local(prior[x.a]) if x.a in prior else readings.get(i, {})
        voices = collect(x, idx, local)
        flags = risks(j, zh, i, voices)
        review.append({"voices": voices, "flags": flags})
        if (
            flags
            and not local
            and x.b - x.a <= 15000
            and x.a * 16 < ev.wav.getnframes()
        ):
            todo.append(i)
    duration = ev.wav.getnframes() // 16
    req = {
        i: [
            (max(0, j[i].a - l), min(duration, j[i].b + r))
            for l, r in ((180, 260), (550, 630), (1600, 1350))
        ]
        for i in sorted(todo, key=lambda i: -len(review[i]["flags"]))[:60]
    }
    for i, local in ev.listen(req).items():
        checked.add(i)
        voices = collect(j[i], idx, local)
        review[i] = {"voices": voices, "flags": risks(j, zh, i, voices)}
    return review


def extend(j, zh, idx, review):
    for i, (x, r) in enumerate(zip(j, review, strict=True)):
        voices = r["voices"]
        yield from contextual(j, zh, i, voices, r["flags"], idx)
        for v, short in repeated_prefix(x, voices):
            if not protected(x.text, short):
                yield {
                    "i": i + 1,
                    "k": i + 1,
                    "new": short + "。",
                    "align": v,
                    "action": "口吃重复与异词",
                }
        opts = list(stable_options(x, voices))
        if len(opts) == 1:
            v, ns = opts[0]
            if not any(kana(v) in j[k].sound for k in near(j, i, limit=1, sec=5500)):
                yield {
                    "i": i + 1,
                    "k": i + 1,
                    "new": v + ("？" if re.search("[?？]", x.text) else "。"),
                    "sources": ns,
                    "action": "多路复听复核",
                }


def guard_conflicts(plans):
    """Hold conflicting readings even if one candidate arrived first."""
    by_cue = defaultdict(list)
    for plan in plans:
        if not plan["hold"]:
            for n in range(plan["i"], plan["k"] + 1):
                by_cue[n].append(plan)
    for group in by_cue.values():
        if len(group) > 1:
            for p in group:
                p["hold"] = "同一时段候选冲突"


def acoustic_guard(p, j, align):
    i, k = p["i"] - 1, p["k"] - 1
    old = norm("".join(x.text for x in j[i : k + 1]))
    new = norm(p.get("align", p["new"]))
    action = p["action"]
    if old == new:
        return ""
    if not old or not new:
        return "缺少可对齐读音"
    a, b = p.get("a", j[i].a), p.get("b", j[k].b)
    delta = align.compare(a, b, old, new)
    p["delta"] = delta
    if not delta:
        return "无法完整对齐"
    ka, left, right = delta
    # A complete longer question can score slightly below the clipped text.
    # It already requires the same question ending across ASR families.
    if action == "问句合并" and b > j[k].b and len(kana(new)) > len(kana(old)):
        return "" if min(delta) > -0.06 else "跨行补全与原声音素冲突"
    if action == "片内用词与扩窗复听":
        return "" if ka > 0.15 and min(left, right) > -0.05 else "片内词声学证据不足"
    if (ka < -0.08 and min(left, right) < 0.02) or max(delta) < -0.01:
        return "独立声学证据反对"
    if action in ("话题与问句重断", "口吃重复与异词", "核对被动句施受") and (
        ka < -0.04 or min(left, right) < 0.03
    ):
        return "跨句或语义证据不足"
    if action == "多路复听复核" and min(delta) < 0.01:
        return "声学分歧"
    return ""


def language_guard(p, old, text):
    if not text:
        return "空译文"
    if p["action"] in (
        "多路复听复核",
        "话题与问句重断",
        "片内用词与扩窗复听",
        "口吃重复与异词",
    ) and any(t in text and t not in old for t in ("我", "你", "老师", "先生", "医生")):
        return "新增人物或称呼"
    if re.search("(?<!特)别|住手|不要|不准|不行|不许|禁止|停下|不可以", old):
        return "拒绝或制止保持原文"
    if (
        re.search("我.+你", old)
        and re.search("你.+我", text)
        or re.search("你.+我", old)
        and re.search("我.+你", text)
    ):
        return "动作方向变化"
    if re.search("他们|她们|你们|我们|咱们|(?<!其)他|她", text) and not re.search(
        "彼|あいつ|みんな|二人|たち|達|僕ら|俺ら", p["new"]
    ):
        return "译文人物缺少依据"
    if (
        p.get("retried")
        and re.search("(?<!特)别|不要", text)
        and not re.search("ないで|やめ|だめ|ダメ|じっと|静かに", p["new"])
    ):
        return "重试引入否定"
    if re.search("不要|不准|不许|住手|禁止|不可以|必须|绝对不", text) and not re.search(
        "ない|やめ|だめ|ダメ|禁止|ません", p["new"]
    ):
        return "新增拒绝或义务"
    if re.search("不想|不能|没有|不愿|没法|没能|不会|不肯|别再", old) and not re.search(
        "不|没|别|无法", text
    ):
        return "否定方向改变"
    return ""


def contextual_translation(p, old):
    a, b = p["translations"]
    action = p["action"]
    if action == "核对被动句施受":
        if (
            all(
                re.search("被(他们|那些人|那些家伙)", t)
                and not re.search("他们也|他们会|他俩也|她|我们", t)
                for t in (a, b)
            )
            and sim(a, b) >= 0.55
        ):
            return a, action
    elif action == "省略无依据的第三人称":
        if all(
            re.search("想(做|干)什么", t) and not re.search("不想|没想|不要|不愿", t)
            for t in (a, b)
        ):
            return old[1:].rstrip("。") + "？" if not old.endswith(
                ("？", "?")
            ) else old[1:], action
    elif action == "还原间接询问":
        if all(
            re.search("怎么样|好不好|如何|行不行|可以吗|好吗|怎样", t) for t in (a, b)
        ):
            # Avoid adding an implied subject when the short rendition already
            # preserves the demonstrative and the preceding line names the topic.
            if re.match("^(こう|そう|ああ)いうの", p["new"]) and re.match(
                "^(这|那)样", a
            ):
                return a, action
            return b.rstrip("。") + "？" if not b.endswith(("？", "?")) else b, action
    elif action == "话题与问句重断":
        if sim(a, b) >= 0.60 and all(
            re.search("[？?]|吗|呢|如何|怎么样|多[长久少]|什么", t) for t in (a, b)
        ):
            return a, action
    elif (
        action == "口吃重复与异词"
        and sim(a, b) >= 0.65
        and "被" in old
        and all("被" in t for t in (a, b))
    ):
        return a, action
    return "", "上下文和独立译文未能相互印证"


def repeated_term(j, idx, review):
    """Recheck a disputed loanword against independent, distant uses in this film."""
    for i, x in enumerate(j):
        token = re.search("[ァ-ヶー]{3,}", x.text)
        if not token or len(x.sound) < 8:
            continue
        # Require the utterance outside the disputed term to be preserved.
        head, tail = x.text[: token.start()], x.text[token.end() :]
        head = norm(head).removesuffix("は")
        tail = norm(tail)
        if len(kana(head)) < 3 or len(kana(tail)) < 3:
            continue
        opts = set()
        for t, ns in review[i]["voices"].items():
            if "Qwen" not in ns or not t.startswith(head) or not t.endswith(tail):
                continue
            word = t[len(head) : -len(tail)].removeprefix("は")
            if not re.fullmatch("[一-龥]{2,4}", word) or protected(x.text, t):
                continue
            if not all(
                any(word in y.text for n, y in idx.near(x) if n == source)
                for source in ("QwenJP", "Qwen")
            ):
                continue
            anchors = [
                u
                for u in j
                if word + tail in norm(u.text)
                and abs(u.a - x.a) > 8000
                and len({family(n) for n, y in idx.near(u) if word in y.text}) >= 2
            ]
            if len(anchors) >= 2 and anchors[-1].a - anchors[0].a >= 8000:
                opts.add(t)
        if len(opts) == 1:
            yield i, opts.pop()


def term_checks(j, idx, review, ev, checked):
    from scene_audio import japanese_windows

    choices = dict(repeated_term(j, idx, review))
    requests = {}
    duration = ev.wav.getnframes() // 16
    for i in list(choices)[:12]:
        x = j[i]
        if x.b <= duration and x.b - x.a <= 7500:
            requests[i] = [
                (max(0, x.a - l), min(duration, x.b + r))
                for l, r in [(240, 320), (1200, 1350), (2900, 3200)]
            ]
    for i, results in japanese_windows(ev.wav, requests).items():
        checked.add(i)
        term = choices[i]
        review[i]["flags"].append("片内反复出现的实词与片假名冲突")
        if sum(norm(t) == term for t in results) >= 2:
            yield {
                "i": i + 1,
                "k": i + 1,
                "new": term + "。",
                "action": "片内用词与扩窗复听",
            }
