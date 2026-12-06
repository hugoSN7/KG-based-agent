#!/usr/bin/env python3
"""DHCP static mappings → export_csv/dhcp/dhcp_static_mappings.csv.

One row per reservation, keyed on the pool the pools export names, so the
mapping attaches to the same individual. A reservation is a fact of its own
(a host, a MAC, an address) and not a column of the pool: a pool of four
reservations in one row would join them into a string nothing downstream can
key on, and a pool whose reservations were lost with it (the pool-removal
fault) has to be rebuilt reservation by reservation.

    src/parser/dhcp/<device_type>/static_mappings.py
        parse(device) -> [{machine, pool_name, network, host, mac, ip_address}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "dhcp"
EXPORT_PATH = EXPORT_ROOT / "dhcp" / "dhcp_static_mappings.csv"
FIELDNAMES = ["machine", "pool_name", "network", "host", "mac", "ip_address"]


def process_all():
    print("🔍 Analysing the DHCP static mappings...")
    entries = []
    for device, parser in iter_parsers(DOMAIN, module="static_mappings"):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}): {len(found)} mapping(s)")
    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "mapping(s)")
