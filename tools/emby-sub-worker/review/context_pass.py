"""Translate contiguous lines as a block. Strict cardinality, optional lexical constraints."""

from translate import build, key, server, CACHE, Path, os, json
import re


def sense(x, j):
    # Common Japanese homographs. Require scene evidence plus a nearby collocation.
    nearby = "".join(y.text for y in j if abs(y.a - x["a"]) < 90000)
    if (
        re.search("着(たら|ても|たい|てみ)", x["new"])
        and re.search(
            "制服|衣装|シャツ|エプロン|試着|フィッティング|洋服|ドレス|着替", nearby
        )
        and re.search("似合|可愛|かわいい", nearby)
    ):
        return "着る"
    # Short excerpts can start after the order. Require independent clues
    # (ingredients, dishes, or service) and exclude competing clothing cues.
    food_clues = set(
        re.findall(
            "ケーキ|パン|トッピング|バター|蜂蜜|ミルク|砂糖|サラダ|スープ|珈琲|コーヒー|デザート|チーズ|アイス|ドリンク|ランチ|ディナー",
            nearby,
        )
    )
    if (
        "フード" in x["new"]
        and (
            re.search("注文|レストラン|メニュー|料理|食事", nearby)
            or len(food_clues) >= 2
        )
        and not re.search(
            "パーカー|コート|ジャケット|帽子|かぶる|被る|マスク|防護", nearby
        )
    ):
        return "food"
    return ""


def block(x, j, names):
    i = x["i"]
    src = x["new"]
    if sense(x, j) == "food":
        src = src.replace("フード", "食事メニュー")
    if sense(x, j) == "着る":
        # In translation only, make the implicit object explicit to distinguish 着る from 着く.
        src = re.sub("着(?=たら|ても|たい|てみ)", "服を着", src)
        for n in names:
            src = src.replace(n + "服を", n + "が服を")
    before = [
        y.text
        for y in j[max(0, i - 1) : i]
        if x["a"] - y.b < 6000 and not y.text.startswith("[")
    ]
    after = [
        y.text
        for y in j[i + 1 : i + 2]
        if y.a - x["b"] < 6000 and not y.text.startswith("[")
    ]
    parts = before + [src] + after
    return "将下面的日文文本翻译成中文：\n" + "\n".join(parts), len(parts), len(before)


def block_answer(text, size, idx):
    lines = text.strip().splitlines()
    if len(lines) != size or not all(l.strip() for l in lines):
        return ""
    return lines[idx].strip()


def run():
    j, c, names, rows = build()
    path = os.getenv("SAKURA_MODEL") or next(
        (Path.home() / "SakuraLLM/models").glob("Sakura*.gguf")
    )
    dest = CACHE / "译文.json"
    results = json.loads(dest.read_text())
    if not any("new" in x for x in rows):
        return
    with server(path) as ask:
        for x in rows:
            if "new" not in x:
                continue
            q, n, i = block(x, j, names)
            if n == 1 and not sense(x, j):
                continue
            k = key("block:" + q)
            results[k] = ask(
                q,
                "你是专业日译中字幕翻译模型。将日文口语翻译成自然的简体中文，保持行数相同，每行一条对应译文。",
                limit=140,
            )
            temp = dest.with_suffix(".tmp")
            temp.write_text(json.dumps(results, ensure_ascii=False, indent=1))
            temp.replace(dest)


if __name__ == "__main__":
    run()
