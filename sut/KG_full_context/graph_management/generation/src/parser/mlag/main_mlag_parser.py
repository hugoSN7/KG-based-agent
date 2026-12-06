#!/usr/bin/env python3
"""MLAG → export_csv/mlag/mlag_config.csv and mlag_port-channel.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. A platform without multi-chassis link
aggregation simply has no folder here.

    src/parser/mlag/<device_type>/parser.py
        parse(device)               -> { MLAG configuration } | None
        parse_port_channels(device) -> [{port_channel, mlag_id, members}]

Pairing the two members of a domain is not platform work — MLAG is a pair by
definition — so it stays here: the port-channels a domain shares are the ones
both its machines declare under the same name.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "mlag"
EXPORT_DIR = EXPORT_ROOT / "mlag"
CONFIG_CSV = EXPORT_DIR / "mlag_config.csv"
PORT_CHANNEL_CSV = EXPORT_DIR / "mlag_port-channel.csv"

CONFIG_FIELDS = [
    "machine",
    "domain_id",
    "local_intf",
    "peer_address",
    "peer_link_intf",
    "heartbeat_peer_address",
    "dual_primary_action",
    "reload_delay_mlag_configured",
]
PORT_CHANNEL_FIELDS = ["domain_id", "port_channel", "mlag_id", "machine_1",
                       "members_machine_1", "machine_2", "members_machine_2"]


def process_all():
    print("🔍 Analysing the MLAG configurations...")
    entries = []
    port_channels = {}

    for device, parser in iter_parsers(DOMAIN):
        try:
            entry = parser.parse(device)
            pcs = parser.parse_port_channels(device)
        except Exception as e:
            print(f"   ❌ Error while processing {device.name}: {e}")
            continue

        if entry:
            entries.append(entry)
            print(f"   ✅ {entry['machine']} : domaine={entry['domain_id']}, "
                  f"peer={entry['peer_address']}")
        else:
            print(f"   ⏭️  {device.name}: no MLAG configuration")

        if pcs:
            port_channels[device.name] = pcs

    return entries, port_channels


def pair_port_channels(entries, port_channels):
    """The port-channels both members of an MLAG domain declare, one row each."""
    domain_to_machines = {}
    for entry in entries:
        domain_to_machines.setdefault(entry["domain_id"], []).append(entry["machine"])

    rows = []
    for domain_id, machines in domain_to_machines.items():
        if len(machines) < 2:
            continue
        m1, m2 = machines[0], machines[1]
        pcs_m1 = {pc["port_channel"]: pc for pc in port_channels.get(m1, [])}
        pcs_m2 = {pc["port_channel"]: pc for pc in port_channels.get(m2, [])}
        common = sorted(set(pcs_m1) & set(pcs_m2), key=lambda x: int(pcs_m1[x]["mlag_id"]))
        for pc_name in common:
            rows.append({
                "domain_id":         domain_id,
                "port_channel":      pc_name,
                "mlag_id":           pcs_m1[pc_name]["mlag_id"],
                "machine_1":         m1,
                "members_machine_1": pcs_m1[pc_name]["members"],
                "machine_2":         m2,
                "members_machine_2": pcs_m2[pc_name]["members"],
            })
    return rows


if __name__ == "__main__":
    entries, port_channels = process_all()
    export_csv(entries, CONFIG_CSV, CONFIG_FIELDS, "MLAG configuration(s)")
    export_csv(pair_port_channels(entries, port_channels), PORT_CHANNEL_CSV,
               PORT_CHANNEL_FIELDS, "shared port-channel(s)")
