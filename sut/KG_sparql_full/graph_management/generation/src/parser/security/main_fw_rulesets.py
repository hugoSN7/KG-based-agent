#!/usr/bin/env python3
"""Security rulesets → export_csv/security/ (3 tables).

Holds no platform knowledge: each device is parsed by the `rulesets` module of
its `device_type` in this directory.

    src/parser/security/<device_type>/rulesets.py
        parse(device)              -> [ ruleset rows ]
        parse_applications(device) -> [ where each ruleset is applied ]
        parse_networks(device)     -> [ network groups ]

There used to be a fourth, `parse_intra_policies`, writing the intra-zone rules
into fw_intra_zone_policies.csv. It went when policies.py stopped walking the
zones to reach a ruleset and started reading the rulesets directly: the
intra-zone rules are rules of a ruleset like any other, and fw_policies.csv now
carries them with the same columns and the same address resolution. Keeping both
meant two parsers producing the same rows from the same config.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "security"
MODULE = "rulesets"
EXPORT_DIR = EXPORT_ROOT / "security"

RULESET_FIELDS = ["firewall_name", "host_ip", "ruleset_name", "ruleset_kind",
                  "default_action", "description", "rule_count"]
APPLICATION_FIELDS = ["firewall_name", "host_ip", "ruleset_name", "from_zone",
                      "to_zone", "application_type"]
# Same columns as fw_address_objects.csv, which only carries the address-groups:
# the two tables complement each other without overlap.
NETWORK_FIELDS = ["firewall_name", "name", "ip_prefix"]


def process_all():
    print("🔍 Analysing the security rulesets...")
    rulesets, applications, networks = [], [], []

    for device, parser in iter_parsers(DOMAIN, MODULE):
        try:
            found_rulesets = parser.parse(device)
            found_applications = parser.parse_applications(device)
            found_networks = parser.parse_networks(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue

        rulesets.extend(found_rulesets)
        applications.extend(found_applications)
        networks.extend(found_networks)

        print(f"   ✅ {device.name} : {len(found_rulesets)} ruleset(s), "
              f"{len(found_applications)} application(s), "
              f"{len(found_networks)} network group(s)")

    return rulesets, applications, networks


if __name__ == "__main__":
    rulesets, applications, networks = process_all()
    print()
    export_csv(rulesets, EXPORT_DIR / "fw_rulesets.csv",
               RULESET_FIELDS, "ruleset row(s)")
    export_csv(applications, EXPORT_DIR / "fw_ruleset_applications.csv",
               APPLICATION_FIELDS, "ruleset application(s)")
    export_csv(networks, EXPORT_DIR / "fw_network_objects.csv",
               NETWORK_FIELDS, "network group(s)")
