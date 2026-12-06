"""ARP table of a Nokia SR Linux switch (JSON-RPC, native YANG).

Columns: machine, host_ip, interface, ip_address, mac_address, type

SR Linux does not keep its ARP neighbours where OpenConfig puts them. The path is:

    data.interface[].subinterface[].ipv4["srl_nokia-interfaces-nbr:arp"].neighbor[]

against `data.rpc-reply.data.interfaces.interface[].subinterfaces.subinterface[]
.ipv4.neighbors.neighbor[]` on Arista — hence a separate module rather than a
branch inside arp/switch_arista/parser.py, which would then have to know two YANG models.

Node names arrive prefixed by their YANG module ('srl_nokia-interfaces:'), and the
prefix varies with what the collector asked for: it is stripped systematically
instead of hard-coding the shape observed on one lab.
"""


def _strip(key):
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _normalize_origin(origin):
    """Translate the SR Linux origin into the shared vocabulary of the CSV.

    The three ARP parsers write into the same file: without normalisation, the same
    learned entry would read 'dynamic' on SR Linux and 'dynamique' on Arista, and
    the graph would carry two values for a single notion.
    """
    mapping = {
        "dynamic": "dynamique",
        "static":  "permanent",
    }
    text = str(origin).lower() if origin else ""
    return mapping.get(text, text or "N/A")


def parse_srl_arp(json_data):
    """IPv4 ARP neighbours of an SR Linux switch, from operational_data.json.

    Only IPv4 is reported: the CSV describes an ARP table, and SR Linux keeps its
    IPv6 neighbours in a separate `neighbor-discovery`, which belongs to ND rather
    than to ARP.
    """
    machine_name = json_data.get("machine", "N/A")
    host_ip = json_data.get("host", "N/A")

    interfaces = _as_list(
        _unwrap(json_data.get("data", {}).get("interface")).get("interface")
    )
    if not interfaces:
        print(f"⚠️ {machine_name}: no interface found in operational_data.json.")
        return []

    results = []
    for iface in interfaces:
        data = _unwrap(iface)
        # The name kept is that of the parent interface ('mgmt0'), not that of the
        # subinterface ('mgmt0.0'): this is the form under which the other export
        # CSVs name the ports, and generate_rml_L3 cross-checks the ARP table
        # against them to discard the management interfaces.
        iface_name = data.get("name", "N/A")

        for sub in _as_list(data.get("subinterface")):
            ipv4 = _unwrap(_unwrap(sub).get("ipv4"))
            arp = _unwrap(ipv4.get("arp"))
            for neighbor in _as_list(arp.get("neighbor")):
                entry = _unwrap(neighbor)
                results.append({
                    "machine":     machine_name,
                    "host_ip":     host_ip,
                    "interface":   iface_name,
                    "ip_address":  entry.get("ipv4-address", "N/A"),
                    "mac_address": entry.get("link-layer-address", "N/A"),
                    "type":        _normalize_origin(entry.get("origin")),
                })

    return results



def parse(device):
    """Uniform entry point of the `arp` domain (see src/parser/README.md)."""
    return parse_srl_arp(device.content)


if __name__ == "__main__":
    import json
    import sys

    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        "data/network_configs/leaf1/operational_data.json"

    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    entries = parse_srl_arp(data)
    print(f"{'Interface':<20} {'IP':<20} {'MAC':<20} {'Type'}")
    print("-" * 75)
    for e in entries:
        print(f"{e['interface']:<20} {e['ip_address']:<20} {e['mac_address']:<20} {e['type']}")
