#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

pick_python() {
  for candidate in \
    "/opt/homebrew/opt/python@3.12/bin/python3.12" \
    "$(command -v python3.12 || true)" \
    "$(command -v python3 || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(pick_python || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "Error: Python 3.10+ is required. Install with: brew install python@3.12" >&2
  exit 1
fi

echo "Using Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

if [[ ! -d "$ROOT/.venv" ]]; then
  echo "Creating virtual environment in $ROOT/.venv ..."
  "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi

# shellcheck disable=SC1091
source "$ROOT/.venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install -e "$ROOT"

ARCH="$(uname -m)"
if [[ "$ARCH" == "arm64" ]]; then
  echo "Detected Apple Silicon ($ARCH) — installing mlx-whisper for local Metal GPU transcription..."
  python -m pip install "mlx-whisper>=0.4.0"
else
  echo "Detected $ARCH — installing faster-whisper for local CPU transcription..."
  python -m pip install "faster-whisper>=1.0.0"
fi

echo ""
echo "Running setup diagnostics..."
"$ROOT/bin/wa-transcribe" doctor || true
