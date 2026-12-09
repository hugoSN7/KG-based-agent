import json
import re
import sys
import os


def _field(text, label):
    """Extract the value of a 'Label:   value' line from `show version` (VyOS)."""
    m = re.search(rf"^{re.escape(label)}:\s*(.+)$", text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def parse_fw_chassis(json_data):
    """
    Returns {machine, chassis} for a VyOS firewall.

    The "chassis" is derived from `show version` (version_data.json):
      'Hardware vendor' + 'Hardware model' (e.g. "QEMU Standard PC (i440FX ...)").
    """
    machine_name = json_data.get("machine", "Unknown")
    text = json_data.get("data", {}).get("output", "") or ""

    vendor = _field(text, "Hardware vendor")
    model = _field(text, "Hardware model")
    chassis = " ".join(p for p in (vendor, model) if p) or "N/A"

    return {"machine": machine_name, "chassis": chassis}



def parse(device):
    """Uniform entry point of the `PhysicalChassis` domain (see src/parser/README.md).

    VyOS states its hardware in `show version`, not in the configuration tree.
    """
    version_data = device.load("version_data.json")
    return parse_fw_chassis(version_data) if version_data else None


if __name__ == "__main__":
    file_path = sys.argv[1] if len(sys.argv) > 1 else None
    if not file_path or not os.path.exists(file_path):
        print("Usage: python fw_chassis_parser.py <version_data.json>")
        sys.exit(1)

    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    result = parse_fw_chassis(data)
    print(f"{'Machine':<30} {'Chassis'}")
    print("-" * 60)
    print(f"{result['machine']:<30} {result['chassis']}")
