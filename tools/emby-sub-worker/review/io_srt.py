"""Run the review without loading any manually corrected subtitles."""

import re
from textbase import Cue


def stamp(t):
    return f"{t // 3600000:02}:{t // 60000 % 60:02}:{t // 1000 % 60:02},{t % 1000:03}"


def read(path):
    lines = []

    def parse(t):
        h, m, s, d = map(int, re.split("[:,.]", t))
        return ((h * 60 + m) * 60 + s) * 1000 + d

    if not path.read_text(encoding="utf-8-sig").strip():
        return []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        _, span, text = block.split("\n", 2)
        a, b = map(parse, span.split(" --> "))
        if a < 0 or a >= b or not text.strip():
            raise ValueError(f"字幕异常 {path} {span}")
        lines.append(Cue(a, b, text))
    return sorted(lines)


def validate(cues):
    if any(x.b > y.a for x, y in zip(cues, cues[1:])):
        raise ValueError("中文字幕重叠")
    if any(x.b <= x.a or not x.text.strip() for x in cues):
        raise ValueError("空字幕或时间错误")


def save(path, lines):
    text = "".join(
        f"{i}\n{stamp(x.a)} --> {stamp(x.b)}\n{x.text}\n\n"
        for i, x in enumerate(lines, 1)
    )
    path.write_text(text, encoding="utf-8-sig")
    if read(path) != lines:
        raise ValueError("写出后复读不一致")
