#!/usr/bin/env bash
# Tune the small model on this Mac and say whether the tuned one is better.
# One command, safe to leave overnight, safe to stop and start again:
#
#     bash scripts/tune_model.sh
#
# It makes a small Python folder of its own (.venv-tune) with Apple's MLX in
# it, then runs scripts/tune_model.py, which keeps the Mac awake while it
# works. The first run downloads the model, about 4.4 GB, from huggingface.co.
# Everything it writes goes to tuning-run/, which git ignores.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "This is meant for a Mac with Apple silicon." >&2
  exit 2
fi
python="${PYTHON:-python3}"
if [ ! -x .venv-tune/bin/python ]; then
  "$python" -m venv .venv-tune
fi
# The version this was tried with. Newer ones may work; this one is known to.
.venv-tune/bin/python -m pip install --quiet --upgrade pip
.venv-tune/bin/python -m pip install --quiet "mlx-lm[train]==0.32.2"
exec .venv-tune/bin/python scripts/tune_model.py "$@"
