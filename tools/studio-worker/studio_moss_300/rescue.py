"""Only decode time ranges that triggered the Japanese language guard."""
from pathlib import Path
import json
import re
import sys
import wave
import unicodedata

ROOT = Path(__file__).resolve().parent
MODEL = ROOT.parent/'ensemble-v1/hf/hub/models--cstr--qwen3-asr-1.7b-GGUF/snapshots/674df5d44b50a63e7102a18895ed20e3f91de301/qwen3-asr-1.7b-f16.gguf'
HANGUL = re.compile('[ᄀ-ᇿ㄰-㆏ꥠ-꥿가-힣ힰ-퟿ﾠ-ￜ]')
UNCLEAR = '［聞き取り不明］'

KANA = re.compile(r'[ぁ-ゖァ-ヺㇰ-ㇿ]')
HAN = re.compile(r'[㐀-䶿一-鿿豈-﫿𠀀-𲎯]')
LATIN = re.compile(r"[^\W\d_]+")
COMMON_WORDS = frozenset("yes no nope yeah hello bye thanks sorry please wait stop help why what oui non merci salut bonjour hola gracias nein danke".split())


NAME_PARTS = frozenset("de del la da di dos van von der den du le des jr sr st mr dr ms ltd inc san sama kun chan sensei senpai".split())
FUNCTION_WORDS = frozenset((
    "i you we they he she am is are was were can could will would don did do have "
    "how where when here there it that this me my your not just let go come really "
    "je tu on nous vous ça mais est pas suis peut aussi y aller c ai "
    "ich das ist nicht wir yo estoy como quiero por estou não"
).split())


def suspect(text):
    """Script guard for Japanese audio only. Do not guess the language of shared kanji."""
    text = unicodedata.normalize("NFKC", text)
    if HANGUL.search(text):
        return True
    for c in text:
        if not c.isalpha() or KANA.match(c) or HAN.match(c) or c in "々〆〇ーゝゞヽヾ":
            continue
        if not unicodedata.name(c, '').startswith('LATIN '):
            return True
    if KANA.search(text):
        return False
    if HAN.search(text):
        # Isolated Japanese nouns and names can be written entirely in kanji.
        return bool(re.search(r'我们|你们|他们|她们|这个|那个|什么|为什么|怎么|这样|对不起|可以吗|我爱你|谢谢|這個|怎麼|謝謝',text))
    # Romanized names, brand names and initials do not by themselves imply a language switch.
    # Preserve possessives, honorifics and numbered labels ("No. 1").
    if re.fullmatch(r"\s*no\.?\s*\d+[.!?]?\s*", text, re.I):
        return False
    words = LATIN.findall(re.sub(r"['’]s\b", "", text))
    if not words or all(word.isupper() for word in words):
        return False
    low = [word.casefold() for word in words]
    if len(words) == 1:
        return low[0] in COMMON_WORDS
    if all(any(c.isupper() for c in word) or word in NAME_PARTS for word in words):
        return False
    if all(len(word)==1 for word in words):
        return False
    if len(low)==2 and (low[1] in NAME_PARTS or (
            low[0] in {"ai", "don", "will"} and low[1] not in FUNCTION_WORDS | COMMON_WORDS
            and not re.search("['’?!]", text))):
        return False
    # Unknown short Latin-only text is ambiguous. Require conversational evidence.
    if any(word in COMMON_WORDS for word in low):
        return True
    if len(words) >= 2 and any(word in FUNCTION_WORDS for word in low):
        return True
    return len(words) >= 5 and sum(word.islower() for word in words)>=3


def suspect_lines(rows):
    return [i for i,row in enumerate(rows) if suspect(row["text"])]


def key(text):
    text=unicodedata.normalize('NFKC',text)
    if suspect(text) or not (KANA.search(text) or HAN.search(text)):
        return ''
    # Keep names and initials in the vote. Aさん and Bさん are different people.
    return ''.join(c for c in text if c.isalnum() or c in '々ー?')

def choose(candidates, verify):
    votes={}
    for text in candidates:
        k=key(text)
        if not k:
            continue
        if not verify or k in votes:
            return votes.get(k,text)
        votes[k]=text
    return UNCLEAR

def decode_ranges(ranges, read, duration, verify):
    results=[]
    for n,(a,b) in enumerate(ranges,1):
        print(json.dumps([f'Qwen3-ASR · 日语复听 {n}/{len(ranges)}',46+2*n//len(ranges)],ensure_ascii=False),flush=True)
        def candidates():
            used=set()
            for pad in (.18,.28,.08):
                bounds=(max(0,a-pad),min(duration,b+pad))
                if bounds not in used:
                    used.add(bounds)
                    yield read(*bounds).strip()
        results.append(choose(candidates(),verify))
    return results

if __name__=='__main__':
    import numpy as np
    from whisperjav.crispasr.engine import BindingEngine
    engine=BindingEngine(MODEL,'qwen3',True)
    engine.open()
    try:
        with wave.open(sys.argv[1],'rb') as f:
            def read(a,b):
                f.setpos(round(a*16000))
                signal=np.frombuffer(f.readframes(round((b-a)*16000)),dtype='<i2').astype('float32')/32768
                return ''.join(s.text for s in engine.transcribe(signal))
            times=json.loads(Path('ranges.json').read_text())
            answers=decode_ranges(times,read,f.getnframes()/16000,sys.argv[2]=='1')
        Path('backup.json').write_text(json.dumps(answers,ensure_ascii=False),encoding='utf-8')
    finally:
        engine.close()
