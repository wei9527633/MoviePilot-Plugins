"""Read machine-only text and decode disputed Japanese locally. No review or reference paths."""

import json, os, hashlib, wave, sys
from pathlib import Path
from difflib import SequenceMatcher
from collections import Counter, defaultdict
from functools import lru_cache
import re
import numpy as np
from io_srt import read
from textbase import kana, Index, lexicon, REPEAT, family
from terms import conflicts

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("REVIEW_OUT", HERE.parent)).resolve()
CACHE = OUT / "机器证据"
WORKER = Path(
    os.environ.get("SUB_ENSEMBLE_DIR", Path.home() / "SakuraLLM/sub_worker/ensemble-v1")
)


def files():
    if len(sys.argv) > 1 and sys.argv[1].endswith(".json"):
        config = Path(sys.argv[1]).resolve()
        return {n: config.parent / p for n, p in json.loads(config.read_text()).items()}
    raise ValueError("review input manifest required")


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def data():
    inputs = files()
    j, c = read(inputs["ja"]), read(inputs["chs"])
    tr = {
        k.replace("QwenJP", "Qwen:ja"): read(p)
        for k, p in inputs.items()
        if k not in ("ja", "chs", "audio")
    }
    return inputs, j, c, tr


@lru_cache(50000)
def match(u, v):
    if not u or not v:
        return 0
    if u == v:
        return 1
    if len(u) >= 4 and u in v:
        return 0.95
    return SequenceMatcher(None, u, v, autojunk=False).ratio()


words_re = re.compile("[一-龥々]{2,7}|[ァ-ヶー]{3,14}")


def detect(j, c, tr):
    visible = {(x.a, x.b): x.text for x in c}
    raw = Index(tr)
    words, names = lexicon(tr)
    hints = defaultdict(set)
    asrows = lambda lines: [(x.a, x.b, x.text) for x in lines]
    for a, b, x, w, other, t, s in conflicts(
        asrows(j), {n: asrows(l) for n, l in tr.items()}, kana
    ):
        hints[a].add(w)
    out = []
    # Adjacent ASR rows are allowed to cover a single utterance.
    for i, x in enumerate(j):
        zh = visible.get((x.a, x.b))
        if not zh:
            continue
        opts = defaultdict(list)
        for n, y in raw.near(x, 160):
            if min(x.b, y.b) - max(x.a, y.a) >= min(220, (x.b - x.a) * 0.28):
                opts[n].append(y)
        opts = {n: sorted(rows) for n, rows in opts.items()}
        groups = defaultdict(set)
        support = set()
        alts = {}
        for n, rows in opts.items():
            alts[n] = " ".join(z.text for z in rows)
            for y in rows:
                if match(x.sound, y.sound) >= 0.78:
                    support.add(family(n))
                if len(y.sound) >= 4:
                    groups[y.sound].add(family(n))
            if match(x.sound, kana(alts[n])) >= 0.78:
                support.add(family(n))
        flags = []
        if hints[x.a]:
            flags.append("词形冲突")
        if any(
            n not in x.text and any(kana(n) in kana(t) for t in alts.values())
            for n in names
        ):
            flags.append("称呼")
        if any(len(v) >= 2 and match(x.sound, k) < 0.77 for k, v in groups.items()):
            flags.append("跨路分歧")
        if (
            re.search(r"[一-龥]{2,}", x.text)
            and not re.search("[ぁ-んァ-ヶ]", x.text)
            and x.text.strip("。！？") not in words
        ):
            flags.append("纯汉字")
        if not support and len(x.sound) >= 3:
            flags.append("缺支持")
        if (
            len(support) <= 1
            and len(opts) >= 3
            and len(x.sound) >= 4
            and not REPEAT.search(x.sound)
        ):
            if any(
                kana(w) not in x.sound
                for w in sum((words_re.findall(t) for t in alts.values()), [])
                if len(kana(w)) >= 4
            ):
                flags.append("内容词分歧")
        if len(support) <= 1 and re.search(
            "僕|俺|あいつ|君|さん|ない|だめ|やめ|くれ|ほしい|欲しい", x.text
        ):
            flags.append("人物与意图")
        if len(support) <= 1 and (
            re.search("他|她|他们|她们|我.*你|你.*我", zh)
            or re.search("(..+)\\1{2}", zh)
        ):
            flags.append("译文复查")
        canon = [(family(k), kana(t)) for k, t in alts.items() if kana(t) != x.sound]
        for a, (n, u) in enumerate(canon):
            for m, v in canon[:a]:
                if m == n:
                    continue
                block = SequenceMatcher(None, u, v, autojunk=False).find_longest_match()
                shared = u[block.a : block.a + block.size]
                if (
                    len(shared) >= 6
                    and shared not in x.sound
                    and match(shared, x.sound) < 0.85
                    and not REPEAT.search(shared)
                ):
                    flags.append("多路共词")
        if len(support) <= 1 and len(x.sound) <= 8 and 3 <= len(x.sound) and support:
            if (
                re.search("[ぁ-ん]{3,}", x.text)
                and not re.search(r"やめて|だめ|ない|いや", x.sound)
                and len(opts) >= 2
            ):
                flags.append("短句复听")
        if (
            not flags
            and i + 1 < len(j)
            and 3 <= len(x.sound)
            and j[i + 1].a - x.b < 4000
            and j[i + 1].sound.startswith(x.sound)
            and j[i + 1].sound != x.sound
        ):
            flags.append("紧邻复述")
        if (
            not flags
            and re.search(
                "ない|なく|ません|なかった|やめて|止めて|嫌だ|だめ|ダメ", x.text
            )
            and not re.search(
                "不|没|别|无|勿|甭|未|哪能|哪有|难以|无法|住手|停下|够了|算了", zh
            )
        ):
            flags.append("中文否定风险")
        if (
            not flags
            and re.search("我.*你|你.*我|他们|她们|她|(?<!其)他(?!人)", zh)
            and not re.search("君|あなた|お前|彼|僕|私|俺", x.text)
        ):
            flags.append("中文对象风险")
        if not flags:
            continue
        flags = sorted(set(flags))
        around = [
            z.text
            for z in j[max(i - 4, 0) : i + 5]
            if z != x and max(x.a, z.a) - min(x.b, z.b) < 15500
        ]
        out.append(
            dict(
                i=i,
                a=x.a,
                b=x.b,
                jp=x.text,
                zh=zh,
                hints=sorted(hints[x.a]),
                why=flags,
                alts=alts,
                ctx=around,
                votes=sorted(support),
            )
        )
    return out, names


def cache_run(inputs, items):
    CACHE.mkdir(exist_ok=True)
    manifest = {n: [p.name, digest(p)] for n, p in inputs.items()}
    (CACHE / "输入.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    from local_asr import decode, compress, recognizers

    r, s = recognizers(WORKER)
    with wave.open(str(inputs["audio"])) as f:
        assert f.getparams()[:3] == (1, 2, 16000)
        duration = int(f.getnframes() / 16)

        def segment(a, b):
            f.setpos(a * 16)
            return (
                np.frombuffer(f.readframes((b - a) * 16), dtype="<i2").astype("f")
                / 32768
            )

        count = 0
        for index, row in enumerate(items):
            a, b = row["a"], row["b"]
            key = hashlib.sha256(
                f"rs2|{manifest['audio'][1]}|{a}|{b}".encode()
            ).hexdigest()
            cache = CACHE / (key + ".json")
            if cache.exists():
                try:
                    row["sound"] = json.loads(cache.read_text())
                    continue
                except (OSError, ValueError):
                    pass
            evidence = {}
            for label, left, right in [
                ("短窗", max(0, a - 420), min(duration, b + 420)),
                ("长窗", max(0, a - 4100), min(duration, b + 4100)),
            ]:
                sample = segment(left, right)
                for m, model in [("Reazon", r), ("Sense", s)]:
                    obs = decode(model, left, sample)
                    evidence[label + m] = obs[1].strip()
                    if label == "长窗":
                        evidence["定位" + m] = "".join(
                            c for t, c in obs[2] if a - 240 <= t <= b + 170
                        ).replace("▁", "")
                    if label == "短窗":
                        evidence["增益" + m] = decode(model, left, compress(sample))[
                            1
                        ].strip()
            temp = cache.with_suffix(".tmp")
            temp.write_text(json.dumps(evidence, ensure_ascii=False))
            temp.replace(cache)
            row["sound"] = evidence
            count += 1
            if not index % 20:
                print(index + 1, "/", len(items), flush=True)
        print("new windows", count, flush=True)


if __name__ == "__main__":
    paths, j, c, tr = data()
    items, names = detect(j, c, tr)
    print(
        len(items), len(names), Counter(w for x in items for w in x["why"]), flush=True
    )
    cache_run(paths, items)
    (CACHE / "复听.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
