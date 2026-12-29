"""Conservative checks for fluent Japanese-to-Chinese alignment errors."""

import re
from difflib import SequenceMatcher

QUESTION = re.compile(r"(?:えっ?|はっ?|ん|何|なに)[?？]+")
REACTION = re.compile(
    r"(?:咦|嗯|诶|欸|啊|哈|什么|怎么|怎么了|啥|什么事|怎么回事)[?？!！…]*"
)
THIRD = re.compile(r"^(?:あの人|あの子|あいつ|彼女|彼)[はがも]")
PERSON = re.compile(r"你|您|君|お前|あなた|あんた")
SCOPE = re.compile(
    r"(?:じゃ|では)(?:でき|出来)な(?:い|かった)(?:こと|事)が(?:でき|出来)た"
)
ACHIEVED = re.compile(r"做到[了啦]|办到[了啦]|完成了|做成了|成功了|实现了|终于.{0,3}能")
NEGATIVE = re.compile(r"办不到|做不到|没法|无法|不能|不可能|没能|做不了|办不了|完不成")


def core(s):
    return "".join(c for c in s if c.isalnum())


def similarity(a, b):
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def leaked_group(rows, end):
    """Require both a displaced reaction and a second, unrelated Japanese triplet."""
    if end < 2:
        return False
    first = rows[end - 2 : end + 1]
    if any(
        b.get("start", 0) - a.get("end", 0) > 6
        for a, b in ((first[0], first[1]), (first[1], first[2]))
    ):
        return False
    z = core("".join(r["zh"] for r in first))
    j = core("".join(r["jp"] for r in first))
    if not (14 <= len(z) <= 160 and 8 <= len(j) <= 160):
        return False
    # A batch may skip cached acknowledgments. Search for the copied text
    # instead of assuming a fixed batch length.
    for i in range(end + 1, min(end + 40, len(rows) - 2)):
        later = rows[i : i + 3]
        other = core("".join(r["zh"] for r in later))
        if (
            12 <= len(other) <= 160
            and similarity(z, other) >= 0.75
            and similarity(j, core("".join(r["jp"] for r in later))) < 0.45
        ):
            return True
    return False


def issues(rows):
    for i, r in enumerate(rows):
        jp, zh = r["jp"].strip(), r["zh"].strip()
        if QUESTION.fullmatch(jp) and len(core(zh)) >= 7 and leaked_group(rows, i):
            yield i - 2, i + 1, "alignment"
        elif (
            i
            and re.search(r"じゃなきゃ(?:ダメ|だめ)", jp)
            and re.search(r"^不.+怎么行", zh)
            and re.fullmatch("[一-鿿ぁ-ゖァ-ヺー]{2,8}は", rows[i - 1]["jp"])
            and 0 <= r.get("start", 0) - rows[i - 1].get("end", 0) < 2
        ):
            yield i - 1, i + 1, "obligation"
        elif (
            THIRD.search(jp)
            and not PERSON.search(jp)
            and PERSON.search(zh)
            and not re.search("他|她|那|对方", zh)
        ):
            yield i, i + 1, "person"
        elif (
            SCOPE.search(jp)
            and not re.search("できた(?:ら|なら|り|か)|[?？]", jp)
            and (not NEGATIVE.search(zh) or not ACHIEVED.search(zh))
        ):
            yield i, i + 1, "scope"


def supports(reason, group, alt):
    if reason == "alignment":
        return (
            REACTION.fullmatch(alt[-1])
            and all(len(core(s)) >= 2 for s in alt[:-1])
            and similarity(core("".join(r["zh"] for r in group)), core("".join(alt)))
            < 0.65
        )
    if reason == "obligation":
        # Re-translate the short topic with its predicate. Require a stable
        # subject and shared content before switching to affirmative wording.
        subject = re.sub(r"(就是|就得|是|嘛|啊)$", "", core(group[0]["zh"]))
        old = re.fullmatch(r"不(.+?)(?:一点|点)?怎么行[呢啊呀]?", core(group[1]["zh"]))
        return (
            old
            and subject
            and subject == core(alt[0])
            and len(old[1]) >= 2
            and old[1] in alt[1]
            and alt[1].startswith(("必须", "一定要", "得要", "就得"))
            and not re.search("没|不|无|别", alt[1])
        )
    text = alt[0]
    old = group[0]["zh"]
    if reason == "person":
        # Only permit the referent to change. Do not silently change the predicate.
        def neutral(s):
            return re.sub("那个人|那孩子|那个孩子|那家伙|他|她|你|您", "", core(s))

        return (
            not PERSON.search(text)
            and re.search("那个人|那孩子|那个孩子|那家伙|他|她", text)
            and neutral(text) == neutral(old)
        )
    if reason == "scope":
        return (
            NEGATIVE.search(text)
            and not re.search("只有|只能|才能", text)
            and ACHIEVED.search(text)
            and not re.search("没(?:有)?(?:做到|办到|完成)了", text)
            and re.findall(
                r"[一二三四五六七八九十0-9]+",
                text.replace("两", "二").replace("俩", "二"),
            )
            == re.findall(
                r"[一二三四五六七八九十0-9]+",
                old.replace("两", "二").replace("俩", "二"),
            )
        )
    return False
