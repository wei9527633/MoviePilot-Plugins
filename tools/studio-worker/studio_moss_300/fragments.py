"""Bounded cross-cue checks for Japanese Studio recordings."""
from difflib import SequenceMatcher
import re
import unicodedata

LIMIT = 16
PUNCT = re.compile(r"[\s、,，。.!！?？…\-]+")
ANSWER = re.compile(r"(?:うん|ううん|はい|いいえ|いや|そう|そうです|違う|いいよ|だめ|ダメ|えっ?|ああ|何|大丈夫|わかった|ありがとう|やめて|待って|もう|ねえ|ほら|おい|うーん)")
BOUNDARY = re.compile(r"(?:[にをがのは]|って|[私僕俺]|いつ頃|あいつも|どこで|いつから|何を|何で)$")
RISK = re.compile(r"ない|なく|ません|なかっ|ぬ|違|やめ|だめ|ダメ|嫌|私|俺|僕|君|あなた|お前|あいつ|彼|さん|ちゃん(?!と)|先生|先輩|[一二三四五六七八九十百千万上下左右]")
JP = re.compile(r"[ぁ-ゖァ-ヺ一-鿿々ー]+")
END = re.compile(r"[。！？!?]")
TAIL = re.compile(r"(?:よ|な|ね|ぞ|かな|かも|と思って|思ってて|です|でした|ください)")


def core(text):
    return PUNCT.sub("", unicodedata.normalize("NFKC", text))


def safe_span(group, max_gap):
    speaker = group[0].get("speaker")
    if not speaker or "+" in str(speaker) or group[-1]["end"] - group[0]["start"] > 6.5:
        return False
    for i, row in enumerate(group):
        text = row["text"]
        if (row.get("speaker") != speaker or row.get("dual_speaker") or "\n" in text
                or not JP.fullmatch(core(text)) or not 0 <= row["start"] < row["end"]
                or (i and not 0 <= row["start"] - group[i-1]["end"] <= max_gap)
                or (i < len(group)-1 and END.search(text))):
            return False
    return True


def proposals(rows):
    """Prefer a broken repetition or short grammatical dependency over mere proximity."""
    found = []
    for i in range(len(rows)-1):
        group = rows[i:i+4]
        if len(group) == 4 and safe_span(group, 1.7):
            a,b,c,d = [core(r["text"]) for r in group]
            if (3 <= len(a) <= 6 and a == b+c and b != c and max(len(b),len(c)) <= 3
                    and min(len(b),len(c)) >= 2 and len(d) >= 3 and not ANSWER.fullmatch(a)
                    and not ANSWER.fullmatch(b) and not ANSWER.fullmatch(c)):
                found.append((0,i,4))
                continue
        pair = group[:2]
        if not safe_span(pair, .72):
            continue
        a,b = [core(r["text"]) for r in pair]
        if (len(a+b) > 26 or a == b or ANSWER.fullmatch(a) or ANSWER.fullmatch(b)
                or re.match(r"^(?:はい|うん|いや|あの|えっ|そう|あ、|でも)",pair[1]["text"])):
            continue
        if TAIL.fullmatch(b) and len(a) >= 4:
            found.append((1,i,2))
        elif BOUNDARY.search(a) and len(a) <= 6 and len(b) >= 4:
            found.append((2,i,2))
    return [(i,n) for _,i,n in sorted(found)[:LIMIT]]


def agree(group, readings):
    """Return (number of leading cues to keep, sentence) or abstain."""
    if not isinstance(readings, list) or len(readings) != 2 or not all(isinstance(t, str) and len(t) <= 96 and "\n" not in t for t in readings):
        return None
    a,b = map(core, readings)
    old = "".join(core(r["text"]) for r in group)
    if not a or not b or not JP.fullmatch(a) or not JP.fullmatch(b):
        return None
    if any(END.search(t.strip().rstrip("。？！!?")) for t in readings):
        return None
    last = group[-1]["text"]
    question = "？" if re.search("[?？]",last) else ""
    if not question and any(re.search("[?？]",t) for t in readings):
        return None
    if len(group)==4:
        first, tail = core(group[0]["text"]), core(last)
        # Two readings must independently reproduce the complete repeated word
        # and the original trailing request. Leave the first cue untouched.
        size = (len(a)-len(tail))//2
        word = a[:size]
        if (a == b == word*2 + tail and len(word)==len(first)
                and re.fullmatch("[ぁ-ゖ]+",word) and not RISK.search(first+word)
                and word[0]==first[0] and word[-1]==first[-1]
                and SequenceMatcher(None,word,first).ratio() >= .5):
            return 1, word + "、" + last
        return None
    original = "".join(r["text"] for r in group)
    head = core(group[0]["text"])
    tail = core(last)
    seam = head[-4:] + tail[:4]
    if (old in a and old in b) or (old in (a,b) and len(seam)>=6 and seam in a and seam in b):
        # Do not let the translator infer the gender of an unspecified senior.
        if "先輩" in old or "先生" in old or "さん" in tail:
            return None
        return 0, original
    if a != b or len(a)<7 or len(a)>26 or abs(len(old)-len(a))>2:
        return None
    if RISK.findall(old) != RISK.findall(a) or re.search("さん|ちゃん|先輩|君|様|氏|先生",tail+a[len(head):]):
        return None
    if (len(head) < 2 or not a.startswith(head) or not a.endswith(old[-2:])
            or SequenceMatcher(None,old,a,autojunk=False).ratio() < .8):
        return None
    return 0, readings[0].strip().rstrip("。?？!！") + question


def apply(rows, spans, answers):
    edits = {}
    used = set()
    for (i,n), readings in zip(spans, answers, strict=True):
        group = rows[i:i+n]
        if used.intersection(range(i,i+n)):
            continue
        match = agree(group, readings)
        if match is None:
            continue
        skip,text = match
        row = dict(group[skip], text=text, end=group[-1]["end"],
                   continues_into_next=group[-1].get("continues_into_next",False))
        edits[i+skip] = (i+n,row)
        used.update(range(i,i+n))
    out = []
    i = 0
    while i<len(rows):
        if i in edits:
            i,row = edits[i]
        else:
            row = rows[i]
            i += 1
        out.append(row)
    return out, len(edits)


def listen(wav, ranges, model, notify):
    import time
    import wave
    import numpy as np
    from whisperjav.crispasr.engine import BindingEngine
    results = []
    deadline = time.monotonic() + 45
    engine = BindingEngine(model, "qwen3", True, max_new_tokens=80)
    engine.open()
    try:
        with wave.open(str(wav), "rb") as stream:
            assert (stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) == (16000,1,2)
            for i,(start,end) in enumerate(ranges):
                answers = []
                bounds = set()
                if time.monotonic() < deadline:
                    notify(i+1, len(ranges))
                    for pad in (.20,.57):
                        lo = max(0,round((start-pad)*16000))
                        hi = min(stream.getnframes(),round((end+pad)*16000))
                        if time.monotonic() >= deadline or hi<=lo or (lo,hi) in bounds:
                            break
                        bounds.add((lo,hi))
                        stream.setpos(lo)
                        signal = np.frombuffer(stream.readframes(hi-lo),dtype="<i2").astype("float32")/32768
                        answers.append("".join(s.text for s in engine.transcribe(signal)).strip())
                results.append(answers)
    finally:
        engine.close()
    return results


def check(rows, wav, work, notify, stats=None):
    """Optional refinement runs in a separate process so a failed model cannot lose ASR."""
    import json
    import os
    from pathlib import Path
    import subprocess
    import sys
    import tempfile
    if __package__:
        from . import japanese
    else:
        import japanese
    convert = japanese.dictionary()
    aliases = {}
    if convert:
        try:
            aliases = japanese.film_names(rows, convert)
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            convert = None
    words = japanese.proposals(rows, aliases) if convert else []
    spans = proposals(rows)
    # Share the existing 45s Qwen budget. Never merge a word under review
    # into a neighbouring cue, even if it also looks like a fragment.
    reserved = {k for i in words for k in (i-1,i)}
    ranges = []
    anchors = {}
    for i in words:
        anchors[i] = len(ranges)
        ranges.append((rows[i-1]["start"], rows[i]["end"]))
        if japanese.QUERY.fullmatch(rows[i]["text"].strip().rstrip("。!?！？")):
            ranges.append((rows[i]["start"], rows[i]["end"]))
    spans = [(i,n) for i,n in spans if reserved.isdisjoint(range(i,i+n))][:LIMIT-len(ranges)]
    offset = len(ranges)
    ranges.extend((rows[i]["start"], rows[i+n-1]["end"]) for i,n in spans)
    if not ranges:
        return rows, 0
    notify("复听疑词与残句", 48)
    try:
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            folder = Path(tmp)
            (folder/"ranges.json").write_text(json.dumps(ranges))
            subprocess.run([sys.executable,"-I","-B",Path(__file__).resolve(),Path(wav).resolve()],
                           cwd=folder, check=True, timeout=60,
                           env=dict(os.environ, HF_HUB_OFFLINE="1", OMP_NUM_THREADS="4",
                                    WHISPERJAV_DISABLE_UPDATE_CHECK="1"))
            answers = json.loads((folder/"answers.json").read_text(encoding="utf-8"))
            if not isinstance(answers,list) or len(answers) != len(ranges):
                return rows, 0
            result = list(rows)
            changed = 0
            for i,k in anchors.items():
                isolated = answers[k+1] if k+1 < offset else ()
                text = japanese.repair(rows, i, answers[k], convert, isolated, aliases)
                if text:
                    result[i] = dict(rows[i], text=text)
                    changed += 1
            output = apply(result,spans,answers[offset:])
            if stats is not None:
                stats.update(word_checks=len(words), word_changes=changed)
            return output
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        notify("残句复听未完成，已保留原断句",48)
        return rows, 0


if __name__ == "__main__":
    import json
    from pathlib import Path
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from rescue import MODEL
    def report(i,n):
        print(json.dumps([f"Qwen3-ASR · 疑词与残句复听 {i}/{n}",48]),flush=True)
    answers = listen(sys.argv[1],json.loads(Path("ranges.json").read_text()),MODEL,report)
    Path("answers.json").write_text(json.dumps(answers,ensure_ascii=False),encoding="utf-8")
