"""Optional offline review after Japanese quiet-mode translation (stdlib only)."""

import csv
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

import jp_ensemble as ensemble

HERE = Path(__file__).resolve().parent
CODE = HERE / "review"
DIALOGUE_REVIEW = True
ASSETS = ensemble.ROOT / "review"
STEPS = (
    ("prepare", "多窗复听"),
    ("decide", "按语境检查疑点"),
    ("acoustic", "比对假名和音素"),
    ("translate", "候选复译"),
    ("context_pass", "核对相邻对白"),
    ("constrained", "核对说话对象"),
    ("apply_review", "检查否定、人称与时间轴"),
)


def assets():
    home = Path.home() / "SakuraLLM"
    return {
        "REVIEW_MODEL": Path(os.environ.get("REVIEW_MODEL") or ASSETS / "gemma.gguf"),
        "REVIEW_ACOUSTIC": Path(os.environ.get("REVIEW_ACOUSTIC") or ASSETS),
        "SAKURA_MODEL": Path(
            os.environ.get("REVIEW_SAKURA_MODEL")
            or next((home / "models").glob("Sakura*.gguf"), ASSETS / "sakura.gguf")
        ),
        "LLAMA_SERVER": Path(
            os.environ.get("LLAMA_SERVER") or home / "bin/llama-server"
        ),
    }


def ready():
    try:
        paths = assets()
        directory = paths.pop("REVIEW_ACOUSTIC")
        files = [*paths.values(), *(CODE / (stage + ".py") for stage, _ in STEPS)]
        files.extend(
            directory / f
            for f in ("kana.onnx", "vocab.json", "ph_model_q4.onnx", "ph_vocab.json")
        )
        return (
            ensemble.quiet_ready()
            and os.access(paths["LLAMA_SERVER"], os.X_OK)
            and all(p.is_file() and p.stat().st_size for p in files)
            and any(
                (root / "pyopenjtalk/__init__.py").is_file()
                for root in [
                    ASSETS / "lib",
                    *(ensemble.ROOT / "env/lib").glob("python*/site-packages"),
                ]
            )
        )
    except (ValueError, OSError):
        return False


def scene_ready():
    return (
        ready()
        and all(
            (CODE / name).is_file()
            for name in (
                "scene.py",
                "scene_audio.py",
                "scene_rank.py",
                "scene_boundary.py",
                "scene_decide.py",
                "scene_verify.py",
            )
        )
        and any(
            (root / "sudachipy").is_dir()
            for root in [
                ASSETS / "lib",
                *(ensemble.ROOT / "env/lib").glob("python*/site-packages"),
            ]
        )
    )


def blocks(text):
    result = []
    for block in re.split(r"\n\s*\n", text.lstrip("\ufeff").strip()):
        number, span, content = block.split("\n", 2)
        if int(number) != len(result) + 1 or not content.strip() or "-->" in content:
            raise ValueError("invalid review output")
        result.append((span, content.strip()))
    return result


def check_pair(original, candidate):
    a, b = blocks(original), blocks(candidate)
    if [t for t, _ in a] != [t for t, _ in b]:
        raise ValueError("review timing changed")
    return sum(x != y for x, y in zip(a, b))


def _clock(ms):
    return (
        f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    )


def _span(span):
    def parse(t):
        h, m, s, ms = map(int, re.split("[:,]", t))
        return ((h * 60 + m) * 60 + s) * 1000 + ms

    a, b = map(parse, span.split(" --> "))
    if a < 0 or a >= b:
        raise ValueError("invalid review span")
    return a, b


def apply_scene(jp, zh, edits):
    """Replay explicitly authorized ranges on both tracks, including hidden Japanese cues."""
    if not edits:
        return jp, zh
    tracks = [[(*_span(t), v) for t, v in blocks(text)] for text in (jp, zh)]
    ja, cn = tracks
    positions = {(a, b): i for i, (a, b, _) in enumerate(ja)}
    starts = [positions[x[:2]] for x in cn]
    if starts != sorted(set(starts)):
        raise ValueError("unaligned input")
    end = len(cn)
    for e in sorted(edits, key=lambda e: e["i"], reverse=True):
        i, k = e["i"], e["k"]
        if not 0 <= i <= k < end or k - i > 1 or starts[k] - starts[i] != k - i:
            raise ValueError("invalid scene range")
        a, b = e["a"], e["b"]
        if (
            not 0 <= a <= cn[i][0]
            or a < cn[i][0] - 700
            or b < cn[k][1]
            or b - a > 15000
            or (k > i and cn[k][0] - cn[i][1] > 750)
        ):
            raise ValueError("unsafe scene timing")
        for track, left, right, key in [
            (ja, starts[i], starts[k], "jp"),
            (cn, i, k, "zh"),
        ]:
            value = e[key].strip()
            if not value or "-->" in value or "\n" in value or "\r" in value:
                raise ValueError("invalid scene text")
            track[left : right + 1] = [(a, b, value)]
        end = i
    result = []
    for track in tracks:
        if any(x[1] > y[0] for x, y in zip(track, track[1:])):
            raise ValueError("scene collision")
        result.append(
            "".join(
                f"{i}\n{_clock(a)} --> {_clock(b)}\n{text}\n\n"
                for i, (a, b, text) in enumerate(track, 1)
            )
        )
    return tuple(result)


def supplement(jp, zh, stats, work, config, cancel, report, env):
    result = work / "scene.json"
    label = "整段对白复听与断句检查"
    try:
        report(label)
        result.unlink(missing_ok=True)
        ensemble.run_command(
            [ensemble.BIN / "python", "-B", CODE / "scene.py", config],
            work,
            cancel,
            label,
            extra_env=env,
        )
        data = json.loads(result.read_text())
        edits = data["edits"]
        pair = apply_scene(jp, zh, edits)
        details = dict(
            checked=stats["checked"] + data["checked"],
            changed=stats["changed"] + len(edits),
            held=stats["held"] + data["held"],
            scene="done",
            scene_checked=data["checked"],
            scene_changed=len(edits),
            merged=sum(e["k"] - e["i"] for e in edits),
        )
        return pair[0], pair[1], {**stats, **details}
    except Exception as exc:
        if cancel.is_set() or str(exc) == "cancelled":
            raise RuntimeError("cancelled") from exc
        logging.getLogger(__name__).warning(
            "Scene review skipped, keeping first pass (%s)", type(exc).__name__
        )
        return jp, zh, dict(stats, scene="fallback")


def run(audio, jp, zh, folder, cancel, report, parse, render):
    start = time.monotonic()
    folder = Path(folder).resolve()
    work = folder / "review-v1"
    work.mkdir(exist_ok=True, mode=0o700)
    wj = json.loads((folder / "whisperjav.json").read_text())
    original = json.loads((folder / "original.json").read_text())
    # Q.json covers only gaps. Obtain a full-length general Qwen track for voting.
    general = work / "Qwen.srt"
    if not general.is_file():
        report("通用 Qwen 全片候选")
        with tempfile.TemporaryDirectory(dir=work) as temp:
            rows = ensemble.whisperjav(
                Path(audio).resolve(), "qwen", Path(temp), cancel, parse
            )["merged"]
        tmp = general.with_suffix(".tmp")
        tmp.write_text(render(rows, "jp", 0), encoding="utf-8")
        tmp.replace(general)
    paths = {"audio": str(Path(audio).resolve()), "Qwen": general.name}
    for k, text in (
        ("ja", jp),
        ("chs", zh),
        ("QwenJP", render(wj["B"], "jp", 0)),
        ("MOSS", render(wj["C"], "jp", 0)),
        ("Whisper", render(original, "jp", 0)),
    ):
        paths[k] = k + ".srt"
        (work / paths[k]).write_text(text, encoding="utf-8")
    config = work / "inputs.json"
    config.write_text(json.dumps(paths), encoding="utf-8")
    env = {k: str(p.resolve()) for k, p in assets().items()}
    env.update(
        REVIEW_OUT=str(work), PYTHONPATH=str(ASSETS / "lib"), PYTHONNOUSERSITE="1"
    )
    for stage, label in STEPS:
        report(label)
        ensemble.run_command(
            [ensemble.BIN / "python", "-B", CODE / (stage + ".py"), config],
            work,
            cancel,
            label,
            extra_env=env,
        )
        if stage == "prepare" and not json.loads(
            (work / "机器证据/复听.json").read_text()
        ):
            # Even when the first pass found nothing, check adjacent replies.
            for lang, text in (("ja", jp), ("chs", zh)):
                (work / ("自动复核候选." + lang + ".srt")).write_text(
                    text, encoding="utf-8-sig"
                )
            stats = dict(state="done", checked=0, changed=0, held=0)
            break
    else:
        newjp, newzh = [
            (work / ("自动复核候选." + lang + ".srt")).read_text(encoding="utf-8-sig")
            for lang in ("ja", "chs")
        ]
        check_pair(jp, newjp)
        changed = check_pair(zh, newzh)

        def count(name):
            with (work / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
                return sum(1 for _ in csv.DictReader(f))

        if count("自动改动") != changed:
            raise ValueError("review count mismatch")
        stats = dict(
            state="done",
            checked=count("疑点审计"),
            changed=changed,
            held=count("保留原句的提案"),
        )
        jp, zh = newjp, newzh
    jp, zh, stats = supplement(jp, zh, stats, work, config, cancel, report, env)
    stats["seconds"] = round(time.monotonic() - start, 1)
    return jp, zh, stats
