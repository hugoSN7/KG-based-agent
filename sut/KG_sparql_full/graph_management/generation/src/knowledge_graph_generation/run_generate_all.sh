#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Override with your own interpreter/venv: PYTHON=/path/to/venv/bin/python ./run_generate_all.sh
PYTHON="${PYTHON:-python3}"

cd "$SCRIPT_DIR"
echo ""
echo "=== RML generation L1 ==="
"$PYTHON" generate_rml_L1.py
echo ""
echo "=== RML generation L2 ==="
"$PYTHON" generate_rml_L2.py
echo ""
echo "=== RML generation L3 ==="
"$PYTHON" generate_rml_L3.py
echo ""
echo "=== RML generation L4 ==="
"$PYTHON" generate_rml_L4.py
echo ""
echo "=== RML generation QoS ==="
"$PYTHON" generate_rml_QoS.py
echo ""
echo "=== RML generation software ==="
"$PYTHON" generate_rml_software.py

echo ""
echo "=== KG generation L1 ==="
"$PYTHON" generate_kg_L1.py
echo ""
echo "=== KG generation L2 ==="
"$PYTHON" generate_kg_L2.py
echo ""
echo "=== KG generation L3 ==="
"$PYTHON" generate_kg_L3.py
echo ""
echo "=== KG generation L4 ==="
"$PYTHON" generate_kg_L4.py
echo ""
echo "=== KG generation QoS ==="
"$PYTHON" generate_kg_QoS.py
echo ""
echo "=== KG generation software ==="
"$PYTHON" generate_kg_software.py

echo ""
echo "Done."
