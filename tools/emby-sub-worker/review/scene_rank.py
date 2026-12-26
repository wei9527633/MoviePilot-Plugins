"""Read only machine outputs. Rank for review, never replace a subtitle here."""

import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache

from sudachipy import dictionary
from textbase import kana

tok = dictionary.Dictionary().tokenizer()


@lru_cache(None)
def content(s):
    return {
        t.dictionary_form()
        for t in tok.tokenize(s)
        if t.part_of_speech()[0] in ("名詞", "動詞", "形容詞", "形状詞")
        and len(kana(t.dictionary_form())) >= 2
        and t.dictionary_form()
        not in (
            "する",
            "なる",
            "ある",
            "いる",
            "やる",
            "いい",
            "言う",
            "これ",
            "こと",
            "もの",
            "そう",
            "よう",
            "それ",
            "せる",
            "とこ",
            "ところ",
            "れる",
            "出来る",
        )
    }


def family(n):
    return n.replace("QwenJP", "Qwen")


def sim(x, y):
    return SequenceMatcher(None, x, y, autojunk=False).ratio()


def near(j, i, limit=6, sec=24000):
    for d in (-1, 1):
        last = j[i]
        for off in range(1, limit + 1):
            n = i + off * d
            if n < 0 or n >= len(j):
                break
            x = j[n]
            if max(x.a, last.a) - min(x.b, last.b) > 8500 or abs(j[i].a - x.a) > sec:
                break
            yield n
            last = x


def turn(j, i, d):
    k = i + d
    return (
        k
        if 0 <= k < len(j) and max(j[k].a, j[i].a) - min(j[k].b, j[i].b) < 6000
        else None
    )


def utterances(j, idx, i):
    if i is None:
        return []
    x = j[i]
    return [x.text] + [
        y.text
        for n, y in idx.near(x)
        if n != "Whisper"
        and min(x.b, y.b) - max(x.a, y.a) > 0.42 * (x.b - x.a)
        and y.b - y.a < max(5000, 2.4 * (x.b - x.a))
    ]


def flow(j, zh, idx, i, add):
    x = j[i]
    z = zh[i].text
    p, f = turn(j, i, -1), turn(j, i, 1)
    prev = " ".join(utterances(j, idx, p))
    nxt = " ".join(utterances(j, idx, f))
    choices = utterances(j, idx, i)[1:]
    # Paired speech acts. Look for recognition alternatives completing the exchange.
    pairs = [
        (
            "道歉",
            "ごめん|すみません|申し訳|悪かった|失礼",
            "こちらこそ|こっちこそ|いえいえ|気にしない|大丈夫|すみません",
        ),
        (
            "致谢",
            "ありがと|助かりました",
            "こちらこそ|どういたしまして|いえいえ|とんでも",
        ),
        (
            "邀请",
            "ましょう|ませんか|しよう|お願い|くれる",
            "いいよ|はい|いや|だめ|ダメ|やめ|わかり|分かり",
        ),
        (
            "询问",
            "大丈夫|平気|どうした|痛い|いいの",
            "平気|大丈夫|だめ|ダメ|ない|はい|うん|いや",
        ),
    ]
    for act, q, r in pairs:
        if (
            re.search(q, prev)
            and not re.search(r, x.text)
            and any(re.search(r, c) for c in choices)
        ):
            add("C", 2.4, act + "与下一轮答语吻合")
    if (
        p is not None
        and re.search("あの|この|その|そこ|こちら|こっち|あっち", x.text)
        and re.search("那边|这边|这里|那里", z)
        and re.search("谢谢|对不起|抱歉|不好意思", zh[p].text)
    ):
        add("C", 2.25, "礼貌应答被译为地点")
    if (
        p is not None
        and re.search("我们|咱们|你们|他们|她们|他俩|她俩", z)
        and not re.search("たち|達|らも|みんな|二人|ふたり|あいつ", x.text)
        and re.search(
            "私|俺|僕|我|你",
            prev + nxt + zh[p].text + (zh[f].text if f is not None else ""),
        )
    ):
        add("C", 1.75, "话轮焦点与复数指代冲突")
    if (
        re.search("我|他|她|你", z)
        and re.search("どう|どこ|なに|何|なぜ|なんで", x.text)
        and not re.search("彼|俺|私|あいつ|お前|あなた|僕|あの子|この子|君", x.text)
        and p is not None
    ):
        add("C", 1, "省略主语的问答")
    for c in choices:
        if (
            re.search("ください|ないで|てほしい|くれない|やめて", c)
            and not re.search("ください|ないで|てほしい|くれない|やめて", x.text)
            and re.search(
                "ない|だめ|また|なら|来る|する|くる|ほしい|やめ|たい", prev + nxt
            )
        ):
            add("C", 2, "旁路有请求，需核对上下句意愿")
            break
    if (
        p is not None
        and not re.search("よね|でしょ|ですか|なの|かな|[?？]", x.text)
        and re.search("でも|けど|だって|いや", x.text)
        and re.search("できる|いい|でき|大丈夫", x.text)
        and re.search("ちゃう|だめ|ない|見つか|困る|ばれ|バレ", prev + nxt)
    ):
        add("C", 1.7, "转折后的许可与顾虑冲突")
    if any(
        re.search("[一-龥]{2,}|[ァ-ヶ]{3,}", c)
        and re.search("[ァ-ヶー]{3,}", x.text)
        and not any(w in c for w in re.findall("[ァ-ヶー]{3,}", x.text))
        and SequenceMatcher(None, kana(c), x.sound).ratio() > 0.54
        for c in choices
    ):
        add("L", 1.9, "片假名词与近音候选冲突")
    if (
        f is not None
        and re.search("[にをがとで]$", x.text.rstrip("…。"))
        and not re.search("[。！？?!]$", z)
    ):
        if any(
            y.a < x.b and y.b > j[f].a + 180
            for n, y in idx.near(x)
            if n.startswith("Qwen")
        ):
            add("C", 1.75, "旁路谓语跨行，核对格助词与受事")


roles = r"先生|先輩|後輩|部長|店長|お客|店員|友達|社長|監督|部員|[一-龥]{2,4}(?=さん|ちゃん|くん|君)"
event = r"ないで|やめて|やめろ|だめ|ください|ほしい|くれる|てもいい|させて|てもら|ちゃう|しない|ません|くれよ"
pron = r"他们|她们|它们|你们|我们|咱们|他俩|她俩|(?<!其)他|她"


def audit(j, zh, idx, data):
    freq = Counter(w for x in j for w in content(x.text))
    out = []
    for i, (x, z, (a, b, alts, sc)) in enumerate(zip(j, zh, data, strict=True)):
        assert (a, b) == (x.a, x.b) and x.text in alts
        clues = defaultdict(list)

        def add(k, n, reason):
            clues[k].append((n, reason))

        cn = z.text
        old = x.sound
        terms = content(x.text)
        nearby = list(near(j, i))
        ctx = " ".join(j[k].text for k in nearby)
        local = Counter(w for k in nearby for w in content(j[k].text))
        nearby_roles = Counter(re.findall(roles, ctx))
        compatible = [
            (n, y)
            for n, y in idx.near(x)
            if min(b, y.b) - max(a, y.a) > 0.4 * min(b - a, y.b - y.a)
            and y.b - y.a < max(4300, 2.1 * (b - a))
        ]
        raw = {family(n) for n, y in compatible if sim(y.sound, old) >= 0.85}
        evidence = defaultdict(set)
        for n, y in compatible:
            for w in sorted(content(y.text) - terms):
                evidence[w].add(family(n))
        if re.search("[가-힣]", x.text) or re.fullmatch("[这那]{3,}[。！？]*", cn):
            add("L", 4, "非日语转写或译文异常")
        if len(old) >= 4 and len(raw) <= 1 and len(compatible) >= 2:
            if any(len(s) >= 2 for s in evidence.values()):
                add(
                    "L",
                    2.4,
                    "跨家族异词 "
                    + "、".join(w for w, v in evidence.items() if len(v) >= 2),
                )
            if not raw:
                add("L", 1.3, "缺一致主轨")
            if any(
                freq[w] == 1
                and not any(w in y.text for n, y in compatible if family(n) not in raw)
                for w in terms
            ):
                add("L", 1.1, "孤立内容词")
        if len(old) >= 4 and len(old) / (b - a) * 1000 > 8.8:
            add("L", 0.85, "疑似截断")
        if any(
            re.findall(event, y.sound) != re.findall(event, old)
            for n, y in compatible
            if family(n) == "Qwen" and sim(old, y.sound) > 0.42
        ):
            add("L", 1.45, "意图分歧")
        if re.search(pron, cn) and not re.search(
            "彼|あいつ|みんな|二人|ふたり|たち|達|俺ら|僕ら", x.text
        ):
            add("L", 1.7, "第三人称或复数无明示")
        if re.search("让|被|给我|替我|帮我|帮你|对我|对你", cn):
            add("L", 0.75, "施受对象")
        if re.search("我.{0,8}你|你.{0,8}我", cn) and not re.search(
            "私|僕|俺|あなた|君|お前", x.text
        ):
            add("L", 0.9, "双人称推断")
        if re.search("[?？]", x.text) and not re.search("[？?]|吗|呢|吧", cn):
            add("L", 1.5, "疑问消失")
        if re.search(
            "被|られ|もら|てくれ|させ|てあげ|てやる", x.text
        ) and not re.search("被|给|帮|请|让|为", cn):
            add("L", 1, "核对动作方向")
        if sc and all(x.text in d for d in sc):
            winners = []
            for t in alts:
                if t == x.text or kana(t) == old or not all(t in d for d in sc):
                    continue
                delta = min(d[t] - d[x.text] for d in sc)
                if delta < 0.018 or not 0.6 <= len(kana(t)) / max(1, len(old)) <= 1.65:
                    continue
                if len(kana(t)) < 3 or kana(t) in old:
                    continue
                winners.append((delta, t))
            if winners:
                delta, t = max(winners)
                add("D", min(3, 0.75 + delta * 13), f"两窗音素更优 {t} (+{delta:.3f})")
        for w, v in evidence.items():
            if (
                w
                not in ("くれる", "さっき", "もらう", "あげる", "ちょっと", "ちゃんと")
                and local[w]
                and len(kana(w)) >= 3
                and w not in x.text
                and (len(raw) < 2 or len(v) > 1)
            ):
                add("C", 1.9 if local[w] >= 2 else 1.25, "前后文与异听同词 " + w)
        for role, count in nearby_roles.items():
            if role not in x.text and any(role in y.text for n, y in compatible):
                add("C", 2, "称呼在邻句和旁路重现 " + role)
        if (
            re.search(pron, cn)
            and len(nearby) >= 2
            and not any(re.search(pron, zh[k].text) for k in nearby)
        ):
            add("C", 1.25, "邻句未延续此人称")
        if i and i - 1 in nearby:
            p = j[i - 1]
            q = zh[i - 1]
            if (
                re.search("[?？]|ですか|なのか|かな", p.text + q.text)
                and len(old) <= 6
                and re.search("ええ|そう|うん|ない|はい|大丈夫|まだ|いや|違う", x.text)
                and re.search("没|不|是|好|要", cn)
            ):
                add("C", 1, "短答指向前问")
            if (
                x.a - p.b < 750
                and len(old) <= 6
                and (
                    re.search(
                        "から|のに|なら|ても|のは|たら|てる|どうして|なぜ", p.text
                    )
                    or re.search("如果|要是|为什么|怎么|只要", q.text)
                )
            ):
                if any(y.a < p.b - 300 and y.b > x.a + 300 for n, y in compatible):
                    add("C", 2.1, "疑问或条件被切断")

        flow(j, zh, idx, i, add)
        # Limit the effect of correlated flags within each evidence source.
        points = sum(
            round(sum(sorted((v for v, _ in clues[k]), reverse=True)[:2]), 3)
            for k in ("L", "D", "C")
        )
        out.append(
            dict(
                points=round(points, 4),
                proof={k: [r for _, r in v] for k, v in clues.items() if v},
            )
        )
    return out


def select(j, alerts, prior):
    # Distribute ties throughout the recording instead of preferring the opening.
    eligible = [
        i
        for i, x in enumerate(j)
        if x.a not in prior and alerts[i]["points"] > 0 and x.b - x.a <= 15000
    ]
    return sorted(
        eligible, key=lambda i: (-alerts[i]["points"], j[i].a * 100003 % 8978039)
    )[:100]
