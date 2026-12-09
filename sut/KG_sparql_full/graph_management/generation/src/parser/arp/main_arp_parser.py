#!/usr/bin/env python3
"""ARP tables of every collected device → export_csv/arp/arp_table.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/arp/<device_type>/parser.py
        parse(device) -> [{machine, host_ip, interface, ip_address,
                           mac_address, type}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "arp"
EXPORT_PATH = EXPORT_ROOT / "arp" / "arp_table.csv"
FIELDNAMES = ["machine", "host_ip", "interface", "ip_address", "mac_address", "type"]


def process_all():
    print("🔍 Analysing the ARP tables...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}): "
              f"{len(found)} ARP entry/entries extracted")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "ARP entry/entries")
