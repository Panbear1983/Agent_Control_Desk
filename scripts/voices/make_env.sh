#!/bin/bash
# Make the desk's own voice Python environment (portability brief 2026-11-25, JOB 1 step 3).
#
#   scripts/voices/make_env.sh                   make ~/.voice_desk/voice-env from requirements-voice.txt
#   scripts/voices/make_env.sh --download-model  also download the Kokoro model files (about 350 MB) into
#                                                ~/.voice_desk/kokoro when none are found on this Mac
#
# Esther's and Simba's repo copies run on this environment instead of the tax project's Python. It is never
# committed (it lives in the desk's state folder). Safe to run again: an environment that is already there is
# only topped up from the same pinned list. Nothing is deleted, nothing outside these two folders is touched.
# VOICE_DESK_VOICE_ENV and VOICE_DESK_KOKORO_DIR move them.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE="${VOICE_DESK_STATE:-$HOME/.voice_desk}"
ENV_DIR="${VOICE_DESK_VOICE_ENV:-$STATE/voice-env}"
REQ="$REPO/requirements-voice.txt"
MODEL_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"

if [ ! -x "$ENV_DIR/bin/python" ]; then
  echo "making the voice environment in $ENV_DIR (Python 3.11)"
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.11 "$ENV_DIR"
  elif command -v python3.11 >/dev/null 2>&1; then
    python3.11 -m venv "$ENV_DIR"
  else
    echo "no Python 3.11 found: install uv (https://docs.astral.sh/uv/) or Python 3.11, then run this again" >&2
    exit 1
  fi
fi
echo "installing the pinned voice packages from requirements-voice.txt"
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$ENV_DIR/bin/python" -r "$REQ"
else
  "$ENV_DIR/bin/python" -m pip install -r "$REQ"
fi
"$ENV_DIR/bin/python" - <<'PY'
import kokoro_onnx, onnxruntime, numpy
print("voice environment ready: kokoro-onnx", getattr(kokoro_onnx, "__version__", "?"), "onnxruntime", onnxruntime.__version__)
PY

# the Kokoro model files: the same places voice_copies.kokoro_dir() looks, in the same order
found=""
for d in ${VOICE_DESK_KOKORO_DIR:-} "$STATE/kokoro" "$HOME/.local/share/claude-voice"; do
  if [ -f "$d/kokoro-v1.0.onnx" ] && [ -f "$d/voices-v1.0.bin" ]; then found="$d"; break; fi
done
if [ -n "$found" ]; then
  echo "Kokoro model files found in $found"
elif [ "${1:-}" = "--download-model" ]; then
  dest="${VOICE_DESK_KOKORO_DIR:-$STATE/kokoro}"; mkdir -p "$dest"
  for f in kokoro-v1.0.onnx voices-v1.0.bin; do
    echo "downloading $f into $dest"
    curl -fL --retry 3 -o "$dest/$f.part" "$MODEL_URL/$f" && mv "$dest/$f.part" "$dest/$f"
  done
else
  echo "no Kokoro model files found: run again with --download-model (about 350 MB), or put kokoro-v1.0.onnx and" \
       "voices-v1.0.bin into $STATE/kokoro" >&2
  exit 1
fi
