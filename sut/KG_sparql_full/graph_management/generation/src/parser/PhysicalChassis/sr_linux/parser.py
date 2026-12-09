"""Chassis of a Nokia SR Linux switch (JSON-RPC, native YANG).

Retourne {machine, chassis}, comme switch_arista/parser.py (Arista) et firewall_vyos/parser.py
(VyOS).

The model is read from `/platform/chassis` → `type` (e.g. "7220 IXR-D2L") and not
from `part-number`: on a simulated chassis (containerlab), part-number and
serial-number read "Sim Part No." / "Sim Serial No.", which identify nothing.
"""
import json
import os
import sys


def _strip(key):
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def parse_srl_chassis(json_data):
    machine_name = json_data.get("machine", "Unknown")
    platform = _unwrap(json_data.get("data", {}).get("platform"))
    chassis = (platform.get("type") or "N/A").strip() or "N/A"
    return {"machine": machine_name, "chassis": chassis}



def parse(device):
    """Uniform entry point of the `PhysicalChassis` domain (see src/parser/README.md).

    Returns one row, or None when the device carries no chassis information.
    """
    content = device.operational
    return parse_srl_chassis(content) if content else None


if __name__ == "__main__":
    file_path = sys.argv[1] if len(sys.argv) > 1 else None
    if not file_path or not os.path.exists(file_path):
        print("Usage: python PhysicalChassis/sr_linux/parser.py <operational_data.json>")
        sys.exit(1)

    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    result = parse_srl_chassis(data)
    print(f"{'Machine':<30} {'Chassis'}")
    print("-" * 45)
    print(f"{result['machine']:<30} {result['chassis']}")
