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
