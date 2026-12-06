#!/usr/bin/env python3
"""MAC address of each L2 interface → export_csv/mac_addresses/mac_export.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. The L1→L2 map is rebuilt here from the
interface CSVs, since it is the same join whatever the platform.

    src/parser/mac/<device_type>/parser.py
        parse(device, l1_to_l2=None) -> [{machine, interface_l2, adresse_mac}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import (  # noqa: E402
    EXPORT_ROOT,
    export_csv,
    interface_rows,
    iter_parsers,
)

DOMAIN = "mac"
EXPORT_PATH = EXPORT_ROOT / "mac_addresses" / "mac_export.csv"
FIELDNAMES = ["machine", "interface_l2", "adresse_mac"]


def load_l1_to_l2():
    """
    Build {machine: {l1_name: l2_name}} from the two interface CSVs.
    Includes the management interfaces (fxp0, Management1) for the LLDP resolution.
    """
    result = {}
    for role in ("firewall", "switch"):
        for row in interface_rows(role):
            machine = row["machine"]
            l2 = row["interface_L2"].strip()
            if not l2 or l2 == "N/A":
                continue
            for l1 in row["interface_L1"].split(","):
                l1 = l1.strip()
                if l1:
                    result.setdefault(machine, {})[l1] = l2
    return result


def process_all():
    print("🔍 Analysing the MAC addresses of the collected devices...")
    l1_to_l2_all = load_l1_to_l2()
    associations = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device, l1_to_l2=l1_to_l2_all.get(device.name, {}))
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        associations.extend(found)
        resolved = sum(1 for e in found if e["adresse_mac"] != "Introuvable")
        print(f"   ✅ {device.name} ({device.device_type}): "
              f"{len(found)} interface(s), {resolved} MAC(s) found")

    return associations


if __name__ == "__main__":
    # extrasaction='ignore': the parsers also report the IP of the interface,
    # which this table does not carry.
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries",
               extrasaction="ignore")
