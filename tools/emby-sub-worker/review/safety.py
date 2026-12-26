"""Second-round checks. Compare alignments on the same audio; never infer reference labels."""

import json, re
from propose import CACHE, sim, kana, norm, families
from difflib import SequenceMatcher


def attach(rows):
    scores = json.loads((CACHE / "声学复核.json").read_text())
    if scores["audio"] != json.loads((CACHE / "输入.json").read_text())["audio"][1]:
        raise ValueError("复听证据与原声版本不符")
    for x in rows:
        if "new" not in x:
            continue
        d = scores["items"][str(x["a"])]
        if x["b"] != d["end"]:
            raise ValueError("声学时间窗不匹配")
        x["delta"] = [
            round(d[k][x["new"]] - d[k][x["jp"]], 4)
            if x["new"] in d[k] and x["jp"] in d[k]
            else None
            for k in ("kana", "phone")
        ]


def strong(x, cut=0.08):
    return all(n is not None and n >= cut for n in x.get("delta", [None, None]))


def restored_stop(x):
    # Recover an omitted request only if a different recognizer places it inside
    # the target, with two strong acoustic margins and a third ASR family.
    return (
        norm(x["new"]) in ("止めて", "やめて")
        and x["method"] == "短窗与异路定位均为停止请求"
        and strong(x, 0.18)
        and len(families(x, x["new"])) >= 3
        and norm(x["sound"]["短窗Reazon"])
        == norm(x["sound"]["定位Sense"])
        == norm(x["new"])
    )


def prior_quoted(x):
    return (
        x["method"] == "原句与后句引语互证"
        and strong(x)
        and "ないでください" in x["new"]
        and "ください" in x["jp"]
        and "ない" not in x["jp"]
    )


def check(x, t):
    if not t:
        return ""
    method = x["method"]
    a = x["jp"]
    b = x["new"]
    o = x["zh"]
    if "允许" in o or re.search("能不能|可不可以|可以.*吗", o):
        if re.search("要不要|要.*吗|想.*吗", t) and not re.search("能|可以", t):
            return "许可问题变成意愿问题"
    if re.search("能不能|可以.*吗", o) and not re.search("能|可", t) and "かな" in a:
        return "请求方式发生变化"
    if method in ("译文跨句重复", "译文承接前句对象", "译文多带下句", "译文漏掉内容词"):
        return ""
    if any(z is None for z in x["delta"]):
        return "原文无法声学对齐"
    if max(x["delta"]) < -0.08:
        return "两种声学证据均反对"
    if method.startswith(("片内", "三路共尾", "近邻", "保留前句", "长窗姓名")):
        return ""
    if "停止请求" in method and not strong(x):
        return "停止请求声学证据不足"
    if prior_quoted(x) or restored_stop(x) or "否定请求" in method:
        return ""
    if (
        re.search("やめて|止めて|ないで", b)
        and not re.search("やめて|止めて|ないで", a)
        and not strong(x)
    ):
        return "请求方向需声学双重支持"
    if method == "双长窗定位与邻句名词":
        return "" if strong(x) else "邻句名词需双重支持"
    if method == "语言异常且三路支持":
        return "" if strong(x, 0.15) and len(families(x, b)) >= 4 else "跨语言证据不足"
    if method == "三路一致的停止请求":
        return ""
    if method == "三路片内共词" and strong(x):
        return ""
    # A consensus on the unchanged tail must not outvote disagreement about the changed word.
    u, v = kana(a), kana(b)
    match = SequenceMatcher(None, u, v, autojunk=False).find_longest_match()
    if method == "双短窗片内共词及长锚点":
        if not any(
            w in b and len(families(x, w, True)) >= 3 for w in x.get("terms", [])
        ) and not strong(x):
            return "替换词只有两路证据"
    if (
        method == "短窗近同文且有异轨"
        and re.search("[。？！].", a)
        and b.startswith(a.split("。")[0] + "。")
    ):
        return ""
    if min(x["delta"]) < -0.05 and not strong(x):
        return "声学结果不一致"
    if (
        method == "短窗近同文且有异轨"
        and max(x["delta"]) >= 0.15
        and min(x["delta"]) >= -0.03
        and len(v) >= 7
    ):
        anchors = [kana(x["sound"]["定位" + m]) for m in ("Reazon", "Sense")]
        if (
            all(len(y) >= 5 and y in v for y in anchors)
            and max(len(y) for y in anchors) >= len(v) - 1
            and len(families(x, b)) >= 2
        ):
            return ""
    if sim(u, v) < 0.55 or match.size < 3:
        return "整句变化大且缺少共同读音"
    if min(x["delta"]) < 0 and max(x["delta"]) < 0.1:
        return "整句声学支持不足"
    if re.search("ください|だめ|ダメ|ない|やめ", b) and not re.search(
        "ください|だめ|ダメ|ない|やめ", a
    ):
        return "新增请求方向不明"
    if "てよ" in b and "てよ" in a and match.size <= 3:
        return "仅命令句尾相同"
    return ""


def neutral(x, t):
    # Omit a hallucinated first-person possessor when the Japanese coordination
    # leaves one party unspecified. Do not substitute a different speaker.
    if (
        re.search("との", x["new"])
        and not re.search("僕|私|俺|自分", x["new"])
        and "我" not in x["zh"]
    ):
        t = re.sub(r"(?<=这是)我(?=和[^，。]{1,5}(?:之间)?的)", "", t)
    return t


def paired_veto(rows, proposals):
    veto = set()
    by_index = {x["i"]: x for x in rows}
    for x in rows:
        if x.get("method") != "原句与后句引语互证":
            continue
        i = x["i"]
        cited = by_index.get(i + 1, {})
        if (
            not proposals[i][0]
            or not proposals.get(i + 1, ("",))[0]
            or not norm(cited.get("new", "")).startswith(norm(x["new"]) + "って")
        ):
            veto.update([i, i + 1])
    return veto
