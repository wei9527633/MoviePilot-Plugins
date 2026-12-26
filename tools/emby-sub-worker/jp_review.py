"""Optional offline review after Japanese quiet-mode translation (stdlib only)."""

import csv
import json
import os
from pathlib import Path
import re
import tempfile
import time

import jp_ensemble as ensemble

HERE = Path(__file__).resolve().parent
CODE = HERE / "review"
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


def check_pair(original, candidate):
    def blocks(text):
        result = []
        for block in re.split(r"\n\s*\n", text.lstrip("\ufeff").strip()):
            number, span, content = block.split("\n", 2)
            if (
                int(number) != len(result) + 1
                or not content.strip()
                or "-->" in content
            ):
                raise ValueError("invalid review output")
            result.append((span, content.strip()))
        return result

    a, b = blocks(original), blocks(candidate)
    if [t for t, _ in a] != [t for t, _ in b]:
        raise ValueError("review timing changed")
    return sum(x != y for x, y in zip(a, b))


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
            return (
                jp,
                zh,
                {
                    "state": "done",
                    "checked": 0,
                    "changed": 0,
                    "held": 0,
                    "seconds": round(time.monotonic() - start, 1),
                },
            )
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
    return (
        newjp,
        newzh,
        dict(
            state="done",
            checked=count("疑点审计"),
            changed=changed,
            held=count("保留原句的提案"),
            seconds=round(time.monotonic() - start, 1),
        ),
    )
