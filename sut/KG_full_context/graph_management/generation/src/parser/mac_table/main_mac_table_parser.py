#!/usr/bin/env python3
"""MAC address-tables → export_csv/mac_table/mac_address_table.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. Which file the table comes from is the
platform's business (NETCONF fdb, SSH dump…) and is decided there.

    src/parser/mac_table/<device_type>/parser.py
        parse(device) -> [{machine, host_ip, mac_address, vlan, interface,
                           entry_type}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "mac_table"
EXPORT_PATH = EXPORT_ROOT / "mac_table" / "mac_address_table.csv"
FIELDNAMES = ["machine", "host_ip", "mac_address", "vlan", "interface", "entry_type"]


def process_all():
    print("🔍 Analysing the MAC address-tables...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Erreur {device.name}: {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name}: {len(found)} entry/entries")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries")
