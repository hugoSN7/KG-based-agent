#!/usr/bin/env python3
"""Port-channels → export_csv/port_channels/port_channels_export.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory (Arista port-channels, VyOS bonding bundles…).

    src/parser/port_channel/<device_type>/parser.py
        parse(device) -> [{machine_name, port_channel, interfaces_membres}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "port_channel"
EXPORT_PATH = EXPORT_ROOT / "port_channels" / "port_channels_export.csv"
FIELDNAMES = ["machine_name", "port_channel", "interfaces_membres"]


def process_all():
    print("🔍 Analysing the port-channels of the collected devices...")
    rows = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Cannot process {device.name}: {e}")
            continue
        if found:
            rows.extend(found)
            print(f"   ✅ {device.name}: {len(found)} Port-Channel(s) identified.")

    return rows


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "Port-Channel(s)")
