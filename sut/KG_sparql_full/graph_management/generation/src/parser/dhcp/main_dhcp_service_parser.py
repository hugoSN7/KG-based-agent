#!/usr/bin/env python3
"""DHCP service listen addresses → export_csv/dhcp/dhcp_service.csv.

One row per address the server listens on. On VyOS every listen-address is the
firewall's end of a fabric link and is what lets Kea serve subnets that are
not on a broadcast interface of its own; a server with none is a different
configuration, not a server with an empty option.

    src/parser/dhcp/<device_type>/service.py
        parse(device) -> [{machine, listen_address}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "dhcp"
EXPORT_PATH = EXPORT_ROOT / "dhcp" / "dhcp_service.csv"
FIELDNAMES = ["machine", "listen_address"]


def process_all():
    print("🔍 Analysing the DHCP service addresses...")
    entries = []
    for device, parser in iter_parsers(DOMAIN, module="service"):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}): {len(found)} address(es)")
    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "address(es)")
