#!/usr/bin/env python3
"""MAC address of each L2 interface of a Nokia SR Linux switch (JSON-RPC, native YANG).

Counterpart of mac/switch_arista/parser.py for SR Linux, feeding the same
mac_export.csv. SR Linux carries the burnt-in address of a port under
`interface[].ethernet.hw-mac-address`; subinterfaces have none of their own,
which is why this domain is keyed on the L2 interface.

Columns emitted: machine, interface_l2, adresse_mac
"""


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-interfaces:interface' -> 'interface'."""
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


NOT_FOUND = "Introuvable"


def parse_srl_mac(json_data, l1_to_l2=None):
    """MAC address per L2 interface of an SR Linux switch, from operational_data.json.

    `l1_to_l2` is the {L1 name -> L2 name} map the orchestrator rebuilds from the
    interface CSVs. It is what restricts the output to the interfaces the topology
    actually uses: an SR Linux chassis reports all 58 `ethernet-1/x` ports with a
    hardware address, and exporting them all would fill the graph with MAC
    addresses of ports no cable reaches.
    """
    machine_name = json_data.get("machine", "Unknown")
    interfaces = _as_list(_unwrap(json_data.get("data", {}).get("interface")).get("interface"))

    mac_by_name = {}
    for intf in interfaces:
        info = _unwrap(intf)
        name = info.get("name")
        mac = _unwrap(info.get("ethernet")).get("hw-mac-address")
        if name and mac:
            mac_by_name[name] = mac

    # A LAG bundle has no hardware address of its own: it answers with the one of
    # its first member, which is what the L1 -> L2 map already points at.
    if l1_to_l2:
        rows, seen = [], set()
        for l1, l2 in l1_to_l2.items():
            if l2 in seen:
                continue
            seen.add(l2)
            mac = mac_by_name.get(l2) or mac_by_name.get(l1) or NOT_FOUND
            rows.append({"machine": machine_name, "interface_l2": l2, "adresse_mac": mac})
        return rows

    return [{"machine": machine_name, "interface_l2": name, "adresse_mac": mac}
            for name, mac in mac_by_name.items()]


def parse(device, l1_to_l2=None):
    """Uniform entry point of the `mac` domain (see src/parser/README.md)."""
    return parse_srl_mac(device.content, l1_to_l2)
