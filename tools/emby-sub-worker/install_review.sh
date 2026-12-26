#!/bin/bash
# Provision the optional review dependencies separately from the ASR environment.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$PATH"
root="${SUB_ENSEMBLE_DIR:-$PWD/ensemble-v1}"
py="$root/env/bin/python"
dir="$root/review"
if [[ ! -x "$py" ]]; then echo '请先运行 install_ensemble.sh'; exit 1; fi
mkdir -p "$dir"
export SUB_ENSEMBLE_DIR="$root"
"$py" - <<'PY'
from pathlib import Path
import hashlib
import jp_review
paths = jp_review.assets()
models = paths.pop("REVIEW_ACOUSTIC")
for key, path in paths.items():
    if not path.is_file() or not path.stat().st_size:
        raise SystemExit(f"请配置 {key}，当前文件不可用 {path}")
for name, expected in {
    "kana.onnx":"979e87fbbcc9c333cc51addaec9c7ded03fed2513143b2962776f43882c5c98f",
    "vocab.json":"90e85bcf553a51481efbb0a649866727ad889f2e9d4073958032fd8275e304b7",
    "ph_model_q4.onnx":"0151f5bd899a86aab0d34c06dba74689e60a95e6dce0a6642b6c005b74aef630",
    "ph_vocab.json":"9c5c09049b351bf19479c84c646c69dd3f6fa12c2030b4318215ba4458211b05",
}.items():
    with (models/name).open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
            raise SystemExit(f"模型或词表校验失败 {name}")
PY
if [[ ! -f "$dir/lib/pyopenjtalk/__init__.py" ]]; then
    uv pip install --target "$dir/lib" --python "$py" --no-deps         pyopenjtalk-plus==0.4.1.post11 jaconv==0.5.0 sudachipy==0.7.0 sudachidict-core==20261015
fi
PYTHONPATH="$dir/lib" "$py" - <<'PY'
import jp_review, onnxruntime, pyopenjtalk
if not jp_review.ready() or not pyopenjtalk.g2p("こんにちは"):
    raise SystemExit("请检查低声补漏模型及复核依赖")
print("复核环境已就绪，请重启 Worker")
PY
