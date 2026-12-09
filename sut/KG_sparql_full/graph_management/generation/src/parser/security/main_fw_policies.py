#!/usr/bin/env python3
"""Firewall rules → export_csv/security/fw_policies.csv (+ address objects).

Every rule of every declared ruleset, whatever applies that ruleset: a zone pair,
an intra-zone filter, or a base chain reached by `jump-target`. The table used to
hold only the rules a zone pair reached, which left the rules of a hook-applied
ruleset out of the graph entirely.

Holds no platform knowledge: each device is parsed by the `policies` module of
its `device_type` in this directory.

    src/parser/security/<device_type>/policies.py
        parse(device)           -> [ policy rows ]
        parse_addresses(device) -> [{firewall_name, name, ip_prefix}]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "security"
MODULE = "policies"
EXPORT_DIR = EXPORT_ROOT / "security"
POLICIES_CSV = EXPORT_DIR / "fw_policies.csv"
ADDRESSES_CSV = EXPORT_DIR / "fw_address_objects.csv"

# `ruleset_name` + `order` identify the rule on the device. No zone column: a
# rule states no zone of its own, the pair belongs to the ruleset's application
# and travels through fw_ruleset_applications.csv into :ZonePairPolicy.
# `ruleset_kind` is 'base-chain' for a rule written straight into a VyOS base
# chain, 'named' (or empty, for a parser that knows no other kind) otherwise.
POLICY_FIELDS = [
    "firewall_name", "host_ip", "ruleset_name", "ruleset_kind",
    "policy_name", "order", "source_address", "destination_address",
    "port", "flow", "action", "state",
]
ADDRESS_FIELDS = ["firewall_name", "name", "ip_prefix"]


def process_all():
    print("🔍 Analysing the security policies...")
    policies, addresses = [], []

    for device, parser in iter_parsers(DOMAIN, MODULE):
        try:
            found_policies = parser.parse(device)
            found_addresses = parser.parse_addresses(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue
        policies.extend(found_policies)
        addresses.extend(found_addresses)
        print(f"   ✅ {device.name}: {len(found_policies)} policy row(s), "
              f"{len(found_addresses)} objet(s)-adresse extrait(s)")

    return policies, addresses


if __name__ == "__main__":
    policies, addresses = process_all()
    export_csv(policies, POLICIES_CSV, POLICY_FIELDS, "policy row(s)")
    export_csv(addresses, ADDRESSES_CSV, ADDRESS_FIELDS, "address object(s)")
