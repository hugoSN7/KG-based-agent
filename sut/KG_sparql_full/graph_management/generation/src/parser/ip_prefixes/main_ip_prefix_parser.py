#!/usr/bin/env python3
"""IP prefixes per interface → export_csv/ip_prefixes/ip_prefixes_export.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/ip_prefixes/<device_type>/parser.py
        parse(device) -> [{machine, interface, ip_address, prefix_length, subnet}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "ip_prefixes"
EXPORT_PATH = EXPORT_ROOT / "ip_prefixes" / "ip_prefixes_export.csv"
FIELDNAMES = ["machine", "interface", "ip_address", "prefix_length", "subnet"]


def process_all():
    print("🔍 Extracting the IP prefixes...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ {device.name} ({device.device_type}) : {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}) : "
              f"{len(found)} adresse(s) extraite(s)")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "address(es)")
