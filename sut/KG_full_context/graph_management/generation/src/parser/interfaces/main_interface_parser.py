#!/usr/bin/env python3
"""Interfaces of every collected device → export_csv/interfaces/.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/interfaces/<device_type>/parser.py
        parse(device) -> [ {…} ]   one row per (L1, L2, L3) association

The rows are split into two files by the *role* of the device type, because the
two carry different columns (`switch_name` vs `fw_name`) and the KG mappings
read them apart:

    switch   -> export_csv/interfaces/sw_interfaces_export.csv
    firewall -> export_csv/interfaces/fw_interfaces_export.csv

Every parser also reports the administrative state of each layer
(`admin_status_L1/L2/L3`) in the single vocabulary the ontology accepts — see
`admin_status.py`, the one module of this directory that is shared rather than
per-platform, precisely because that vocabulary must not be decided three times.
Likewise the configured MTU of each layer (`mtu_L1/L2/L3`), see `mtu.py`: the
parser decides the layer a platform's MTU leaf belongs to, the module what
counts as a value.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "interfaces"
EXPORT_DIR = EXPORT_ROOT / "interfaces"
EXPORT_BY_ROLE = {
    "switch":   EXPORT_DIR / "sw_interfaces_export.csv",
    "firewall": EXPORT_DIR / "fw_interfaces_export.csv",
}


def process_all():
    print("🔍 Analysing the interfaces of the collected devices...")
    by_role = {role: [] for role in EXPORT_BY_ROLE}

    for device, parser in iter_parsers(DOMAIN):
        try:
            rows = parser.parse(device)
        except Exception as e:
            print(f"   ⚠️ Error while processing {device.name}: {e}")
            continue
        if rows:
            by_role[device.role].extend(rows)
        print(f"   Parsed: {device.name} ({device.device_type})")

    return by_role


if __name__ == "__main__":
    for role, rows in process_all().items():
        # The columns are the parser's own: they differ between roles, and the
        # first row is enough to state them since one role writes one file.
        if rows:
            export_csv(rows, EXPORT_BY_ROLE[role], list(rows[0].keys()),
                       f"{role} interface row(s)")
