#!/usr/bin/env python3
"""IP addresses per L3 interface → export_csv/ip_addresses/ip_export.csv.

This domain reads no collected config: it works off the interface CSVs the
`interfaces` domain wrote. What differs per platform is which columns of those
rows carry the L3 interface and its address, hence a module per device type all
the same.

    src/parser/ip/<device_type>/parser.py
        parse(device, rows) -> [{machine, interface_l3, adresse_ip}]
        (`rows` are the interface rows of that device)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import (  # noqa: E402
    EXPORT_ROOT,
    export_csv,
    interface_rows_of,
    iter_parsers,
)

DOMAIN = "ip"
EXPORT_PATH = EXPORT_ROOT / "ip_addresses" / "ip_export.csv"
FIELDNAMES = ["machine", "interface_l3", "adresse_ip"]


def process_all():
    print("🔍 Extracting the IP addresses per L3 interface...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        rows = interface_rows_of(device)
        if not rows:
            print(f"   ⏭️  {device.name}: no interface row — run the "
                  f"`interfaces` parser first")
            continue
        try:
            found = parser.parse(device, rows)
        except Exception as e:
            print(f"   ❌ Erreur {device.name}: {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}): {len(found)} entry/entries")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries")
