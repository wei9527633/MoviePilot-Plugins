"""Optional, film-local spelling and acoustic checks before translation."""

import re
from collections import Counter, defaultdict

TITLE = r"(?:さん|くん|様|ちゃん|君)"
NAME = re.compile(r"(?<![一-鿿])([一-鿿]{2,4})(?=" + TITLE + ")")
# A predicate followed immediately by a finite verb, or a second question
# without a particle, is a reason to listen again, never a replacement rule.
ODD = re.compile(
    r"^(?:大?好き|嫌い|得意|苦手|上手|下手|無理|綺麗)[一-鿿][うくぐすつぬぶむる]"
)
QUERY = re.compile(
    r"^([一-鿿]{2,3}(?:嫌い|好き|得意|苦手|上手|下手|綺麗))((?:どう|いかが)(?:かな|ですか|だい|でしょうか))$"
)
PUNCT = re.compile(r"[、，,。.!！?？\s]")
PROTECTED = re.compile(
    r"[^ぁ-ゖァ-ヺ一-鿿々ー]|[一二三四五六七八九十百千万]|私|僕|俺|彼|君|先生|さん|ちゃん|ないで|やめ|違う"
)


def dictionary():
    try:
        import pykakasi

        return pykakasi.kakasi().convert
    except (ImportError, OSError):
        return None


def film_names(rows, convert):
    """Require repeated honorifics, a unique reading, and a name boundary."""
    counts = Counter()
    for row in rows:
        counts.update(set(NAME.findall(row["text"])))
    readings = defaultdict(set)
    for name in counts:
        sounds = convert(name)
        if len(sounds) == 1 and re.fullmatch("[ぁ-ゖ]{4,8}", sounds[0]["hira"]):
            readings[sounds[0]["hira"]].add(name)
    unique = {
        key: next(iter(names)) for key, names in readings.items() if len(names) == 1
    }
    return {key: name for key, name in unique.items() if counts[name] >= 2}


def spelling(rows, convert):
    aliases = film_names(rows, convert)
    if not aliases:
        return rows, 0
    pattern = re.compile(
        r"(?P<name>"
        + "|".join(sorted(aliases, key=len, reverse=True))
        + r")(?="
        + TITLE
        + r"|のこと|か?[。?？!！、]*$)"
    )
    out, changed = [], 0
    for row in rows:

        def replace(m):
            # Embedded kana only count if followed by an explicit honorific.
            tail = m.string[m.end() :]
            if (
                m.start()
                and m.string[m.start() - 1] not in " 、。？！!?"
                and not re.match(TITLE, tail)
            ):
                return m[0]
            return aliases[m[0]]

        text = row["text"]
        if not row.get("dual_speaker"):
            text = pattern.sub(replace, text)
        changed += int(text != row["text"])
        out.append(dict(row, text=text))
    return out, changed


def near_name(text, aliases):
    """Only an isolated, single-kana discrepancy may request a name check."""
    if not re.fullmatch("[ぁ-ゖ]{4,8}", text) or text in aliases:
        return None
    matches = [
        name
        for key, name in aliases.items()
        if len(text) == len(key)
        and text[:2] == key[:2]
        and text[-1] == key[-1]
        and sum(x != y for x, y in zip(text, key)) == 1
    ]
    return matches[0] if len(matches) == 1 else None


def proposals(rows, aliases=None):
    """Return indices. Each cue must have a clear preceding audio anchor."""
    aliases = aliases or {}
    indices = []
    for i in range(1, len(rows)):
        prev, row = rows[i - 1 : i + 1]
        text = row["text"].strip().rstrip("。!?！？")
        prefix = PUNCT.sub("", prev["text"])
        name = near_name(text, aliases)
        if (
            not (name or ODD.match(text) or QUERY.fullmatch(text))
            or PROTECTED.search(text)
            or row.get("dual_speaker")
            or prev.get("dual_speaker")
            or not re.fullmatch("[ぁ-ゖァ-ヺ一-鿿ー]{1,14}", prefix)
            or (len(prefix) == 1 and not name)
            or not 0 <= row["start"] - prev["end"] <= 1.5
            or not 0 < row["end"] - prev["start"] <= 6.5
        ):
            continue
        indices.append(i)
    return indices[:4]


def repair(rows, i, answers, convert, isolated=(), aliases=None):
    """Require two different windows to reproduce the prefix and the same repair."""
    if len(answers) != 2 or any(
        not isinstance(s, str) or len(s) > 100 for s in answers
    ):
        return None
    a, b = (PUNCT.sub("", s) for s in answers)
    anchor = PUNCT.sub("", rows[i - 1]["text"])
    old = rows[i]["text"].strip()
    source = old.rstrip("。!?！？")
    tail = old[len(source) :]
    if not anchor or a != b or not a.startswith(anchor):
        return None
    new = a[len(anchor) :]
    if (
        not new
        or new == source
        or PROTECTED.search(new)
        or ODD.match(new)
        or QUERY.fullmatch(new)
    ):
        return None
    # A near match alone never changes text. Both acoustic windows must
    # explicitly reproduce the exact kanji seen elsewhere in this film.
    if new == near_name(source, aliases or {}):
        return new + tail
    if ODD.match(source):
        # Same pronunciation, one changed kanji already used in nearby dialogue.
        diff = [y for x, y in zip(source, new) if x != y]
        if (
            len(new) != len(source)
            or len(diff) != 1
            or not re.fullmatch("[一-鿿]", diff[0])
            or not any(diff[0] in r["text"] for r in rows[max(0, i - 16) : i])
        ):
            return None

        def reading(text):
            return "".join(token["hira"] for token in convert(text))

        if reading(new) == reading(source):
            return new + tail
    query = QUERY.fullmatch(source)
    if query and new.endswith(query[2]):
        noun = new[: -len(query[2])]
        # The proposed whole noun must also occur in both isolated readings.
        if (
            re.fullmatch("[一-鿿]{2,4}", noun)
            and len(convert(noun)) == 1
            and len(isolated) == 2
            and all(isinstance(s, str) and PUNCT.sub("", s) == new for s in isolated)
        ):
            return new + tail
    return None
