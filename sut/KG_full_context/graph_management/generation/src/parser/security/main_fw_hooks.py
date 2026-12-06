#!/usr/bin/env python3
"""Ruleset hooks → export_csv/security/fw_hooks.csv.

Where a ruleset is consulted at a traversal point, as opposed to on a pair of
zones: the :HookPolicy of the ontology, the chain form a zone pair compiles down
to. A VyOS base chain (`firewall ipv4 forward filter rule 10 jump-target X`) and
an SR Linux ACL binding (`acl interface <if> input acl-filter X`) state the same
fact, so they feed one table — the difference between them is the `attach_kind`
column, and it is the only difference.

Holds no platform knowledge: each device is parsed by the `hooks` module of its
`device_type` in this directory.

    src/parser/security/<device_type>/hooks.py
        parse(device) -> [ hook rows ]

This is the one table of the `security` domain a switch has rows in: the other
three orchestrators find no `sr_linux` module and skip the node with the usual
`⏭️` line.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "security"
MODULE = "hooks"
EXPORT_PATH = EXPORT_ROOT / "security" / "fw_hooks.csv"

# `firewall_name` rather than `device_name`, though a hook row may come from a
# switch: every table of this domain keys its device on that column, and the
# `cos` domain already carries a Linux host under it. The KG stage resolves the
# name through os_devices.csv, which knows every device type — the column label
# is a join key here, not a claim about the node.
FIELDNAMES = [
    "firewall_name", "host_ip", "hook_name", "chain", "hook_table",
    "hook_order", "ruleset_name", "attach_kind", "attach_name", "description",
]


def process_all():
    print("🔍 Analysing the ruleset hooks...")
    hooks = []

    for device, parser in iter_parsers(DOMAIN, MODULE):
        try:
            found = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        hooks.extend(found)
        print(f"   ✅ {device.name} : {len(found)} hook(s) extrait(s)")

    return hooks


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "hook(s)")
