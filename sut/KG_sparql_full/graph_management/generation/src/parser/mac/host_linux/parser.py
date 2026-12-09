"""MAC address of each interface of a Linux node collected through `docker exec`.

Reads `link/ether` in the text of `ip -o link show` — the `link` key of the
collected payload. A Linux interface has no LAG and no VLAN sub-structure here,
so its L2 interface is the port itself (see interfaces/host_linux/parser.py).

Beyond the MAC of the L2Interface in the graph, this table is what places an
endpoint on the topology: an endpoint sends no LLDP, and generate_rml_L1 derives
its cable from the neighbour whose MAC/ARP table learnt one of these addresses.
"""
import re

_LINK_RE = re.compile(r"\d+:\s+([^:@\s]+)[^:]*:.*?link/ether\s+([0-9a-fA-F:]{17})")


def parse_linux_mac(json_data, l1_to_l2=None):
    """[{machine, interface_l2, adresse_mac}] for the collected interfaces."""
    machine_name = json_data.get("machine", "Unknown")
    data = json_data.get("data", {})

    macs = {}
    for line in data.get("link", "").splitlines():
        m = _LINK_RE.match(line)
        if m:
            macs[m.group(1)] = m.group(2).lower()

    # Only the interfaces the collection described, so that every row names an
    # L2Interface the interfaces domain also emitted.
    rows = []
    for name in sorted(data.get("interfaces") or {}):
        l2 = (l1_to_l2 or {}).get(name, name)
        rows.append({
            "machine":      machine_name,
            "interface_l2": l2,
            "adresse_mac":  macs.get(name, "Introuvable"),
        })
    return rows


def parse(device, l1_to_l2=None):
    """Uniform entry point of the `mac` domain (see src/parser/README.md)."""
    return parse_linux_mac(device.content, l1_to_l2=l1_to_l2)
