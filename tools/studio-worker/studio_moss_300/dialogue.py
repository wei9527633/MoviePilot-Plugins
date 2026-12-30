"""Remove standalone vocalizations before translation and collapse adjacent repeats."""
import re
import unicodedata

# Exclude うん, ううん, えっ, ん？ and other replies that can carry meaning.
BREATH = re.compile(r"(?:[あぁアァおぉオォうぅウゥ]+[っッ]*|[うウ][わワ][あぁアァ]*[っッ]*|[はハ][あぁアァ]+|[んン]{2,})")
PAUSES = re.compile(r"[\s、,，。.!！…~〜ー―—\-・]+")
MAX_GAP = 0.55
MAX_DISPLAY = 7.0


def vocalization(text):
    bare = PAUSES.sub("", unicodedata.normalize("NFKC", text))
    return bool(BREATH.fullmatch(bare))


def repeated_key(text):
    # Preserve punctuation within dialogue and question marks. Do not conflate A and B.
    return re.sub(r"[\s。.!！…]+$", "", unicodedata.normalize("NFKC", text).strip())


def acknowledgment_runs(rows):
    """Only relax the gap for long runs from one explicitly identified voice."""
    run = []
    for i, row in enumerate(rows):
        speaker = row.get("speaker")
        eligible = (speaker and "+" not in str(speaker) and not row.get("dual_speaker")
                    and re.fullmatch(r"うん(?:うん)?[。.…]*", row["text"].strip()))
        if run and (not eligible or rows[i-1].get("speaker") != speaker
                    or not 0 <= row["start"] - rows[i-1]["end"] <= 2):
            if len(run) >= 4:
                yield from run[1:]
            run = []
        if eligible:
            run.append(i)
    if len(run) >= 4:
        yield from run[1:]


def compact(rows):
    result, removed, merged = [], [], []
    previous = None
    relaxed = set(acknowledgment_runs(rows))
    for i, row in enumerate(rows, 1):
        text = row["text"]
        if vocalization(text):
            removed.append(i)
            previous = None
            continue
        key = repeated_key(text)
        if (previous is not None and key and (i-1 in relaxed or key == repeated_key(previous["text"]))
                and key not in {"[聞き取り不明]", "久しぶり", "ありがとうございます", "お疲れ様です", "よろしくお願いします"} and not row.get("dual_speaker")
                and not previous.get("dual_speaker")
                and row.get("speaker") == previous.get("speaker")
                and 0 <= row["start"] - previous["end"] <= (2 if i-1 in relaxed else MAX_GAP)
                and row["end"] - previous["start"] <= MAX_DISPLAY):
            previous["end"] = row["end"]
            merged.append(i)
        else:
            previous = dict(row)
            result.append(previous)
    return result, removed, merged


# A translated short reply by itself is ambiguous. Require a run in BOTH
# tracks, and never treat a question, denial, or a change of voice as a loop.
_SOFT = re.compile(r"ん|うん(?:うん)?|ふ[ぅう]+|え[ぇー]*|はっ")
_FILLER = re.compile(r"[嗯唔哎诶呼哈啊呀哦噢呃ー—]+")
_PROTECTED = re.compile(
    r"ない|なく|ません|嫌|違|だめ|ダメ|まだ|やめ|待って|やだ|ううん|いいえ|"
    r"助け|逃げ|危な|痛|止め|止ま|やめろ|ください|ありがとう|ごめん|すみません|"
    r"さん|ちゃん|先生|くん|先輩|[一二三四五六七八九十百千万]|"
    r"不|没|无|别|停|等|救|跑|快|小心|危险|疼|痛|谢谢|对不起|老师|抱歉|请|喂|[零〇两]"
)


def _loop_key(row):
    if row.get("dual_speaker") or "+" in str(row.get("speaker", "")):
        return None
    jp, zh = row["jp"], row["zh"]
    if any(c in jp + zh for c in "\r\n?？"):
        return None
    jp, zh = repeated_key(jp), repeated_key(zh)
    if _SOFT.fullmatch(jp) and _FILLER.fullmatch(zh):
        return ("soft", jp, zh)
    if (
        not re.fullmatch("[ぁ-ゖァ-ヺ一-鿿々ー]{1,7}", jp)
        or not re.fullmatch("[一-鿿]{1,6}", zh)
        or _PROTECTED.search(jp + zh)
    ):
        return None
    return ("word", jp, zh)


_JP_CHANT = re.compile(r"([ぁ-ゖァ-ヺ一-鿿々ー]{1,9})(?:[、,，]\1){2,}[。!！]?")
_ZH_CHANT = re.compile(r"([一-鿿]{1,7})(?:[、,，]\1){2,}([。!！]?)")


def _shorten_line(row):
    """Keep the verbatim Japanese. Only condense a whole repeated Chinese line."""
    if row.get("dual_speaker") or "+" in str(row.get("speaker", "")):
        return row
    jp, zh = row["jp"], row["zh"]
    if not _JP_CHANT.fullmatch(jp) or _PROTECTED.search(jp + zh):
        return row
    match = _ZH_CHANT.fullmatch(zh)
    if not match:
        return row
    return dict(row, zh=match[1] + match[2])


def compact_bilingual(rows):
    """Thin dense runs for display only, leaving source checkpoints intact."""
    rows = [_shorten_line(row) for row in rows]
    out = []
    i = 0
    while i < len(rows):
        first = rows[i]
        key = _loop_key(first)
        if not key:
            out.append(first)
            i += 1
            continue
        soft = key[0] == "soft"
        # Pauses between breaths are often much longer than between words.
        gap = 9 if soft else 3
        end = i + 1
        while end < len(rows):
            row = rows[end]
            if (
                not 0 <= row["start"] - rows[end - 1]["end"] <= gap
                or row.get("speaker") != first.get("speaker")
                or _loop_key(row) != key
            ):
                break
            end += 1
        if soft and end - i == 2 and key[1] in ("えぇ", "ふぅ"):
            out.append(first)
        elif end - i < (3 if soft else 4):
            out.extend(rows[i:end])
        elif soft:
            # Keep an actual acknowledgment or the first response to a question.
            after_question = (
                i > 0
                and first["start"] - rows[i - 1]["end"] <= 4
                and re.search(r"[?？]", rows[i - 1]["jp"] + rows[i - 1]["zh"])
            )
            if after_question or key[1].startswith("うん") or key[1] in ("え", "えー"):
                out.append(first)
        else:
            # One appearance per burst. Never stretch a cue across an entire
            # chant or into a silence, even when it lasts several minutes.
            until = first["end"]
            for repeat in rows[i + 1 : end]:
                if (
                    repeat["start"] >= first["start"] + 4
                    or repeat["start"] - until > 1.25
                ):
                    break
                until = min(first["start"] + 4, repeat["end"])
            out.append(dict(first, end=max(first["end"], until)))
        i = end
    # Never turn a nonempty project into an invalid empty SRT.
    return out or rows[:1]
