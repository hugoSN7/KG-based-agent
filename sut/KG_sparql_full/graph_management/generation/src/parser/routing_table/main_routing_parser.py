#!/usr/bin/env python3
"""Routing tables → export_csv/routing_table/routing_table.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/routing_table/<device_type>/parser.py
        parse(device) -> [{machine, vrf, prefix, next_hop, exit_interface,
                           protocol, metric, preference, routing_enabled,
                           discard}]

`vrf` is the routing instance the route was read out of, spelled as the device
spells it ("default" on a platform with one table). It is the same name
routing_instance.csv reports, and the two exports name one table together: a
route filed under the wrong instance is a route the device does not hold.

`exit_interface` is the interface the DEVICE names for the route, spelled as the
device spells it, and empty when the platform does not report one (VyOS, whose
FIB is not collected) or when the route forwards nothing. Reconciling that
spelling with the interface inventory, and deriving a value where none is
reported, both belong to generate_rml_L3 -- a parser reports, it does not infer.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "routing_table"
EXPORT_PATH = EXPORT_ROOT / "routing_table" / "routing_table.csv"
FIELDNAMES = ["machine", "vrf", "prefix", "next_hop", "exit_interface",
              "protocol", "metric", "preference", "routing_enabled", "discard"]


def process_all():
    print("🔍 Analysing the routing tables...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ {device.name} ({device.device_type}) : {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}) : "
              f"{len(found)} route(s) extraite(s)")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "route(s)")
