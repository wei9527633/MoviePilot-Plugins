from decide import norm, families
from propose import sim, kana, endings
import re


def candidates(x):
    s = x["sound"]
    a, b = map(norm, (s["短窗Reazon"], s["短窗Sense"]))
    o = norm(x["jp"])
    if "new" in x or not o:
        return
    seen = {o}
    for raw in (a, b, norm(s["定位Reazon"]), norm(s["定位Sense"])):
        k = kana(raw)
        if raw in seen or len(k) < 3 or k == kana(o) or k in kana(o) or kana(o) in k:
            continue
        seen.add(raw)
        if not (0.65 <= len(k) / max(len(kana(o)), 1) <= 1.5):
            continue
        support = families(x, raw)
        if len(support) >= 3 or (len(support) >= 2 and sim(kana(a), kana(b)) > 0.68):
            yield endings(x["jp"], raw), "多源短窗再审"
    # Keep any clause which is not covered by both recognizers.
    for p in re.finditer("[。？！、]", x["jp"]):
        prefix = x["jp"][: p.end()]
        tail = norm(x["jp"][p.end() :])
        if len(tail) < 5:
            continue
        for text in (a, b):
            if (
                len(text) < 5
                or text in tail
                or tail in text
                or not 0.68 <= len(text) / len(tail) <= 1.25
            ):
                continue
            if (
                len(families(x, text)) >= 3
                and sim(kana(tail), kana(text)) > 0.6
                and tail[-2:] == text[-2:]
            ):
                yield endings(x["jp"], prefix + text), "保留前句修复末句"


def expand(j, c, tr, names, rows):
    """Use neighboring speech for local corrections and repeated requests."""
    from decide import repeated, words_re

    words = repeated(j, tr)
    zh = {(z.a, z.b): z.text for z in c}
    by_index = {x["i"]: x for x in rows}
    for x in rows:
        if "new" in x:
            continue
        i = x["i"]
        o = x["jp"]
        s = x["sound"]
        a, b = [norm(s["短窗" + m]) for m in ("Reazon", "Sense")]
        l, r = [norm(s["定位" + m]) for m in ("Reazon", "Sense")]

        def put(t, how):
            if norm(t) != norm(o) or how.startswith("译文"):
                x.update(new=t, method=how)

        # A later quotation may settle the first turn only if its own window agrees.
        nxt = by_index.get(i + 1)
        if (
            nxt
            and nxt["a"] - x["b"] < 3500
            and "new" in nxt
            and norm(nxt["jp"]).startswith(norm(o) + "って")
        ):
            first = nxt["new"].split("って", 1)[0]
            if (
                first.endswith("ないでください")
                and first == a
                and sim(kana(b), kana(first)) > 0.76
                and len(families(nxt, first, True)) >= 3
                and "ないでください" in r
            ):
                put(endings(o, first), "原句与后句引语互证")
                continue
        if (
            "中文否定风险" in x["why"]
            and "じゃない" in o
            and len(kana(o)) < 11
            and "じゃない" in b
        ):
            if (
                i
                and j[i - 1].b >= x["a"] - 3500
                and norm(j[i - 1].text).endswith(("の", "こと", "もの"))
                and norm(j[i - 1].text) + norm(o) in norm(s["长窗Reazon"])
            ):
                put(o, "译文承接前句对象")
            elif o.startswith(tuple(words_re.findall(o))) and norm(o) == b:
                put(o, "译文漏掉内容词")
        if "new" in x:
            continue
        # Detect output copied from another turn. Never copy the neighbor into the target.
        for z in j[i + 1 : i + 4]:
            near = zh.get((z.a, z.b), "")
            if z.a - x["b"] > 12000 or len(x["zh"]) < 9 or sim(x["zh"], near) < 0.72:
                continue
            if (
                norm(z.text).startswith(norm(o))
                and len(norm(z.text)) >= len(norm(o)) + 3
            ):
                put(o, "译文多带下句")
            if len(x["zh"]) >= 16 and sim(kana(z.text), kana(o)) < 0.5:
                put(o, "译文跨句重复")
        if "new" in x:
            continue
        if (
            l == r
            and l
            and l.endswith("ですか")
            and len(families(x, l)) >= 3
            and any(w in "".join(x["ctx"]) and w not in o for w in words_re.findall(l))
        ):
            put(l + "？", "双长窗定位与邻句名词")
            continue
        for w in names:
            # Replace a homophone only when the time-localized spelling and the
            # short reading agree, and both ends are anchored to original speech.
            if (
                w in l
                and w not in o
                and kana(w) in kana(a)
                and norm(o)[:4] == a[:4]
                and norm(o)[-3:] == a[-3:]
                and len(a) >= 10
                and sim(kana(a), kana(b)) > 0.68
            ):
                for m in re.finditer("[一-龥々]{2,5}", a):
                    if kana(m[0]) == kana(w) and len(families(x, a[:5])) >= 3:
                        put(
                            endings(o, a[: m.start()] + w + a[m.end() :]),
                            "长窗姓名与短窗同音",
                        )
        if "new" in x:
            continue
        for w in words_re.findall(a):
            if (
                w in o
                or (
                    w not in words
                    and not any(w in z.text and abs(z.a - x["a"]) > 8000 for z in j)
                )
                or len(kana(w)) < 4
                or not (w in b or w in l)
            ):
                continue
            if len(families(x, w, True)) < 2:
                continue
            right = a.split(w, 1)[1][:3]
            if len(right) < 3:
                continue
            for m in re.finditer(r"[一-龥々]{2,6}", o):
                if (
                    not o[m.end() :].startswith(right)
                    or len(m[0]) != len(w)
                    or not m.start()
                ):
                    continue
                if (
                    len(families(x, w + right, True)) >= 2
                    and len(families(x, m[0] + right, True)) <= 3
                    and (w in b or sim(kana(w), kana(m[0])) >= 0.5)
                    and o[m.start() - 1] in a.split(w, 1)[0][-2:]
                ):
                    put(o[: m.start()] + w + o[m.end() :], "片内词与前后搭配复现")
        if "new" in x:
            continue
        # Preserve the beginning of an utterance when the short decode only covers its end.
        if len(a) >= 6 and len(families(x, a)) >= 3:
            for p in reversed(list(re.finditer("[。？！、]", o))):
                tail = norm(o[p.end() :])
                if (
                    not any(
                        norm(o[: p.end()]).endswith(a[:m]) for m in range(2, len(a) + 1)
                    )
                    and len(tail) >= 6
                    and sim(kana(a), kana(tail)) > 0.63
                    and tail[-3:] == a[-3:]
                    and a != tail
                    and a in b
                ):
                    put(endings(o, o[: p.end()] + a), "保留前句修复末句")
                    break
        if "new" in x:
            continue
        if (
            a.endswith("ください")
            and not re.search("ない|なかった|やめ|くれ|ください", o)
            and a == l
            and len(families(x, a)) >= 2
            and len(kana(r)) >= 6
            and kana(a).endswith(kana(r))
        ):
            put(endings(o, a), "双定位请求尾部")
        if "new" in x:
            continue
        if (
            a.endswith("よ")
            and len(a) >= 8
            and a[0] == o[0]
            and len(families(x, a[:-1])) >= 2
            and a[-5:-1] == norm(o)[-4:]
            and sim(kana(a), kana(b)) > 0.73
        ):
            put(endings(o, a[:-1]), "两路条件分句")
        if "new" in x:
            continue
        if (
            len(o) > 7
            and re.search("ない|なく", o)
            and re.search("ない|なく", b)
            and len(families(x, b)) >= 2
            and sim(kana(b), kana(o)) > 0.78
            and b.endswith("だ")
            and "れば" in b
            and "れば" not in o
        ):
            put(endings(o, b), "条件句与否定共现")
        if "new" in x:
            continue
        for new, method in candidates(x):
            if (
                len(families(x, new)) >= 3
                and sim(kana(o), kana(new)) > 0.72
                and norm(new) == a
                and kana(a) == kana(b)
                and len(kana(a)) >= 8
            ):
                put(new, method)
                break
