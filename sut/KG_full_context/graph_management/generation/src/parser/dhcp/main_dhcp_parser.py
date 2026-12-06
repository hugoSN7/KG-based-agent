#!/usr/bin/env python3
"""DHCP pools of every collected device → export_csv/dhcp/dhcp_pools.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/dhcp/<device_type>/parser.py
        parse(device) -> [{machine, pool_name, interface, network, range_low,
                           range_high, router, dns_servers, domain_name,
                           subnet_id, lease_seconds, domain_search}]

`dns_servers` and `domain_search` are ','-joined, one cell per pool: the KG
stage splits them back into one triple per value. `subnet_id` and
`lease_seconds` are what a pool needs to be committed again once removed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "dhcp"
EXPORT_PATH = EXPORT_ROOT / "dhcp" / "dhcp_pools.csv"
FIELDNAMES = ["machine", "pool_name", "interface", "network", "range_low",
              "range_high", "router", "dns_servers", "domain_name",
              "subnet_id", "lease_seconds", "domain_search"]


def process_all():
    print("🔍 Analysing the DHCP pools...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        entries.extend(found)
        if found:
            print(f"   ✅ {device.name} ({device.device_type}): "
                  f"{len(found)} pool(s) DHCP extrait(s)")
        else:
            print(f"   ➖ {device.name} ({device.device_type}): no DHCP pool")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "pool(s)")
