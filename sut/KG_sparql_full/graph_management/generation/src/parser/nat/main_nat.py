#!/usr/bin/env python3
"""NAT rules → export_csv/nat/nat_rules.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. A platform that does no NAT simply has no
folder here.

    src/parser/nat/<device_type>/parser.py
        parse(device) -> [{firewall_name, host_ip, nat_type, rule_set,
                           from_zone, to_zone, rule_name, src_address,
                           dst_address, action, protocol, original_port,
                           translated_port}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "nat"
EXPORT_PATH = EXPORT_ROOT / "nat" / "nat_rules.csv"
FIELDNAMES = [
    "firewall_name", "host_ip",
    "nat_type", "rule_set",
    "from_zone", "to_zone",
    "rule_name", "src_address", "dst_address",
    "action", "protocol", "original_port", "translated_port",
]


def process_all():
    print("🔍 Analysing the NAT rules...")
    rules = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Erreur {device.name}: {e}")
            continue
        rules.extend(found)
        print(f"   ✅ {device.name}: {len(found)} NAT rule(s) extracted")

    return rules


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "rule(s)")
