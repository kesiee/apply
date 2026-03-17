#!/bin/bash
# run_pipeline.sh — Run the job scraping pipeline with the 'apply' conda env
# Usage: ./run_pipeline.sh [extra args passed to main.py]
# Example: ./run_pipeline.sh --no-update

CONDA_ENV="apply"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$(conda run -n "${CONDA_ENV}" which python 2>/dev/null)"

if [ -z "$PYTHON" ] || [ ! -f "$PYTHON" ]; then
    echo "ERROR: Python not found in conda env '${CONDA_ENV}'"
    echo "       Run ./setup.sh first, or check your conda env name."
    exit 1
fi

cd "$SCRIPT_DIR"

echo "=== Job Pipeline (env: ${CONDA_ENV}) ==="
echo "Starting: $(date '+%Y-%m-%d %H:%M:%S')"
echo ""

"$PYTHON" main.py "$@"

EXIT_CODE=$?
echo ""
echo "Finished: $(date '+%Y-%m-%d %H:%M:%S') — exit code $EXIT_CODE"

# Write sentinel on success so catch-up script knows today's run completed
if [ $EXIT_CODE -eq 0 ]; then
    mkdir -p "$SCRIPT_DIR/logs"
    echo "$(date +%Y-%m-%d)" > "$SCRIPT_DIR/logs/.last_run_date"
fi

exit $EXIT_CODE
