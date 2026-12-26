"""Supplement the first review with bounded dialogue and boundary checks."""

import json
import os
import re
import wave

import scene_verify as verify
from io_srt import read, validate
from model import server
from prepare import CACHE, OUT, files
from scene_audio import Alignment, Evidence
from scene_boundary import boundaries
from scene_decide import decide, proposals, protected, render, sim
from scene_rank import audit, select
from textbase import Index, kana, lexicon


def translation(p, alerts, j, zh):
    i = p["i"] - 1
    a, b = p["translations"]
    if any(
        not t
        or "-->" in t
        or len(t) > max(10, len(kana(p["new"])) * 2 + 3)
        or re.search(
            r"[\n\r|<>ぁ-んァ-ヶ]|上句|下句|前文|后文|翻译|译文|参考|→|[A-Za-z]{3}", t
        )
        for t in (a, b)
    ):
        return "", "译文异常"
    if p["action"] in (
        "核对被动句施受",
        "还原间接询问",
        "省略无依据的第三人称",
        "话题与问句重断",
        "口吃重复与异词",
    ):
        return verify.contextual_translation(p, zh[i].text)
    if p["action"] in ("问句合并", "短句扩窗", "话题存疑"):
        if p["action"] != "短句扩窗" and sim(a, b) < 0.7:
            return "", "译文分歧"
        if re.search("她|(?<!其)他|我们|你们|不行|没法|不要|住手", b) or (
            "？" in p["new"] and not b.endswith(("?", "？"))
        ):
            return "", "人称或语气未确定"
        return b, p["action"]
    return decide(p, alerts[i], j, zh)


def run():
    src = files()
    jp, zh = [read(OUT / f"自动复核候选.{lang}.srt") for lang in ("ja", "chs")]
    validate(jp)
    validate(zh)
    spans = {(x.a, x.b): x for x in jp}
    j = [spans[x.a, x.b] for x in zh]
    tracks = {n: read(src[n]) for n in ("MOSS", "Qwen", "QwenJP", "Whisper")}
    idx = Index(tracks)
    prior = {r["a"]: r["sound"] for r in json.loads((CACHE / "复听.json").read_text())}
    names = lexicon(tracks)[1]
    checked = set()
    with wave.open(str(src["audio"])) as w:
        ev = Evidence(w)
        alerts = audit(j, zh, idx, ev.compare(j, idx))
        ids = select(j, alerts, prior)
        duration = w.getnframes() // 16
        requests = {
            i: [
                (max(0, j[i].a - left), min(duration, j[i].b + right))
                for left, right in ((180, 260), (550, 630), (1600, 1350))
            ]
            for i in ids
            if j[i].a < duration
        }
        checked.update(requests)
        readings = ev.listen(requests)
        # A single frame can change a weak sentence ending. Retry only a
        # plausible split, keeping the same two independent recognizers.
        retry = {}
        for i in requests:
            end = j[i].b + 1370
            if (
                i + 1 < len(j)
                and j[i + 1].a - j[i].b <= 650
                and end <= duration
                and re.search("[がをとにで]$", j[i].text.rstrip("…。"))
            ) and any(
                y.b > j[i + 1].a + 200
                for n, y in idx.near(j[i])
                if n.startswith("Qwen")
            ):
                retry[i] = [(max(0, j[i].a - 1600), end)]
        for i, extra_readings in ev.listen(retry).items():
            for family, texts in extra_readings.items():
                readings[i][family].extend(texts)
        local = list(proposals(j, idx, readings, alerts))
        extra = list(boundaries(j, idx, jp, prior, names, ev, checked))
        review = verify.review_more(j, zh, idx, prior, readings, ev, checked)
        plans = (
            extra
            + local
            + list(verify.cross_questions(j, idx, jp, ev, checked))
            + list(verify.extend(j, zh, idx, review))
            + list(verify.term_checks(j, idx, review, ev, checked))
        )
        align = Alignment(ev)
        unique = {}
        for p in plans:
            key = p["i"], p["k"], p["new"]
            if key in unique:
                continue
            unique[key] = p
            p["hold"] = verify.acoustic_guard(p, j, align)
        plans = list(unique.values())
        verify.guard_conflicts(plans)
        del align
    del ev
    edits = []
    held = 0
    taken = set()

    if any(not p["hold"] for p in plans):
        with server(os.environ["SAKURA_MODEL"]) as ask:
            for p in plans:
                i = p["i"] - 1
                k = p["k"] - 1
                a, b = p.get("a", j[i].a), p.get("b", j[k].b)
                old = "".join(t.text for t in j[i : k + 1])
                if (
                    p["hold"]
                    or protected(old, p["new"])
                    or any(n in old and n not in p["new"] for n in names)
                    or any(t.a < b and a < t.b and t not in j[i : k + 1] for t in jp)
                    or any(a < e["b"] and b > e["a"] for e in edits)
                    or taken.intersection(range(i, k + 1))
                    or b - a > 15000
                ):
                    p["hold"] = p["hold"] or "人称、意图或时间冲突"
                    held += 1
                    continue
                p["translations"] = render(ask, p, j, zh)
                text, reason = translation(p, alerts, j, zh)
                p["hold"] = (
                    verify.language_guard(
                        p, "".join(y.text for y in zh[i : k + 1]), text
                    )
                    if text
                    else reason
                )
                if p["hold"] or (k == i and text == zh[i].text):
                    p["hold"] = p["hold"] or "译文未变"
                    held += 1
                    continue
                taken.update(range(i, k + 1))
                edits.append(
                    {
                        "i": i,
                        "k": k,
                        "a": a,
                        "b": b,
                        "jp": p["new"],
                        "zh": text,
                        "reason": reason,
                    }
                )
    else:
        held = len(plans)
    journal = CACHE / "对白复核.json"
    journal.with_suffix(".tmp").write_text(
        json.dumps(
            {
                "rows": review,
                "checked": sorted(
                    i + 1 for i, x in enumerate(j) if x.a in prior or i in checked
                ),
                "plans": plans,
            },
            ensure_ascii=False,
        )
    )
    journal.with_suffix(".tmp").replace(journal)
    result = {
        "edits": edits,
        "held": held,
        "checked": sum(j[i].a not in prior for i in checked),
    }
    tmp = OUT / "scene.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False))
    tmp.replace(OUT / "scene.json")


if __name__ == "__main__":
    run()
