#!/bin/bash
# run_app.sh — Start the Flask web dashboard with the 'apply' conda env
# Usage: ./run_app.sh [--port 5000] [--host 127.0.0.1]
# Default: http://127.0.0.1:5000

CONDA_ENV="apply"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$(conda run -n "${CONDA_ENV}" which python 2>/dev/null)"

if [ -z "$PYTHON" ] || [ ! -f "$PYTHON" ]; then
    echo "ERROR: Python not found in conda env '${CONDA_ENV}'"
    echo "       Run ./setup.sh first, or check your conda env name."
    exit 1
fi

cd "$SCRIPT_DIR"

echo "=== Job Dashboard (env: ${CONDA_ENV}) ==="
echo "Open: http://127.0.0.1:5000"
echo "Stop: Ctrl+C"
echo ""

"$PYTHON" app.py "$@"
