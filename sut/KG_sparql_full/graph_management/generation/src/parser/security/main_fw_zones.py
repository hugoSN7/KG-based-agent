#!/usr/bin/env python3
"""Security zones → export_csv/security/fw_zones.csv.

Holds no platform knowledge: each device is parsed by the `zones` module of its
`device_type` in this directory.

    src/parser/security/<device_type>/zones.py
        parse(device) -> [{firewall_name, host_ip, zone_name, interface_name,
                           system_services, default_action}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "security"
MODULE = "zones"
EXPORT_PATH = EXPORT_ROOT / "security" / "fw_zones.csv"
FIELDNAMES = ["firewall_name", "host_ip", "zone_name",
              "interface_name", "system_services", "default_action"]


def process_all():
    print("🔍 Analysing the security zones...")
    zones = []

    for device, parser in iter_parsers(DOMAIN, MODULE):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        zones.extend(found)
        print(f"   ✅ {device.name} : {len(found)} association(s) "
              f"zone-interface extraite(s)")

    return zones


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "row(s)")
