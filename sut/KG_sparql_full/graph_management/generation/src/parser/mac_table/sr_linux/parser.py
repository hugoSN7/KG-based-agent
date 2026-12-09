#!/usr/bin/env python3
"""MAC address-table of a Nokia SR Linux switch (JSON-RPC, native YANG).

Counterpart of mac_table/switch_arista/parser.py for SR Linux, feeding the same
mac_address_table.csv. SR Linux has no single global FDB: each `mac-vrf`
network-instance owns its own bridge table, so the table is the union of them —
which is also what supplies the VLAN of each entry.

Read from `operational_data.json`: unlike the bridge domains themselves, the
entries are learnt at runtime, and `fact_kind.py` marks the resulting
:MACTableEntry individuals as observed rather than configured.

Columns emitted: machine, host_ip, mac_address, vlan, interface, entry_type
"""


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-network-instance:network-instance' -> …"""
    return key.split(":", 1)[-1]


def _unwrap(node):
    """Normalise a YANG node: keys without their module prefix."""
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _vlan_by_domain(data):
    """{mac-vrf name -> VLAN id} read off the encapsulation of its tagged members.

    Never off the name: `vlan10` is a naming convention of one lab, whereas the
    `single-tagged.vlan-id` of the trunk subinterfaces bound to the domain is the
    protocol fact. A domain reached only by untagged ports has no VLAN id to
    report, and its entries carry "N/A" rather than a guess.
    """
    encap = {}
    for intf in _as_list(_unwrap(data.get("interface")).get("interface")):
        info = _unwrap(intf)
        name = info.get("name")
        for sub in _as_list(info.get("subinterface")):
            s = _unwrap(sub)
            tagged = _unwrap(_unwrap(_unwrap(s.get("vlan")).get("encap")).get("single-tagged"))
            vid = tagged.get("vlan-id")
            if vid is not None:
                encap[f"{name}.{s.get('index', 0)}"] = str(vid)

    vlans = {}
    for instance in _as_list(_unwrap(data.get("network_instance")).get("network-instance")):
        inst = _unwrap(instance)
        if _strip(str(inst.get("type", ""))) != "mac-vrf":
            continue
        domain = inst.get("name")
        for member in _as_list(inst.get("interface")):
            subif = _unwrap(member).get("name")
            if subif in encap:
                vlans.setdefault(domain, encap[subif])
                break
    return vlans


def parse_srl_mac_table(json_data):
    """Learnt and static MAC entries of an SR Linux switch, one row per entry."""
    machine_name = json_data.get("machine", "Unknown")
    host_ip = json_data.get("host", "N/A")
    data = _unwrap(json_data.get("data"))

    vlan_by_domain = _vlan_by_domain(data)

    entries = []
    for instance in _as_list(_unwrap(data.get("network_instance")).get("network-instance")):
        inst = _unwrap(instance)
        if _strip(str(inst.get("type", ""))) != "mac-vrf":
            continue
        domain = inst.get("name")
        mac_table = _unwrap(_unwrap(inst.get("bridge-table")).get("mac-table"))

        for mac in _as_list(mac_table.get("mac")):
            m = _unwrap(mac)
            address = m.get("address")
            if not address:
                continue
            entries.append({
                "machine":     machine_name,
                "host_ip":     host_ip,
                "mac_address": address,
                "vlan":        vlan_by_domain.get(domain, "N/A"),
                # `destination` is the subinterface the frame came in on
                # ("ethernet-1/10.0"); the L2 interface is its parent port, which
                # is what the rest of the pipeline keys interfaces on.
                "interface":   str(m.get("destination", "N/A")).split(".")[0],
                "entry_type":  _strip(str(m.get("type", "N/A"))),
            })

    return entries


def parse(device):
    """Uniform entry point of the `mac_table` domain (see src/parser/README.md)."""
    return parse_srl_mac_table(device.content)
