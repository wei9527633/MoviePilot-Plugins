"""Contextual translation on the loopback server with original, unedited context."""

import os, json, hashlib
from pathlib import Path
from model import server
from propose import build, CACHE

SYSTEM = "你是专业日译中字幕翻译模型，结合上下文把日文口语翻译成简明自然的简体中文。保持称谓、说话对象、否定和请求，避免擅自添加主语。只输出目标句一行译文。"


def request(x, j, names, context=True):
    i = x["i"]
    terms = "、".join(n for n in names if n in x["new"])
    body = "片中人名（保留原字）：" + terms + "\n" if terms else ""
    if context:
        before = " ".join(t.text for t in j[max(i - 4, 0) : i] if x["a"] - t.b < 18000)
        after = " ".join(t.text for t in j[i + 1 : i + 5] if t.a - x["b"] < 18000)
        body += f"前文参考（不要输出）：{before}\n后文参考（不要输出）：{after}\n"
    return body + "将下面的日文文本翻译成中文：\n" + x["new"]


def key(prompt):
    return hashlib.sha256((SYSTEM + "\n" + prompt).encode()).hexdigest()


def run():
    j, c, names, rows = build()
    path = os.getenv("SAKURA_MODEL") or next(
        (Path.home() / "SakuraLLM/models").glob("Sakura*.gguf")
    )
    dest = CACHE / "译文.json"
    results = {}
    if not any("new" in x for x in rows):
        dest.write_text("{}")
        return
    with server(path) as ask:
        for x in rows:
            if "new" not in x:
                continue
            for ctx in (True, False):
                q = request(x, j, names, ctx)
                answer = ask(q, SYSTEM, limit=120)
                results[key(q)] = answer
            temp = dest.with_suffix(".tmp")
            temp.write_text(json.dumps(results, ensure_ascii=False, indent=1))
            temp.replace(dest)


if __name__ == "__main__":
    run()
