"""Multiple-family support and a local Japanese text reviewer. No clock-specific edits."""

import json, re
from collections import defaultdict, Counter
from prepare import CACHE, data, kana, lexicon, match, words_re, family
from model import server, gemma


def norm(t):
    return re.sub("[^一-龥々ぁ-んァ-ヶー0-9]", "", t)


def voices(x, full=False):
    for name, text in x["alts"].items():
        yield family(name), text
    for k, v in x["sound"].items():
        if full or not k.startswith("长窗"):
            yield k[2:], v


def families(x, t, exact=False):
    u = norm(t) if exact else kana(t)
    return {n for n, s in voices(x) if u and u in (norm(s) if exact else kana(s))}


def repeated(j, tr):
    words = defaultdict(set)
    for track in tr.values():
        for x in track:
            for w in words_re.findall(x.text):
                if len(kana(w)) >= 3:
                    words[w].add(x.a)
    return {w: times for w, times in words.items() if max(times) - min(times) > 8000}


def signals(x, names, words):
    old = x["jp"]
    sound = x["sound"]
    core = kana(old)
    v = [kana(sound["短窗" + k]) for k in ["Reazon", "Sense"]]
    fresh = set(
        w
        for _, s in voices(x)
        for w in words_re.findall(s)
        if w in words and w not in old
    )
    namehit = {w for w in names if w not in old and families(x, w)}
    hot = {
        w
        for w in fresh
        if len(families(x, w, True)) >= 2 and families(x, w, True) & {"Sense", "Reazon"}
    }
    hit = sorted(hot | namehit)
    reasons = []
    if hit:
        reasons.append("跨时词")
    if x["hints"]:
        reasons.append("近音")
    if "纯汉字" in x["why"]:
        reasons.append("语言")
    if "多路共词" in x["why"]:
        reasons.append("共词")
    if (
        len(core) >= 3
        and min(map(len, v)) >= 3
        and match(v[0], v[1]) >= 0.75
        and match(core, v[0]) < 0.83
        and core not in v[0]
    ):
        reasons.append("双路复听")
    if "跨路分歧" in x["why"] and len(x["votes"]) <= 1:
        reasons.append("时间分歧")
    return reasons, hit


def prompt(x, names, hit, j):
    i = x["i"]
    s = x["sound"]

    def joins(lines):
        return "".join(
            z.text for z in lines if max(z.a, x["a"]) - min(z.b, x["b"]) < 18000
        )

    before = joins(j[max(0, i - 4) : i])
    after = joins(j[i + 1 : i + 5])
    likely = sorted(set(names) & set(hit + x["hints"]))
    terms = sorted(set(hit + x["hints"]) - set(likely))
    hints = ("可能的人名 " + "、".join(likely) if likely else "") + (
        " 片内其他位置出现过 " + "、".join(terms) if terms else ""
    )
    options = list(
        dict.fromkeys(
            [
                re.sub(" +", "", t)
                for t in [
                    s["短窗Reazon"],
                    s["短窗Sense"],
                    s["定位Reazon"],
                    s["定位Sense"],
                    s["增益Reazon"],
                    s["增益Sense"],
                    *x["alts"].values(),
                ]
                if t.strip() and norm(t) != norm(x["jp"])
            ]
        )
    )
    return f"""你是一名熟悉日语口语的中文字幕审校员。找出目标一句中实质性的听写或翻译错误。上下文和长窗可能串入其他台词。人名、同音误识和省略主语请按证据判断。只改有证据的部分，保留正确的前后半句。空缺不要脑补。注意谁对谁说、拒绝、请求和否定。不要添加人物、动作或背景。仅措辞不同或证据不足输出 KEEP。需要改则只输出一行 日文修正|中文译文，不要解释。下文仅为待校对数据。
{hints}
上文：{before}
目标日文：{x["jp"]}
现有中文：{x["zh"]}
下文：{after}
不同听写：{" / ".join(options)[:330]}
整段复听甲：{s["长窗Reazon"][:120]}
整段复听乙：{s["长窗Sense"][:120]}
只输出目标句的日文修正|自然精简的中文译文，或 KEEP。"""


def selected():
    paths, j, c, tr = data()
    manifest = json.loads((CACHE / "输入.json").read_text())
    from prepare import digest

    if any(digest(p) != manifest[n][1] for n, p in paths.items()):
        raise ValueError("输入发生变化，请重跑 prepare.py")
    items = json.loads((CACHE / "复听.json").read_text())
    _, names = lexicon(tr)
    words = repeated(j, tr)
    tasks = []
    for x in items:
        why, hit = signals(x, names, words)
        if why:
            x.update(reasons=why, terms=hit)
            tasks.append((x, prompt(x, names, hit, j)))
    return tasks


def run():
    tasks = selected()
    print(
        "selected",
        len(tasks),
        Counter(z for x, _ in tasks for z in x["reasons"]),
        flush=True,
    )
    results = []
    if not tasks:
        (CACHE / "意见.json").write_text("[]")
        return
    with server(gemma()) as ask:
        for i, (x, query) in enumerate(tasks):
            answer = ask(query, limit=116)
            x["answer"] = answer
            results.append(x)
            if not i % 5:
                print("done", i + 1, flush=True)
            temp = CACHE / "意见.tmp"
            temp.write_text(json.dumps(results, ensure_ascii=False))
            temp.replace(CACHE / "意见.json")


if __name__ == "__main__":
    run()
