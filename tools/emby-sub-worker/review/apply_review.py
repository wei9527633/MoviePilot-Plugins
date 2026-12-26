"""Deterministic replay. This module never opens a reference or calls a model."""

import re, csv, json
from collections import Counter
import safety
from constrained import neutral_source
from context_pass import block, sense, block_answer
from translate import key, request
from propose import build, norm, kana, families, sim, CACHE
from prepare import OUT
from io_srt import stamp
from io_srt import Cue, save, validate

JP_NEG = re.compile("ない|なかった|なく|ません|ぬよ|じゃねえ|ずに")
JP_REFUSE = re.compile("やめて|やめろ|止めて|嫌だ|だめ|ダメ|ないで")
CN_REFUSE = re.compile("不要|不行|别|住手|停下|不可以|不许|够了|算了")
CN_NEG = re.compile("不|没|别|无|勿|甭|未|哪能|哪有|难以|无法")
ROLE = re.compile("先生|先輩|お前|あんた|あなた|彼女|僕|俺|私|母さん|父さん")


def clean(t):
    return re.sub(r"[^一-龥0-9a-zA-Z]", "", t)


def quoted_request(x):
    jp = x["new"]
    if "ないでくださいって" not in jp or "くださいって" not in x["jp"]:
        return False
    phrase = jp.split("って", 1)[0]
    return (
        "ないでください" in phrase
        and len(families(x, phrase, True)) >= 3
        and all(
            norm(x["sound"]["短窗" + m]).startswith(phrase) for m in ["Sense", "Reazon"]
        )
    )


def jp_guard(x, names):
    old, new = x["jp"], x["new"]
    if any(w in old and w not in new for w in names + ROLE.findall(old)):
        return "称呼或人称丢失"
    if JP_NEG.search(old) and not JP_NEG.search(new):
        return "原句否定消失"
    if JP_REFUSE.search(old) and not JP_REFUSE.search(new):
        return "原句拒绝消失"
    if quoted_request(x) or safety.prior_quoted(x) or safety.restored_stop(x):
        pass
    elif JP_REFUSE.search(new) and not JP_REFUSE.search(old):
        if "ないで" in new or len(families(x, new)) < 3:
            return "拒绝或否定冲突"
        if norm(x["sound"]["短窗Reazon"]) != norm(x["sound"]["短窗Sense"]):
            return "两路短窗对请求有分歧"
    elif JP_NEG.search(new) and not JP_NEG.search(old):
        return "出现新否定"
    if re.search("ください|くれ|ほしい", new) and not re.search(
        "ください|くれ|ほしい", old
    ):
        return "请求对象待确认"
    if (
        x["method"].startswith("两次短窗")
        and len(kana(new)) < 7
        and sim(kana(new), kana(old)) < 0.42
        and len(families(x, new)) < 4
        and not JP_REFUSE.search(new)
    ):
        return "短句变化大且缺额外佐证"
    if "？" in old and "？" not in new:
        return "疑问形式丢失"
    if (
        new != old
        and len(kana(new)) >= 8
        and any(kana(new) in kana(s) for s in x["ctx"])
    ):
        return "疑似邻句"
    return ""


def zh_guard(x, t, names, meaning):
    jp = x["new"]
    old = x["zh"]
    if not clean(t) or re.search(
        r"[\n\r|<>ぁ-んァ-ヶ]|前文|后文|翻译|译文|[A-Za-z]{3}|^\d+[.、]|参考|→|-->", t
    ):
        return "格式异常或混入上下文"
    if (
        len(clean(t)) > max(9, len(kana(jp)) * 1.65)
        or len(clean(t)) < len(kana(jp)) * 0.22
    ):
        return "译文长度异常"
    if any((n in t) != (n in jp) for n in names):
        return "中文姓名不符"
    if "先生" in jp and not re.search("老师|先生|医生", t):
        return "称谓未保留"
    if ("先生" not in jp and "老师" in t) or any(
        w in t and w not in old for w in ("她", "他", "你们", "我们", "他们", "她们")
    ):
        return "新增人物或复数"
    if (
        re.search("我.*你", old)
        and re.search("你.*我", t)
        or re.search("你.*我", old)
        and re.search("我.*你", t)
    ):
        return "我你顺序变化"
    if quoted_request(x) and not re.search("说|叫|让|[“「]", t):
        return "引语变成直接命令"
    if (
        "你" in t
        and "你" not in old
        and "我" in old
        and not re.search("君|お前|あなた", jp)
    ):
        return "新增第二人称"
    if "我" in t and "我" not in old and not re.search("私|僕|俺|自分|思う|思い", jp):
        return "新增第一人称"
    if (
        "你" in t
        and "你" not in old
        and "我" in old
        and "我" not in t
        and not re.search("お前|君|あなた", jp)
    ):
        return "说话对象变化"
    if JP_REFUSE.search(jp) and (
        not CN_REFUSE.search(t) or re.search("别停|不要停|停不|不想停|不能停", t)
    ):
        return "拒绝表达不符"
    # ないと at the end can express an obligation. A rhetorical question is
    # licensed only when the following translation retains the question.
    obligation = re.search("ないと[。！…]*$", jp) and re.search("得|必须|要|才行", t)
    rhetorical = "じゃない" in jp and re.search("吗|吧|？", t)
    if (
        JP_NEG.search(jp) and not obligation and not rhetorical or CN_NEG.search(old)
    ) and not (CN_NEG.search(t) or CN_REFUSE.search(t)):
        return "中文否定消失"
    if (jp.endswith(("？", "?")) or old.endswith(("？", "?"))) and not re.search(
        "[？?]|吗|呢|是不是|可不可以", t
    ):
        return "中文疑问丢失"
    if "選べ" in jp and re.search("可.*选|能.*选", old) and "选" not in t:
        return "选择变陈述"
    if "吗" in old and "吗" in t and "吗。" in t:
        return "疑问标点冲突"
    if (
        "。" not in jp.rstrip("。")
        and len(re.findall("[。！？?]", t.rstrip("。！？?"))) > 0
        and len(clean(t)) > len(clean(old)) * 1.4
    ):
        return "疑似串句"
    if (
        meaning == "着る"
        and "穿" not in t
        or meaning == "food"
        and not re.search("吃|餐|食|菜|料理", t)
    ):
        return "场景词义冲突"
    if (
        "フード" in jp
        and meaning != "food"
        and re.search("面罩|兜帽|帽子", t)
        and not re.search("面罩|兜帽|帽子", old)
    ):
        return "外来词缺少场景证据"
    if any(clean(t) == clean(n) for n in x.get("adjacent", []) if len(clean(n)) >= 5):
        return "重复邻句"
    return ""


def adjudicate(x, j, names, results):
    if "new" not in x:
        return "", "无足够证据", []
    q, n, idx = block(x, j, names)
    direct = [results[key(request(x, j, names, b))] for b in (True, False)]
    blocktext = block_answer(results.get(key("block:" + q), ""), n, idx)
    opts = direct + [blocktext]
    reason = jp_guard(x, names)
    if reason:
        return "", reason, opts
    if x["method"] == "译文跨句重复":
        src = neutral_source(x)
        neutral_text = results.get(key("neutral:" + src), "")
        if (
            not src
            or not re.search("那个人|那位|对方", neutral_text)
            or zh_guard(x, neutral_text, names, "")
        ):
            return "", "姓名分歧且缺少中性译文", opts
        return neutral_text, "采用", opts
    if x["method"] == "译文漏掉内容词" and "じゃない" in x["new"]:
        return "", "陈述否定与反问有歧义", opts
    valid = []
    why = []
    for k, t in enumerate(opts):
        t = safety.neutral(x, t)
        reason = zh_guard(x, t, names, sense(x, j))
        if reason:
            why.append(reason)
        else:
            valid.append((k, t))
    if not valid:
        return "", "、".join(dict.fromkeys(why)), opts

    if quoted_request(x):
        if not all(re.search("不要|别", z) for z in opts) or not any(
            k == 2 for k, _ in valid
        ):
            return "", "引语缺少一致的否定译法", opts
        return blocktext, "采用", opts
    if safety.prior_quoted(x) or safety.restored_stop(x):
        if len(valid) >= 2 and all(CN_REFUSE.search(t) for _, t in valid):
            return valid[-1][1], "采用", opts
        return "", "停止意图未获复译支持", opts
    if x["method"] == "译文承接前句对象":
        if any(k == 2 and re.search("这种|这个|那种|那个", t) for k, t in valid):
            return blocktext, "采用", opts
        return "", "前句对象未恢复", opts
    if x["method"] == "译文多带下句":
        for _, t in valid:
            if (
                len(clean(t)) >= 3
                and clean(x["zh"]).startswith(clean(t))
                and len(clean(t)) < len(clean(x["zh"]))
            ):
                return t, "采用", opts
        return "", "无可信分句边界", opts

    # Choose a valid translation with the most agreement, then contextual priority.
    def score(item):
        i, t = item
        return (sum(sim(clean(t), clean(s)) for _, s in valid), [2, 0, 1][i])

    idx, t = max(valid, key=score)
    if any(clean(t) == clean(x["zh"]) for _, t in valid):
        return "", "有译文与底稿相同", opts
    if sim(clean(t), clean(x["zh"])) > 0.86:
        return "", "仅小幅措辞变化", opts
    if re.sub("[都的了呢吧啊哦呀啦]", "", clean(x["zh"])) == re.sub(
        "[都的了呢吧啊哦呀啦]", "", clean(t)
    ):
        return "", "仅语气变化", opts
    if clean(x["zh"]) in clean(t) or clean(t) in clean(x["zh"]):
        if abs(len(clean(t)) - len(clean(x["zh"]))) <= 2:
            return "", "原意可保留", opts
    if (
        sim(kana(x["jp"]), kana(x["new"])) > 0.9
        and not re.search("片内|三路共尾", x["method"])
        and len(clean(t)) >= 4
        and sim(clean(t), clean(x["zh"])) > 0.48
    ):
        return "", "读音与中文近似", opts
    if (
        idx == 1
        and len(valid) == 1
        and len(families(x, x["new"])) < 3
        and not re.search("片内|近邻|三路共尾|首尾分段", x["method"])
    ):
        return "", "仅孤立译文可用", opts
    if (
        len(valid) > 1
        and max(sim(clean(t), clean(s)) for k, s in valid if k != idx) < 0.32
        and not sense(x, j)
    ):
        return "", "不同译法分歧较大", opts
    return t, "采用", opts


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for row in rows:
            w.writerow(
                [
                    "'" + s
                    if isinstance(s, str) and s.startswith(("=", "+", "-", "@"))
                    else s
                    for s in row
                ]
            )


def run():
    j, c, names, rows = build()
    safety.attach(rows)
    lookup = {(x.a, x.b): i for i, x in enumerate(c)}
    results = json.loads((CACHE / "译文.json").read_text())
    ja = j[:]
    chs = c[:]
    audit = []
    changed = []
    held = []
    proposals = {}
    for x in rows:
        k = lookup[x["a"], x["b"]]
        x["adjacent"] = [z.text for z in c[max(0, k - 1) : k] + c[k + 1 : k + 2]]
        t, why, opts = adjudicate(x, j, names, results)
        veto = safety.check(x, t)
        if veto:
            t, why = "", veto
        proposals[x["i"]] = (t, why, opts)
    paired_veto = safety.paired_veto(rows, proposals)
    for x in rows:
        k = lookup[x["a"], x["b"]]
        t, why, opts = proposals[x["i"]]
        if t and x["i"] in paired_veto:
            t, why = "", "两句需同时恢复"
        if t:
            chs[k] = Cue(x["a"], x["b"], t)
            ja[x["i"]] = Cue(x["a"], x["b"], x["new"])
        line = [
            k + 1,
            stamp(x["a"]),
            stamp(x["b"]),
            x["zh"],
            t or x["zh"],
            x["jp"],
            x.get("new", ""),
            why,
            x.get("method", ""),
            "、".join(x["why"]),
            x["sound"]["短窗Reazon"],
            x["sound"]["短窗Sense"],
            x.get("answer", ""),
            *(opts or [""] * 3),
            *x.get("delta", ["", ""]),
            results.get(key("neutral:" + neutral_source(x)), "") if "new" in x else "",
        ]
        audit.append(line)
        if t:
            changed.append(line)
        elif opts:
            held.append(line)
    for track, original, lang in [(ja, j, "ja"), (chs, c, "chs")]:
        validate(track)
        assert [(y.a, y.b) for y in track] == [(y.a, y.b) for y in original]
        save(OUT / ("自动复核候选." + lang + ".srt"), track)
    head = "中文序号 起点 终点 原中文 输出中文 原日文 日文提案 裁决 依据 触发原因 短窗Reazon 短窗Sense 小模型原建议 上下文译文 单句译文 连续三句译文 假名对齐差 音素对齐差 中性复译".split()
    for file, table in [
        ("疑点审计", audit),
        ("自动改动", changed),
        ("保留原句的提案", held),
    ]:
        write_csv(OUT / (file + ".csv"), head, table)
    scan = []
    jp_at = {(z.a, z.b): z.text for z in ja}
    status = {r[0]: r[7] for r in audit}
    for i, z in enumerate(chs, 1):
        jp = jp_at[z.a, z.b]
        t = z.text
        flags = []
        if JP_REFUSE.search(jp) and not CN_REFUSE.search(t):
            flags.append("核对拒绝")
        if JP_NEG.search(jp) and not CN_NEG.search(t) and not CN_REFUSE.search(t):
            flags.append("核对否定")
        if any((n in jp) != (n in t) for n in names):
            flags.append("核对姓名")
        if "先生" in jp and not re.search("老师|先生|医生", t):
            flags.append("核对称谓")
        if re.search("你.*我|我.*你|他们|她们|她|(?<!其)他(?!人)", t) and not re.search(
            "君|あなた|お前|彼|僕|私|俺", jp
        ):
            flags.append("核对说话对象")
        if flags:
            scan.append(
                [i, stamp(z.a), jp, t, "、".join(flags), status.get(i, "未复听")]
            )
    write_csv(
        OUT / "全片中文风险.csv", "中文序号 起点 日文 中文 提示 复听裁决".split(), scan
    )
    print(len(rows), len(changed), len(held), Counter(y[7] for y in held))


if __name__ == "__main__":
    run()
