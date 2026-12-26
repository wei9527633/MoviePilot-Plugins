"""Additional translations with uncertain participants omitted. No name dictionary."""

from translate import build, key, server, CACHE, Path, os, json
import re


def neutral_source(x):
    s = x["new"]
    if x["method"] == "译文跨句重复":
        # The name observed in different windows disagrees. Use a pronoun only
        # when the addressee is a third party explicitly marked with さんに.
        p = re.match("^([ぁ-んァ-ヶー一-龥]{2,7})さんに(.+てもら.+)", s)
        mentions = {
            m[1]
            for t in x["sound"].values()
            for m in re.finditer(r"([ぁ-んァ-ヶー一-龥]{2,6})さんに", t)
        }
        if p and len(mentions) >= 2:
            return "あの人に" + p[2]
    return ""


def run():
    j, c, names, rows = build()
    dest = CACHE / "译文.json"
    results = json.loads(dest.read_text())
    src = [neutral_source(x) for x in rows if "new" in x and neutral_source(x)]
    if not src:
        return
    path = os.getenv("SAKURA_MODEL") or next(
        (Path.home() / "SakuraLLM/models").glob("Sakura*.gguf")
    )
    with server(path) as ask:
        for s in src:
            t = ask(
                "将下面的日文文本翻译成中文：\n" + s,
                "你是专业日译中翻译模型，保持说话对象和人称，不能确定性别时用中性称谓。只输出一行中文字幕。",
                limit=100,
            )
            results[key("neutral:" + s)] = t
    temp = dest.with_suffix(".tmp")
    temp.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    temp.replace(dest)


if __name__ == "__main__":
    run()
