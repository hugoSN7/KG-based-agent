#!/usr/bin/env python3
"""Class-of-Service configuration → export_csv/cos/fw_cos.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. Only the platforms shipping a folder here are
parsed — a switch queues traffic too, but the KG models CoS on the firewalls.

    src/parser/cos/<device_type>/parser.py
        parse(device) -> [{firewall_name, host_ip, interface, …}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "cos"
EXPORT_PATH = EXPORT_ROOT / "cos" / "fw_cos.csv"
FIELDNAMES = [
    "firewall_name", "host_ip", "interface", "shaping_rate", "shaping_ceiling",
    "scheduler_map", "forwarding_class", "queue_number",
    "interface_unit", "scheduler_name", "transmit_rate", "ceiling_rate",
    "priority", "dscp", "application", "source_prefix", "filter_preference",
]


def process_all():
    print("🔍 Analysing the Class-of-Service configuration...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        # A platform that classifies on something other than a source prefix
        # reports none. DictWriter would fill the gap with an empty string,
        # which morph-kgc keeps as a literal — "N/A" is the value it drops.
        # Same for the tc filter preference, a notion only a Linux node has.
        for row in found:
            row.setdefault("source_prefix", "N/A")
            row.setdefault("filter_preference", "N/A")
        entries.extend(found)
        print(f"   ✅ {device.name}: {len(found)} CoS entry/entries extracted")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "CoS entry/entries")
