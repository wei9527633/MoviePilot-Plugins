#!/bin/bash
# Optional, isolated Apple Silicon environment. The original Worker venv is untouched.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
root="${SUB_ENSEMBLE_DIR:-$PWD/ensemble-v1}"
py="$root/env/bin/python"
mkdir -p "$root"
if [[ ! -x "$py" ]]; then uv venv --python 3.13 "$root/env"; fi
uv pip install --python "$py" -r requirements-ensemble.txt
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl --retry 3 -fsSL https://codeload.github.com/meizhong986/WhisperJAV/tar.gz/refs/tags/v1.10.4 -o "$tmp/wj.tar.gz"
echo "6236faef5a674dcd1dd1a6e43ecbf4e2923d5b762aa27e91395996bffb1d0d7c  $tmp/wj.tar.gz" | shasum -a 256 -c -
tar -xzf "$tmp/wj.tar.gz" -C "$tmp"
uv pip install --no-deps --python "$py" "$tmp/WhisperJAV-1.10.4"
"$py" - "$root" <<'PY'
import hashlib
import os
import json
from pathlib import Path
import subprocess
import sys
from static_ffmpeg import run
import sherpa_onnx, pykakasi, crispasr, fireredvad, ten_vad

root = Path(sys.argv[1])
for binary in run.get_or_fetch_platform_executables_else_raise():
    dst = root/'env/bin'/Path(binary).name
    if not dst.exists():
        dst.symlink_to(binary)
manifest = json.loads(Path("ensemble_models.json").read_text())
if os.environ.get("SUB_INSTALL_QUIET", "1") == "1":
    manifest += json.loads(Path("quiet_models.json").read_text())
for repo, rev, filename, digest in manifest:
    cache = root/"hf/hub"/("models--" + repo.replace("/", "--"))
    rz = repo.startswith("reazon-")
    sense = repo.startswith("csukuangfj/sherpa-onnx-sense-voice-")
    folder = root/"sense" if sense else (root/"rz" if rz else cache/"snapshots"/rev)
    path = folder/filename
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name+".part")
    if not path.exists():
        subprocess.run(["curl", "--retry", "3", "-fsSL",
                        f"https://huggingface.co/{repo}/resolve/{rev}/{filename}?download=true",
                        "-o", str(tmp)], check=True)
    with (path if path.exists() else tmp).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise SystemExit(f"SHA256 校验失败，请移除损坏文件后重试 {path}")
    if not path.exists():
        tmp.replace(path)
    if not rz and not sense:
        (cache/"refs").mkdir(exist_ok=True)
        (cache/"refs/main").write_text(rev)
    print("OK", filename)
PY
HF_HUB_OFFLINE=1 WHISPERJAV_DISABLE_UPDATE_CHECK=1 "$root/env/bin/whisperjav" --help >/dev/null
echo "多路环境已安装到 $root"
