#!/usr/bin/env python3
import ipaddress
import json
import sys
import os
import csv
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import admin_status as adm  # noqa: E402
import mtu  # noqa: E402


def _admin_state(cfg):
    """Admin state of a VyOS interface or VIF: enabled unless `disable` is set.

    VyOS states only the exception — there is no `enable` node — so absence is an
    answer here, not a silence: an interface with no `disable` IS administratively
    up. That is why this never returns UNKNOWN, unlike the OpenConfig side where a
    missing leaf means the device said nothing.
    """
    return adm.DOWN if "disable" in (cfg or {}) else adm.UP


def _ip_mtu(cfg):
    """The configured `mtu` of a VyOS interface or VIF, UNKNOWN if left at the default.

    VyOS's `mtu` is the Linux link MTU, which counts no link-layer header: it is the
    IP MTU, so it only ever lands on an L3 row. The REST `showConfig` omits the
    default, so an absent leaf is exactly "not configured". A VIF states its own
    or none: it is not credited with its parent's, which nothing in the
    configuration says it carries.
    """
    return mtu.from_value((cfg or {}).get("mtu"))


def _ipv4_pairs(addr_field):
    """Return the IPv4 [(ip, subnet)] of a VyOS 'address' field (str|list, CIDR).

    IPv6 addresses are ignored. 'subnet' is the CIDR network (or 'N/A').
    """
    if addr_field is None:
        return []
    addrs = addr_field if isinstance(addr_field, list) else [addr_field]
    pairs = []
    for cidr in addrs:
        if not isinstance(cidr, str) or ":" in cidr:  # ignore IPv6
            continue
        ip = cidr.split("/")[0]
        try:
            subnet = str(ipaddress.ip_interface(cidr).network)
        except Exception:
            subnet = "N/A"
        pairs.append((ip, subnet))
    return pairs


def _per_address(pairs):
    """The (ip, subnet) of each row an interface or VIF gets: one per IPv4 address, or one
    with no address when it has none.

    One row per address, the same interface on each: the L3 stage makes one L3Address
    per (device, interface, ip), each attached to that interface, and every interface
    table keys on the interface. Until 2026-11-19 the addresses were joined in one cell,
    "a,b", which the L3 stage read as one address "a,b" in a subnet no parser reads.
    """
    return pairs or [("N/A", "N/A")]


def _row(machine, l1, l2, l3, mode, vlans, ip, subnet, mgmt_ip,
         admin_l1=adm.UNKNOWN, admin_l2=adm.UNKNOWN, admin_l3=adm.UNKNOWN,
         mtu_l3=mtu.UNKNOWN):
    return {
        "fw_name": machine,
        "interface_L1": l1,
        "interface_L2": l2,
        "interface_L3": l3,
        "mode": mode,
        "vlans": vlans,
        "ip": ip,
        "subnet": subnet,
        "admin_status_L1": admin_l1,
        "admin_status_L2": admin_l2,
        "admin_status_L3": admin_l3,
        # No port or L2 MTU on VyOS: its single `mtu` is the IP one (see _ip_mtu).
        "mtu_L1": mtu.UNKNOWN,
        "mtu_L2": mtu.UNKNOWN,
        "mtu_L3": mtu_l3,
        "management_ip": mgmt_ip,
    }


def parse_fw_interfaces(json_data, machine_name, fw_ip, source_path=None):
    """
    Parse the configuration of a VyOS firewall (full_config.json).

    Columns produced (identical to the switch parser):
      fw_name | interface_L1 | interface_L2 | interface_L3 | mode | vlans | ip | subnet |
      admin_status_L1 | admin_status_L2 | admin_status_L3 | mtu_L1 | mtu_L2 | mtu_L3 |
      management_ip

      - interface_L1: physical port(s) — ','-separated list for a LAG (bonding)
      - interface_L2: interface carrying the MAC address (bondX or ethX)
      - interface_L3: the routed sub/interface (bondX.vif, ethX, dumX, bondX), with or
        without an address; N/A only for a port whose L3 lives on its VIFs. An
        unaddressed routed port keeps its L3 interface, so that an address a fault
        removed has a node to come back to (E15/E16 `remove_ip.m2` on Linux)
      - admin_status_*: the configured shutdown state of each layer (see
        interfaces/admin_status.py). One value per port in admin_status_L1, so a
        bond's list stays aligned with interface_L1.
      - mtu_*: the configured MTU of each layer (see interfaces/mtu.py). Only
        mtu_L3 is ever stated here, from the `mtu` of the interface or VIF that
        carries the address.

    VyOS model:
      - interfaces.bonding.bondX     : 802.3ad LAG, members in member.interface, VLANs in vif.<id>
      - interfaces.ethernet.ethX     : eth0 = management; bond members = L1; otherwise routed L3
      - interfaces.dummy.dumX        : routed interfaces (KG access ports)
    """
    interfaces_extracted = []

    try:
        data_root = json_data.get("data", json_data)
        interfaces = data_root.get("interfaces", {}) or {}
        eth = interfaces.get("ethernet", {}) or {}

        # --- Management IP (eth0) ---
        mgmt_ip = fw_ip
        for name, cfg in eth.items():
            cfg = cfg or {}
            if name == "eth0" or "Management" in cfg.get("description", ""):
                v4 = _ipv4_pairs(cfg.get("address"))
                if v4:
                    mgmt_ip = v4[0][0]
                break

        # --- bonding (LAG): L1 members + L3 VIFs ---
        bond_members = {}   # eth_membre -> bondX
        for bond_name, bcfg in (interfaces.get("bonding", {}) or {}).items():
            bcfg = bcfg or {}
            members = (bcfg.get("member", {}) or {}).get("interface", [])
            if isinstance(members, str):
                members = [members]
            for m in members:
                bond_members[m] = bond_name
            members = sorted(members)
            interface_L1 = ",".join(members) if members else bond_name
            # A bond shuts on two levels: the bond itself (L2) and each member port
            # (L1) — `set interfaces ethernet eth2 disable` on a member alone is how
            # a link is drained. One state per port, aligned with interface_L1.
            admin_l2 = _admin_state(bcfg)
            admin_l1 = (adm.join([_admin_state(eth.get(m) or {}) for m in members])
                        if members else admin_l2)

            vifs = bcfg.get("vif", {}) or {}
            direct = _ipv4_pairs(bcfg.get("address"))

            if not vifs and not direct:
                interfaces_extracted.append(
                    _row(machine_name, interface_L1, bond_name, bond_name,
                         "N/A", "N/A", "N/A", "N/A", mgmt_ip,
                         admin_l1, admin_l2, admin_l2, _ip_mtu(bcfg)))

            for vif_id, vcfg in vifs.items():
                for ip, subnet in _per_address(_ipv4_pairs((vcfg or {}).get("address"))):
                    interfaces_extracted.append(
                        _row(machine_name, interface_L1, bond_name, f"{bond_name}.{vif_id}",
                             "TRUNK", str(vif_id), ip, subnet, mgmt_ip,
                             admin_l1, admin_l2, _admin_state(vcfg), _ip_mtu(vcfg)))

            for ip, subnet in direct:
                interfaces_extracted.append(
                    _row(machine_name, interface_L1, bond_name, bond_name,
                         "ROUTED", "N/A", ip, subnet, mgmt_ip,
                         admin_l1, admin_l2, admin_l2, _ip_mtu(bcfg)))

        # --- ethernet ---
        for name, cfg in eth.items():
            cfg = cfg or {}
            # A standalone port is its own L1, L2 and — when it carries an address —
            # its own L3: `disable` on it shuts all of them at once.
            admin = _admin_state(cfg)
            if name == "eth0" or "Management" in cfg.get("description", ""):
                # Every subnet of the management port, which management_plane.py
                # leaves out of the graph with the port.
                for ip, subnet in _per_address(_ipv4_pairs(cfg.get("address"))):
                    interfaces_extracted.append(
                        _row(machine_name, name, name, name,
                             "MANAGEMENT", "N/A", ip, subnet, mgmt_ip,
                             admin, admin, admin, _ip_mtu(cfg)))
                continue
            if name in bond_members:
                continue  # bond member: covered by the LAG's L1

            # A trunk does not have to be a LAG: VyOS takes `vif` on a plain
            # ethernet port too, which is how this firewall terminates the VLANs
            # of the leaves. Handled only under `bonding` before, so a port like
            # eth1 was exported once with interface_L3 "N/A" and its eth1.10,
            # eth1.20, eth1.99 vanished — while the zone parser kept naming them,
            # leaving :interfacePartOfZone pointing at L3 interfaces no triple
            # typed. SHACL is what caught it.
            vifs = cfg.get("vif", {}) or {}
            for vif_id, vcfg in vifs.items():
                for vif_ip, vif_subnet in _per_address(_ipv4_pairs((vcfg or {}).get("address"))):
                    interfaces_extracted.append(
                        _row(machine_name, name, name, f"{name}.{vif_id}",
                             "TRUNK", str(vif_id), vif_ip, vif_subnet, mgmt_ip,
                             admin, admin, _admin_state(vcfg), _ip_mtu(vcfg)))

            pairs = _ipv4_pairs(cfg.get("address"))
            if pairs:
                for ip, subnet in pairs:
                    interfaces_extracted.append(
                        _row(machine_name, name, name, name, "ROUTED", "N/A",
                             ip, subnet, mgmt_ip, admin, admin, admin, _ip_mtu(cfg)))
            elif not vifs:
                # No address and no VLAN: still a routed port, its own L3 interface
                # with no address yet. A trunk has already been described by its vif
                # rows above, and adding this row would claim it carries L3 itself.
                interfaces_extracted.append(
                    _row(machine_name, name, name, name, "N/A", "N/A", "N/A", "N/A", mgmt_ip,
                         admin, admin, admin, _ip_mtu(cfg)))

        # --- dummy (routed interfaces) ---
        for name, cfg in (interfaces.get("dummy", {}) or {}).items():
            pairs = _ipv4_pairs((cfg or {}).get("address"))
            admin = _admin_state(cfg)
            if pairs:
                for ip, subnet in pairs:
                    interfaces_extracted.append(
                        _row(machine_name, name, name, name, "ROUTED", "N/A",
                             ip, subnet, mgmt_ip, admin, admin, admin, _ip_mtu(cfg)))
            else:
                interfaces_extracted.append(
                    _row(machine_name, name, name, name, "N/A", "N/A", "N/A", "N/A", mgmt_ip,
                         admin, admin, admin, _ip_mtu(cfg)))

    except Exception as e:
        print(f"Error while parsing: {e}", file=sys.stderr)

    return interfaces_extracted


# --- STANDALONE EXECUTION BLOCK ---



def parse(device):
    """Uniform entry point of the `interfaces` domain (see src/parser/README.md)."""
    return parse_fw_interfaces(device.content, device.name, device.host,
                               source_path=device.config_path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python interfaces/firewall_vyos/parser.py <path_to_fw_full_config.json>", file=sys.stderr)
        sys.exit(1)

    file_path = sys.argv[1]
    if not os.path.exists(file_path):
        print(f"Erreur: Le fichier '{file_path}' est introuvable.", file=sys.stderr)
        sys.exit(1)

    with open(file_path, 'r', encoding='utf-8') as f:
        raw_data = json.load(f)

    m_name = raw_data.get("machine", "Unknown_FW")
    fw_ip = raw_data.get("host", "0.0.0.0")

    results = parse_fw_interfaces(raw_data, m_name, fw_ip, source_path=file_path)
    if not results:
        print("No interface found.", file=sys.stderr)
        sys.exit(0)

    writer = csv.DictWriter(sys.stdout, fieldnames=results[0].keys(), delimiter=';')
    writer.writeheader()
    writer.writerows(results)
