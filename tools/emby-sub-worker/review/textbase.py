"""Local, text-only second pass. All times in milliseconds. No reference file."""

import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import pykakasi

converter = pykakasi.kakasi()


@lru_cache(32768)
def kana(text):
    return "".join(
        c for part in converter.convert(text) for c in part["hira"] if "ぁ" <= c <= "ん"
    )


@dataclass(frozen=True, order=True)
class Cue:
    a: int
    b: int
    text: str

    @property
    def sound(self):
        return kana(self.text)


@dataclass(frozen=True)
class Edit:
    old: Cue
    new: str
    reason: str
    proof: str
    term: str = ""


class Index:
    def __init__(self, tracks):
        self.data = defaultdict(list)
        for name, track in tracks.items():
            for x in track:
                for sec in range(x.a // 1000, (x.b - 1) // 1000 + 1):
                    self.data[sec].append((name, x))

    def near(self, x, margin=0):
        return list(
            dict.fromkeys(
                (name, y)
                for sec in range((x.a - margin) // 1000, (x.b + margin) // 1000 + 1)
                for name, y in self.data[sec]
                if min(x.b, y.b) + margin > max(x.a, y.a)
            )
        )


def family(name):
    return name.split(":")[0]


def sources(rows):
    return {family(n) for n, _ in rows}


def evidence(rows):
    return " | ".join(f"{name}@{x.a} {x.text}" for name, x in rows)


def spaced(rows):
    times = sorted({x.a for _, x in rows})
    return len(times) > 1 and times[-1] - times[0] >= 8000


HAN = re.compile("[一-龥々]{2,6}")
KATA = re.compile("[ァ-ヶー]{3,12}")
CRITICAL = re.compile(
    "ません|ない|なく|なかった|だめ|いや|やめ|ちがう|ください|ほしい|てくれ|せんせい|せんぱい|おれ|ぼく|わたし|おまえ"
)
REPEAT = re.compile(r"(.{1,10})\1{2,}")
CREDIT = re.compile("作詞|作曲|編曲|歌詞|字幕制作")


def lexicon(tracks):
    tokens, forms = defaultdict(list), defaultdict(list)
    for name, lines in tracks.items():
        for x in lines:
            for word in HAN.findall(x.text):
                if len(kana(word)) >= 3:
                    tokens[word].append((name, x))
            for word in KATA.findall(x.text):
                forms[kana(word)].append((name, x))
    words = {w: v for w, v in tokens.items() if spaced(v)}
    # Spelling normalization requires repeated kanji AND repeated katakana readings.
    names = {
        w
        for w, v in words.items()
        if len(kana(w)) >= 4
        and len(sources(v)) >= 2
        and spaced(forms[kana(w)])
        and len(sources(forms[kana(w)])) >= 2
    }
    return words, sorted(names)
