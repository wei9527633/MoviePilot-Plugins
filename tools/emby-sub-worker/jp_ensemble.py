"""Local WhisperJAV and Japanese multi-pass orchestration (stdlib only)."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("SUB_ENSEMBLE_DIR") or HERE / "ensemble-v1").resolve()
BIN = ROOT / "env/bin"
FIRE = ROOT / "hf/hub/models--FireRedTeam--FireRedVAD/snapshots/7990aaccc6b7aec1e527743bd30201f2c4a03b8c"
MODES = ("qwen", "dual", "moss", "gap", "triple", "quad", "quiet")
WITH_WHISPER = ("gap", "triple", "quad", "quiet")


def quiet_ready():
    files = [HERE / "jp_quiet.py", ROOT / "sense/model.int8.onnx", ROOT / "sense/tokens.txt"]
    return all(p.is_file() and p.stat().st_size for p in files)


def ready():
    try:
        files = [BIN / name for name in ("python", "whisperjav", "ffmpeg", "ffprobe")]
        files.extend([HERE / "ensemble_runner.py", HERE / "jp_fusion.py"])
        for repo, rev, name, _ in json.loads((HERE / "ensemble_models.json").read_text()):
            folder = ROOT / "hf/hub" / ("models--" + repo.replace("/", "--")) / "snapshots" / rev
            files.append((ROOT / "rz" if repo.startswith("reazon-") else folder) / name)
        return all(p.is_file() and p.stat().st_size for p in files)
    except (OSError, ValueError):
        return False


def run_command(cmd, cwd, event, label, timeout=12 * 3600, extra_env=None):
    env = dict(os.environ, SUB_ENSEMBLE_DIR=str(ROOT), HF_HOME=str(ROOT / "hf"),
               HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", WHISPERJAV_DISABLE_UPDATE_CHECK="1",
               WHISPERJAV_FIREREDVAD_MODEL_DIR=str(FIRE), OMP_NUM_THREADS="4",
               PYTORCH_ENABLE_MPS_FALLBACK="1", PYTHONUNBUFFERED="1",
               PATH=str(BIN) + os.pathsep + os.environ.get("PATH", ""))
    env.update(extra_env or {})
    log = cwd / "stage.log"
    deadline = time.monotonic() + timeout
    if event.is_set():
        raise RuntimeError("cancelled")
    with log.open("wb") as f:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, start_new_session=True,
                                stdout=f, stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                if event.wait(.5):
                    raise RuntimeError("cancelled")
                with log.open("rb") as stream:
                    stream.seek(max(0, log.stat().st_size - 1024))
                    if b"kIOGPUCommandBufferCallbackErrorOutOfMemory" in stream.read():
                        raise RuntimeError(f"{label} GPU 内存不足，请关闭其他大模型后重试")
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"{label} 超时")
            if proc.returncode:
                with log.open("rb") as stream:
                    stream.seek(max(0, log.stat().st_size - 500))
                    tail = stream.read().decode(errors="replace").strip()
                raise RuntimeError(f"{label} 失败 ({proc.returncode}) {tail}")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                except ProcessLookupError:
                    pass


def whisperjav(audio, mode, work, cancel, parse):
    out, tmp = work / "out", work / "wj"
    out.mkdir()
    tmp.mkdir()
    single = mode == "qwen"
    cmd = [BIN / "whisperjav", audio, "--ensemble", "--output-dir", out,
           "--temp-dir", tmp, "--keep-temp", "--log-file", tmp / "run.log",
           "--pass1-pipeline", "qwen3-asr-crispasr", "--pass1-sensitivity", "aggressive",
           "--pass1-model", "qwen3-asr-1.7b-f16" if single else "qwen3-asr-1.7b-ja-anime-q8_0"]
    if not single:
        cmd.extend(["--pass2-pipeline", "moss-crispasr", "--pass2-sensitivity", "aggressive",
                    "--pass2-model", "moss-transcribe-diarize-0.9b-q8_0", "--merge-strategy",
                    "pass2_primary" if mode in ("moss", "quiet") else "pass1_primary"])
    run_command(cmd, work, cancel, "WhisperJAV")

    def read(pattern):
        paths = list(out.glob(pattern))
        if len(paths) != 1:
            raise RuntimeError(f"WhisperJAV 未生成唯一的 {pattern}，请检查多路安装")
        raw = paths[0].read_text(encoding="utf-8-sig")
        rows = parse(raw)
        if raw.strip() and not rows:
            raise RuntimeError(f"WhisperJAV 字幕无法解析 {pattern}")
        return rows

    if single:
        return {"merged": read("*.pass1.srt" if list(out.glob("*.pass1.srt")) else "*.srt")}
    tracks = {"B": read("*.pass1.srt"), "C": read("*.pass2.srt")}
    if mode in ("dual", "moss", "quiet"):
        tracks["merged"] = read("*.merged.whisperjav.srt")
    return tracks


def transcribe(audio, mode, normalize, whisper, whisper_path, cancel, checkpoint, report, parse, clean):
    if mode not in MODES or not ready():
        raise RuntimeError("多路听写不可用，请在 Worker 运行 install_ensemble.sh")
    if mode == "quiet" and not quiet_ready():
        raise RuntimeError("低声补漏需安装 SenseVoice 和 jp_quiet.py")
    audio = Path(audio).resolve()
    seconds = {}

    def stage(key, title, progress, fn):
        if cancel.is_set():
            raise RuntimeError("cancelled")
        report(title, progress, dict(seconds))
        path = checkpoint / (key + ".json") if checkpoint else None
        if path and path.is_file():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                seconds[key] = 0
                return value
            except (OSError, ValueError):
                pass
        start = time.monotonic()
        result = fn()
        seconds[key] = round(time.monotonic() - start, 1)
        if cancel.is_set():
            raise RuntimeError("cancelled")
        if path:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        return result

    def runner(key, data):
        request, output = work / "in.json", work / "result.json"
        request.write_text(json.dumps(data), encoding="utf-8")
        output.unlink(missing_ok=True)
        cmd = [sys.executable if key == "W" else BIN / "python", HERE / "ensemble_runner.py",
               key, audio, request, output]
        if key == "W":
            cmd.append(whisper_path)
        run_command(cmd, work, cancel, key)
        return json.loads(output.read_text(encoding="utf-8"))

    def original():
        copy = work / "whisper.wav"
        if normalize:
            run_command([BIN / "ffmpeg", "-nostdin", "-loglevel", "error", "-i", audio,
                         "-af", "highpass=f=80,dynaudnorm=f=150:g=15:p=0.9", copy],
                        work, cancel, "Whisper 动态增益")
        else:
            shutil.copyfile(audio, copy)
        return whisper(str(copy))

    def filtered(rows):
        raw = []
        for row in rows:
            text = re.sub(r"<[^>]*>|\[[^\]]*\]|【[^】]*】|^S\d+[:：]", "",
                          row.get("text") or row.get("jp") or "").strip()
            if re.search("[ぁ-ヿ一-鿿]", text) and row["end"] > row["start"]:
                raw.append(dict(row, text=text))
        return clean(sorted(raw, key=lambda r: r["start"]))

    with tempfile.TemporaryDirectory(prefix="jp-", dir=audio.parent) as directory:
        work = Path(directory)
        tracks = {}
        if mode in WITH_WHISPER:
            tracks["A"] = stage("original", "Whisper 主听", 3, original)
        label = "通用 Qwen" if mode == "qwen" else "日语 Qwen + MOSS"
        wj = stage("whisperjav", label, 16 if tracks else 4,
                   lambda: whisperjav(audio, mode, work, cancel, parse))
        if mode == "quiet":
            # Keep the original MOSS merge, including short replies. Filter only the voters.
            main = wj.pop("merged")
            if not main:
                raise RuntimeError("MOSS 双路未生成底稿")
        if "merged" in wj:
            result = filtered(wj["merged"])
        else:
            tracks.update({k: filtered(v) for k, v in wj.items()})
            if mode in ("quad", "quiet"):
                tracks["D"] = stage("reazon", "ReazonSpeech 原音 5 秒滑窗", 32,
                                    lambda: runner("scan", None))
            if mode in ("triple", "quad", "quiet"):
                windows = stage("plan", "检查空档和分歧", 38, lambda: runner("plan", tracks))
                if windows:
                    for key, label, pct in (("W", "Whisper", 39), ("Q", "Qwen", 43)):
                        if key == "W" and not whisper_path:
                            continue
                        title = f"{label} 原音复听（{len(windows)} 段）"
                        rows = stage(key, title, pct, lambda: runner(key, windows))
                        tracks[key] = filtered(rows)
            fusion = "quad" if mode == "quiet" else mode
            result = stage("fusion", "按时间和日语读音交叉复核", 46, lambda: runner(fusion, tracks))
            if mode == "quiet":
                payload = {"main": main, "tracks": tracks, "quad": result}
                if checkpoint:
                    payload["checkpoint"] = str(checkpoint.resolve())
                extra = stage("quiet", "密集扫描空档、短答和困难窗口", 47,
                              lambda: runner("quiet", payload))
                result = sorted(main + extra, key=lambda r: r["start"])
        report("听写完成", 49, seconds)
        return result
