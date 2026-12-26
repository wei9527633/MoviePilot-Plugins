"""Suggest edits only from machine tracks and local recognition. No reference input."""

import json, re
from difflib import SequenceMatcher
from decide import norm, voices, families, CACHE, data, kana, lexicon
from prepare import digest
from textbase import REPEAT


def sim(a, b):
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def load():
    manifest = json.loads((CACHE / "输入.json").read_text())
    paths, j, c, tr = data()
    for k, p in paths.items():
        if digest(p) != manifest[k][1]:
            raise ValueError("输入版本不一致 " + k)
    rows = json.loads((CACHE / "复听.json").read_text())
    opinions = {x["i"]: x for x in json.loads((CACHE / "意见.json").read_text())}
    for x in rows:
        o = opinions.get(x["i"])
        if o:
            if any(o[k] != v for k, v in x.items()):
                raise ValueError("复听与审校不匹配")
            x.update(terms=o["terms"], answer=o["answer"])
        if j[x["i"]].text != x["jp"] or not any(
            (z.a, z.b, z.text) == (x["a"], x["b"], x["zh"]) for z in c
        ):
            raise ValueError("时间轴与证据不一致")
    return j, c, tr, rows


def endings(old, s):
    return s.rstrip("。！？?") + re.search(r"[。！？?]*$", old).group()


def pick_name(x, name):
    old = x["jp"]
    v = kana(name)
    if name in old or not families(x, name):
        return
    # Short and timestamp-localised windows establish the span. Long windows
    # are permitted to disambiguate only an already identical reading.
    for _, s in voices(x, True):
        clean = norm(s)
        if name in clean and kana(old).startswith(v):
            start = clean.index(name)
            for end in range(
                start + len(name), min(len(clean), start + len(old) + 3) + 1
            ):
                frag = clean[start:end]
                if kana(frag) == kana(old) and len(old) < 14:
                    if frag == name or len(families(x, name)) >= 2:
                        yield (
                            3 + int(frag in x["sound"]["长窗Reazon"]),
                            endings(old, frag),
                        )
    for k in range(len(old)):
        if k and old[k - 1] not in "、。っとず ":
            continue
        for end in range(k + 1, min(k + len(v) + 2, len(old) + 1)):
            orig = old[k:end]
            if not norm(orig) == orig:
                continue
            score = sim(kana(orig), v)
            suffix = kana(old[end:])[:6]
            if score < 0.7 and len(suffix) < 5:
                continue
            support = {n for n, s in voices(x) if v + suffix in kana(s)}
            if len(suffix) < 4 or not support:
                continue
            if len(support) < 2 and not (
                v + suffix in kana(x["sound"]["短窗Reazon"])
                and len(suffix) >= 6
                and (
                    score >= 0.5
                    or (
                        k == 0
                        and len(v) == 4
                        and len(kana(orig)) >= 3
                        and len(kana(old[end:])) >= 10
                        and kana(old[end:]) == kana(x["sound"]["短窗Reazon"])[len(v) :]
                        and sum(
                            kana(old[end:])[:6] in kana(s)
                            for n, s in voices(x)
                            if n not in {"Sense", "Reazon"}
                        )
                        >= 2
                        and len(kana(orig)) <= len(v) + 1
                    )
                )
            ):
                continue
            yield (score + len(support) / 4, old[:k] + name + old[end:])


def local_terms(x, old, names, memory):
    reasons = []
    for w in names:
        hits = list(pick_name(x, w))
        if hits:
            old = max(hits)[1]
            reasons.append("片内称呼与原声同音或共尾")
    # A loanword may occur only once. Require the same following syllables
    # in a short decode and at least two other independent families.
    singletons = set()
    for engine in ("Reazon", "Sense"):
        raw = norm(x["sound"]["短窗" + engine])
        for m in re.finditer(r"[ァ-ヶー]{5,}(?=[ぁ-ん]{3})", raw):
            w = m[0]
            tail = raw[m.end() : m.end() + 3]
            if w not in old and tail in old and len(families(x, w + tail, True)) >= 3:
                singletons.add(w)
    for w in sorted(
        (set(x["hints"] + x.get("terms", [])) | singletons) - set(names),
        key=lambda t: (-len(t), t),
    ):
        v = kana(w)
        if w in old or len(v) < 4:
            continue
        src = families(x, w, True)
        for a, b, t, tail in memory:
            if (
                0 < x["a"] - t <= 20000
                and b == w
                and a + tail in old
                and families(x, w)
                and len(tail) >= 2
            ):
                old = old.replace(a + tail, b + tail, 1)
                reasons.append("近邻同词组且本句异轨读音支持")
        if w in old:
            continue
        if not src.intersection({"Reazon", "Sense"}) or (
            len(src) < 2 and w not in x.get("answer", "").split("|")[0]
        ):
            continue
        options = []
        for m in re.finditer(r"[ァ-ヶー]{2,}君?|[一-龥々]{2,}", old):
            for k in range(m.start() + 2, m.end() + 1):
                u = old[m.start() : k]
                tail = norm(old[k:])[:3]
                if len(tail) < 2 or kana(u) == v:
                    continue
                score = sim(kana(u), v)
                if (
                    u in w
                    or w in u
                    or score < 0.56
                    or not any(w + tail in norm(s) for n, s in voices(x) if n in src)
                ):
                    continue
                if (
                    score >= 0.7
                    or (len(src) >= 2 or w in x.get("answer", "").split("|")[0])
                    and u[0] >= "ァ"
                    and u[0] <= "ヶ"
                ):
                    options.append((score, k, m.start(), tail))
        if options:
            _, k, l, tail = max(options)
            memory.append((old[l:k], w, x["a"], tail))
            old = old[:l] + w + old[k:]
            reasons.append("片内词与同位置后缀")
    return old, reasons


def suggest(x, names, memory):
    o = x["jp"]
    s = x["sound"]
    a, b = [norm(s["短窗" + k]) for k in ["Reazon", "Sense"]]
    u, v, z = kana(a), kana(b), kana(o)
    n = len(families(x, a))
    alt, reasons = local_terms(x, o, names, memory)
    if reasons:
        return alt, "、".join(reasons)
    if u and v:
        refusal = re.compile("(?:[ぁ-ん一-龥]{1,4}ないで|やめて|止めて)ください")
        for phrase in refusal.findall(a):
            if (
                phrase in b
                and phrase not in o
                and len(families(x, phrase, True)) >= 3
                and len(a) < len(phrase) + 6
            ):
                if a == b:
                    return endings(o, a), "三路一致的停止请求"
                if len(a) <= len(phrase) + 4:
                    return endings(o, a), "停止请求一致但称谓存疑"
        if (
            a in ("やめて", "止めて")
            and a not in o
            and a == norm(s["定位Sense"])
            and n >= 3
            and len(z) <= 6
        ):
            return endings(o, a), "短窗与异路定位均为停止请求"
    if not u or not v or z == u or u in z or (z and z in u) or REPEAT.search(u):
        return
    if (
        "ないでください" in a
        and "ないでください" not in o
        and n >= 2
        and len(families(x, a[: a.index("ください") + 4])) >= 3
        and sim(u, z) > 0.75
    ):
        return endings(o, a), "三路否定请求冲突"
    if (
        u == v
        and n >= 3
        and len(u) >= 3
        and len(u) <= 1.65 * len(z)
        and len(z) <= 1.7 * len(u)
    ):
        return endings(o, a), "两次短窗同音且异轨支持"
    if (
        not re.search("[ぁ-んァ-ヶ]", o)
        and len(u) >= 3
        and (v.startswith(u) or u.startswith(v))
        and n >= 3
    ):
        return endings(o, a), "语言异常且三路支持"
    if (
        len(u) >= 5
        and n >= 3
        and sim(u, v) >= 0.68
        and 0.75 <= len(u) / len(z) <= 1.32
        and sim(u, z) < 0.92
    ):
        return endings(o, a), "三路整句与短窗近音"
    if (
        len(u) >= 6
        and sim(u, v) > 0.86
        and n >= 2
        and (u != v or n >= 3)
        and 0.75 <= len(u) / len(z) <= 1.35
        and sim(u, z) < 0.76
    ):
        prefix = re.match("^(.*?[、。])" + re.escape(a[:2]), o)
        return endings(o, (prefix[1] if prefix else "") + a), "短窗近同文且有异轨"
    if len(o) < 5:
        return
    # Align to punctuation boundaries before replacing a clause. Check consensus
    # for the changed head separately to avoid majority votes from the old tail.
    for start in [m.end() for m in re.finditer("[、。？！]", o)][::-1] + [0]:
        tail = norm(o[start:])
        if len(tail) < 6:
            continue
        for pos in range(
            max(0, len(a) - len(tail) - 4), min(len(a) - 5, len(a) - len(tail) + 4)
        ):
            part = a[pos:]
            if not start and pos:
                continue
            if not (
                re.match(r"[一-龥ァ-ヶ]", part) and re.match(r"[一-龥ァ-ヶ]", tail)
            ):
                continue
            if any(norm(o[:start]).endswith(part[:m]) for m in range(2, len(part) + 1)):
                continue
            if (
                part in tail
                or tail in part
                or kana(part) == kana(tail)
                or (pos and part[:2] in norm(o[:start])[-4:])
            ):
                continue
            if len(part) < 6 or len(part) / len(tail) < 0.78 or part == tail:
                continue
            if (
                len(families(x, part)) >= 3
                and part[-3:] == tail[-3:]
                and sim(kana(part), kana(tail)) >= 0.53
            ):
                return endings(o, o[:start] + part), "三路共尾分句"
    # For long statements, a second source can corroborate both corrected
    # clauses directly even if there is no repeated term elsewhere in the clip.
    if (
        len(a) >= 20
        and not re.search(r"[。！？].", o)
        and sim(u, z) > 0.64
        and 0.8 < len(u) / len(z) < 1.25
        and a[-4:] == norm(o)[-4:]
        and len(re.findall("[一-龥]", a[:5])) >= 2
        and len(families(x, a[:5])) >= 3
        and len(families(x, a[:-5])) >= 2
        and not re.search("僕|私|お前|俺|あなた|さん|君|先生", a + o)
    ):
        return endings(o, a), "复听首尾分段交叉核对"
    for w in x.get("terms", []):
        if w not in a or w in o or len(families(x, w, True)) < 2:
            continue
        # A recurrent term must align with a long shared tail or two flanks.
        tail = SequenceMatcher(None, kana(o), u).find_longest_match()
        if (
            tail.size >= 5
            and w in b
            and not re.search("[。！？].", o)
            and sim(u, v) >= 0.8
            and 0.8 < len(u) / len(z) < 1.2
        ):
            if (
                o.endswith(("？", "?"))
                and a[-1] != norm(o)[-1]
                and b.endswith(norm(o)[-3:])
                and a[-3:-1] == b[-3:-1]
            ):
                a = a[:-1] + b[-1]
            return endings(o, a), "双短窗片内共词及长锚点"
        if (
            w in b
            and a.startswith(w)
            and len(families(x, w, True)) >= 3
            and len(u) <= 8
            and 0.75 < len(u) / len(z) < 1.3
        ):
            return endings(o, a), "三路片内共词"
        if (
            not re.search(r"[。！？].", o)
            and len(u) > 14
            and sim(u, z) > 0.6
            and len(families(x, a[:8])) >= 2
            and len(families(x, a[-8:])) >= 2
            and a[-3:] == norm(o)[-3:]
        ):
            return endings(o, a), "复听首尾分段交叉核对"


def build():
    j, c, tr, rows = load()
    names = lexicon(tr)[1]
    memory = []
    for x in rows:
        edit = suggest(x, names, memory)
        if edit and norm(edit[0]) != norm(x["jp"]):
            x.update(new=edit[0], method=edit[1])
    from additional import expand

    expand(j, c, tr, names, rows)
    return j, c, names, rows
