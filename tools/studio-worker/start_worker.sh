#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export SAKURA_START_SCRIPT="$HOME/SakuraLLM/start_sakura.sh"
exec "$PWD/venv/bin/python3" "$PWD/worker_server.py"
