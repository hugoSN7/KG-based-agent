#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Override with your own interpreter/venv: PYTHON=/path/to/venv/bin/python ./run_generate.sh
PYTHON="${PYTHON:-python3}"

echo "=== RML generation ==="
cd "$SCRIPT_DIR"
"$PYTHON" generate_rml_L4.py

echo ""
echo "=== KG generation ==="
"$PYTHON" generate_kg_L4.py

echo ""
echo "Done."
