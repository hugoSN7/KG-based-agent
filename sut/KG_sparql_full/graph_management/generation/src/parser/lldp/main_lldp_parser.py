#!/usr/bin/env python3
"""LLDP neighbours → export_csv/lldp/lldp_neighbors.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory.

    src/parser/lldp/<device_type>/parser.py
        parse(device, mac_ip_lookup=None, snmp_id_map=None, name_to_ip=None)
            -> [{machine, interface_locale, neighbor_ip, neighbor_port[, neighbor_name]}]
        p2p_prefixes(device)
            -> [{machine, mgmt_ip, interface_L1, ip_prefix}]

A neighbour is identified by the management IP of the device facing it, which
LLDP itself does not always state. Two lookups are offered, because platforms do
not advertise the same TLVs: `mac_ip_lookup` resolves a chassis MAC, and
`name_to_ip` a `system-name` — SR Linux advertises no management address at all,
and an unresolved neighbour is dropped silently downstream, producing a graph
without a single link.

`p2p_prefixes` covers what LLDP cannot see at all — a platform that does not run
it reports its addressing instead, and the point-to-point links are rebuilt here
by grouping the interfaces per subnet.
"""
import json
import sys
from ipaddress import ip_network
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import (  # noqa: E402
    EXPORT_ROOT,
    REPO_ROOT,
    export_csv,
    interface_rows,
    iter_parsers,
    read_csv,
)

DOMAIN = "lldp"
EXPORT_PATH = EXPORT_ROOT / "lldp" / "lldp_neighbors.csv"
MAC_CSV = EXPORT_ROOT / "mac_addresses" / "mac_export.csv"
SNMP_ID_FILE = REPO_ROOT / "data" / "SNMPid_fw_if.json"
# neighbor_name: the system name the neighbour advertises, when the platform reports
# it; left empty otherwise.
FIELDNAMES = ["machine", "interface_locale", "neighbor_ip", "neighbor_port", "neighbor_name"]

# Longest prefix still considered point-to-point (e.g. /30 = 2 hosts)
P2P_PREFIX_LEN = 30


def build_name_to_mgmt_ip():
    """Build {device name -> management_ip} from the interface CSVs (mode=MANAGEMENT)."""
    name_to_ip = {}
    for role in ("firewall", "switch"):
        for row in interface_rows(role):
            if row.get("mode", "").strip() != "MANAGEMENT":
                continue
            ip = row["ip"].strip()
            if ip and ip not in ("N/A", "Introuvable"):
                name_to_ip.setdefault(row["machine"], ip)
    return name_to_ip


def build_mac_ip_lookup(name_to_ip):
    """Build {mac -> management_ip} from mac_export.csv and `name_to_ip`."""
    mac_to_machine = {}
    for row in read_csv(MAC_CSV):
        mac = row["adresse_mac"].strip().lower()
        machine = row["machine"].strip()
        if mac and mac != "introuvable" and mac not in mac_to_machine:
            mac_to_machine[mac] = machine

    return {
        mac: name_to_ip[machine]
        for mac, machine in mac_to_machine.items()
        if machine in name_to_ip
    }


def infer_p2p_links(prefixes, existing_neighbors):
    """
    Infer the missing point-to-point links by grouping the interfaces per subnet
    (prefix >= P2P_PREFIX_LEN).

    A link is added when:
      - two interfaces of different devices share the same /{P2P_PREFIX_LEN}+ network
      - the link is not already present in existing_neighbors
    """
    if not prefixes:
        return []

    # {network_address -> [(machine, mgmt_ip, interface_L1)]}
    net_map = {}
    for e in prefixes:
        try:
            net = ip_network(e["ip_prefix"], strict=False)
        except ValueError:
            continue
        if net.prefixlen < P2P_PREFIX_LEN:
            continue
        net_map.setdefault(str(net), []).append(
            (e["machine"], e["mgmt_ip"], e["interface_L1"])
        )

    # Pairs of already-known links, to avoid duplicates
    known = {
        (row["machine"], row["interface_locale"],
         row["neighbor_ip"], row["neighbor_port"])
        for row in existing_neighbors
    }

    inferred = []
    for net_addr, ifaces in net_map.items():
        # Deduplicate (one device may hold several IPs in the network)
        seen_devices = {}
        for machine, mgmt_ip, l1 in ifaces:
            seen_devices.setdefault(machine, (mgmt_ip, l1))

        if len(seen_devices) != 2:
            continue

        (dev_a, (ip_a, l1_a)), (dev_b, (ip_b, l1_b)) = list(seen_devices.items())

        for local_dev, local_l1, nb_dev, nb_ip, nb_l1 in [
            (dev_a, l1_a, dev_b, ip_b, l1_b),
            (dev_b, l1_b, dev_a, ip_a, l1_a),
        ]:
            row = (local_dev, local_l1, nb_ip, nb_l1)
            if row not in known:
                inferred.append({
                    "machine":          local_dev,
                    "interface_locale": local_l1,
                    "neighbor_ip":      nb_ip,
                    "neighbor_port":    nb_l1,
                })
                known.add(row)
                print(f"   🔗 P2P link inferred ({net_addr}): "
                      f"{local_dev}::{local_l1} <-> {nb_dev}::{nb_l1}")

    return inferred


def process_all():
    print("🔍 Analysing the LLDP neighbours of the collected devices...")

    name_to_ip = build_name_to_mgmt_ip()
    mac_ip_lookup = build_mac_ip_lookup(name_to_ip)
    snmp_id_map = json.loads(SNMP_ID_FILE.read_text()) if SNMP_ID_FILE.exists() else {}

    neighbors, prefixes = [], []

    for device, parser in iter_parsers(DOMAIN):
        try:
            found = parser.parse(device, mac_ip_lookup=mac_ip_lookup,
                                 snmp_id_map=snmp_id_map, name_to_ip=name_to_ip)
            prefixes.extend(parser.p2p_prefixes(device))
        except Exception as e:
            print(f"   ❌ Erreur {device.name}: {e}")
            continue
        neighbors.extend(found)
        print(f"   ✅ {device.name} ({device.device_type}) : {len(found)} voisin(s)")

    # Enrichment: P2P links LLDP cannot see (e.g. KVM bridges)
    print("🔗 Inferring the missing point-to-point links...")
    p2p = infer_p2p_links(prefixes, neighbors)
    if p2p:
        neighbors.extend(p2p)
    else:
        print("   (no additional P2P link detected)")

    return neighbors


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries")
