#!/usr/bin/env python3
"""Routing instances → export_csv/routing_table/routing_instance.csv.

One row per (device, vrf) whether or not the instance holds a route. The table
outlives its routes: a network-instance an operator shut is still configured,
with no active route left in it, and a graph that only learns tables from their
routes loses the table at exactly the moment the fault is that it was shut.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/routing_instance/<device_type>/parser.py
        parse(device) -> [{machine, vrf, admin_status[, vrf_type, interfaces]}]

`admin_status` is the administrative state of the instance in the one vocabulary
`parser/interfaces/admin_status.py` gives interfaces ("up" | "down" | "N/A"):
the SR Linux network-instance `admin-state`; on VyOS the absence of `system ip
disable-forwarding`, absence being an answer there as it is for an interface
`disable`; a Linux node does not report it and says "N/A". A parser reports, it
does not infer: an instance whose platform says nothing carries no state, and
which of the reported instances the graph names a table for is decided by
generate_rml_L3, beside the routes.

`vrf_type` and `interfaces` are the instance's type and the subinterfaces it names,
as SR Linux states them (see its parser). A platform that states neither leaves
both empty, and the graph then carries no type and no membership for its tables.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "routing_instance"
EXPORT_PATH = EXPORT_ROOT / "routing_table" / "routing_instance.csv"
FIELDNAMES = ["machine", "vrf", "admin_status", "vrf_type", "interfaces"]


def process_all():
    print("🔍 Analysing the routing instances...")
    entries = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ {device.name} ({device.device_type}) : {e}")
            continue
        entries.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}) : "
              f"{len(found)} instance(s)")

    return entries


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "instance(s)")
