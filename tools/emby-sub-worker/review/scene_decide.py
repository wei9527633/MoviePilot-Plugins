"""Propose only if local recognition matches an independent ASR family. Never read a reference."""

import re
from difflib import SequenceMatcher

from decide import norm
from textbase import CRITICAL, kana
from translate import SYSTEM


def sim(a, b):
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def protected(old, new):
    return CRITICAL.findall(kana(old)) != CRITICAL.findall(kana(new)) or any(
        re.findall(p, old) != re.findall(p, new)
        for p in [
            r"先生|さん|君|お前|僕|私|俺|彼女|彼",
            r"ません|なく|ない|だめ|ください|やめ|欲しい|ほしい",
        ]
    )


def proposals(j, idx, records, alerts):
    for i, x in records.items():
        z = j[i]
        a = z.a
        b = z.b
        if not z.sound:
            continue
        r = {kana(t): norm(t) for t in reversed(x["R"]) if len(kana(t)) >= 4}
        s = {kana(t) for t in x["S"]}
        nearby = [
            (n, y) for n, y in idx.near(z) if n.startswith("Qwen") or n == "Whisper"
        ]
        candidates = []
        for u in sorted(r.keys() & s):
            if u == z.sound or u in z.sound:
                continue
            v = r[u]
            if protected(z.text, v):
                continue
            action = "局部"
            k = i
            if u.startswith(z.sound) and len(u) > len(z.sound) + 3 and i + 1 < len(j):
                if (
                    j[i + 1].a - b > 650
                    or len(j[i + 1].sound) < 3
                    or not re.search("[がをとにで]$", norm(z.text))
                ):
                    continue
                if protected(z.text + j[i + 1].text, v):
                    continue
                if not any(
                    y.b > j[i + 1].a + 200
                    and u.endswith(y.sound)
                    and len(y.sound) > len(u) - len(z.sound) + 1
                    for n, y in nearby
                ):
                    continue
                k = i + 1
                action = "跨行"
            elif (
                not any(
                    y.sound == u or sim(y.sound, u) > 0.93 and y.sound[:2] == u[:2]
                    for _, y in nearby
                )
                or sim(u, z.sound) < 0.4
                and not (
                    i
                    and a - j[i - 1].b < 4200
                    and re.search("道歉|礼貌应答", str(alerts[i]["proof"]))
                )
            ):
                continue
            if u in [n.sound for n in j[max(0, i - 1) : i] + j[k + 1 : k + 2]]:
                continue
            if any(c in z.text for c in "？?"):
                v += "？"
            else:
                v += "。"
            candidates.append({"i": i + 1, "k": k + 1, "new": v, "action": action})
        if len(candidates) == 1:
            yield candidates[0]


def render(ask, p, j, zh):
    i = p["i"] - 1
    k = p["k"] - 1
    before = " ".join(t.text for t in j[max(0, i - 3) : i] if j[i].a - t.b < 11000)
    after = " ".join(t.text for t in j[k + 1 : k + 4] if t.a - j[k].b < 11000)
    ref = f"前文参考（不要输出）：{before}\n后文参考（不要输出）：{after}\n"
    if (
        before
        and re.search("すみません|ごめん|申し訳", before)
        and re.search("こちらこそ", p["new"])
    ):
        ref += "这是回应对方道歉的客套话。\n"
    if re.search("你们|我们|他们|她们", zh[i].text) and not re.search(
        "たち|達|あなた|僕|お前|君|私|俺", p["new"]
    ):
        ref += "原文省略主语，译文也省略人称代词。\n"
    targets = [p["new"], p["new"]]
    # Expand ellipsis only for translation, never modify Japanese evidence.
    if i and j[i].a - j[i - 1].b < 4000 and kana(p["new"]) == "こちらこそ":
        m = re.search(
            "すみません|ごめんなさい|申し訳ありません|ありがとう(?:ございます)?",
            j[i - 1].text,
        )
        if m:
            targets[0] = norm(p["new"]) + "、" + m[0] + "。"
    if p["action"] == "还原间接询问":
        targets[0] = re.sub("どうかな(?:って|と)思.*$", "どうかな？", p["new"])
        ref = ""
    if p["action"] == "核对被动句施受":
        ref = "格助词「に」标明动作发出者，请保持被动语态。\n"
    translations = [
        ask(prefix + "将下面的日文文本翻译成中文：\n" + t, SYSTEM, limit=85)
        for prefix, t in zip((ref, ""), targets)
    ]

    # After a contextual response leaks another line, retry only a complete
    # merged question or a phrase backed by independent acoustic scores.
    if p["action"] in ("话题与问句重断", "多路复听复核") and re.search(
        r"[\n\r]|前文|后文|参考|翻译|译文", translations[0]
    ):
        translations[0] = ask(
            "翻译成简短自然的中文字幕，只输出一句：\n" + targets[0], SYSTEM, limit=85
        )
        p["retried"] = True
    return translations


def decide(p, features, j, zh):
    i = p["i"] - 1
    k = p["k"] - 1
    old = "".join(c.text for c in zh[i : k + 1])
    a, b = p["translations"]
    new = p["new"]
    if not all(t and not re.search("[ぁ-んァ-ヶA-Za-z<>|\n]", t) for t in (a, b)):
        return "", "译文格式异常"
    if (
        i
        and j[i].a - j[i - 1].b < 4000
        and kana(new) == "こちらこそ"
        and re.search("ごめん|すみません|申し訳", j[i - 1].text)
    ):
        if re.search("对不起|道歉|抱歉", a) and "C" in features["proof"]:
            return a, "按上一句道歉补足省略的答语"
        return "", "礼貌应答未还原"
    if re.search("你们|我们|他们|她们", a) and not re.search(
        "達|たち|僕ら|俺ら|あいつら|二人|皆", new
    ):
        a = re.sub(r"^(看来|好像|原来)(你们|我们|他们|她们)(?=[一-龥]{4,})", r"\1", a)
        if a != p["translations"][0] and a == re.sub("你们|我们|他们|她们", "", old):
            return a, "无主语证据，省略复数代词"
        return "", "复数人称未证实"
    for w in ["我", "你", "他", "她"]:
        if (
            w in (a.replace("其他", "") if w == "他" else a)
            and w not in old
            and not re.search("私|俺|僕|あなた|彼|お前", new)
        ):
            return "", "翻译擅加人称"
    if sim(a, b) < 0.64:
        return "", "两次翻译分歧"
    if re.search("不行|不要|别|住手|不可以", old):
        return "", "拒绝或制止保持原文"
    if "意图分歧" in str(features["proof"]):
        return "", "意图分歧，留待独立核对"
    if "？" in new and "？" not in a:
        return "", "疑问丢失"
    if p["action"] in ("多路复听复核", "片内用词与扩窗复听"):
        return a, p["action"]
    if p["action"] == "跨行":
        return a, "整句跨行复听吻合"
    return a, "短窗与旁路一致"
