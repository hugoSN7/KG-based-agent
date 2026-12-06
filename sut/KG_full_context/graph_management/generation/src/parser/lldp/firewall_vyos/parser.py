import json
import sys
import os
from pathlib import Path


def _load_lldp_text(source_path):
    """Return the text output of `show lldp neighbors` (VyOS), or ''."""
    lldp_path = Path(source_path).parent / "lldp_data.json"
    if not lldp_path.exists():
        return ""
    try:
        with open(lldp_path, 'r', encoding='utf-8') as f:
            return json.load(f).get("data", {}).get("output", "") or ""
    except Exception as e:
        print(f"Warning: cannot read lldp_data.json: {e}")
        return ""


def parse_fw_lldp(json_data, source_path=None, mac_ip_lookup=None):
    """
    LLDP neighbours of a VyOS firewall, read from lldp_data.json.

    VyOS does not enable LLDP by default ("LLDP is not configured"): the function
    then returns an empty list, and the firewall links are rebuilt by the
    point-to-point inference of main_lldp_parser (based on the IP prefixes).

    Columns: machine, interface_locale, neighbor_ip, neighbor_port
    """
    machine_name = json_data.get("machine", "Unknown")
    if not source_path:
        return []

    output = _load_lldp_text(source_path)
    if not output or "not configured" in output.lower():
        return []

    results = []
    # Generic table: the 1st column is the local interface, the last one the neighbour name.
    for line in output.splitlines():
        line = line.rstrip()
        if not line or line[0].isspace():
            continue
        low = line.lower()
        if low.startswith(("interface", "capability", "device", "codes", "lldp")):
            continue
        tokens = line.split()
        if len(tokens) < 2:
            continue
        results.append({
            "machine":          machine_name,
            "interface_locale": tokens[0],
            "neighbor_ip":      "N/A",
            "neighbor_port":    tokens[-1],
        })

    return results



def parse(device, mac_ip_lookup=None, snmp_id_map=None, name_to_ip=None):
    """Uniform entry point of the `lldp` domain (see src/parser/README.md).

    VyOS reports neither an SNMP interface index nor a system-name usable as a
    key, so `snmp_id_map` and `name_to_ip` are unused here.
    """
    return parse_fw_lldp(device.content, source_path=device.config_path,
                         mac_ip_lookup=mac_ip_lookup)


def _emit_prefixes(entries, machine, mgmt_ip, iface, addr_field):
    """Append the IPv4 CIDRs of one interface to `entries`."""
    if not addr_field:
        return
    for cidr in (addr_field if isinstance(addr_field, list) else [addr_field]):
        if isinstance(cidr, str) and "/" in cidr and ":" not in cidr:
            entries.append({
                "machine": machine, "mgmt_ip": mgmt_ip,
                "interface_L1": iface, "ip_prefix": cidr,
            })


def p2p_prefixes(device):
    """The IPv4 prefixes carried by the interfaces of this firewall.

    Second half of the `lldp` contract, used to infer the links LLDP cannot see:
    VyOS does not run LLDP by default, so its point-to-point links are rebuilt
    from the addressing instead. Walking the interface tree (ethernet, dummy,
    bonding and their vif) is VyOS-shaped, hence its place here rather than in
    the orchestrator, which only pairs up whatever prefixes it is given.

    Returns [{machine, mgmt_ip, interface_L1, ip_prefix}].
    """
    entries = []
    config = device.full_config
    machine = config.get("machine", device.name)
    mgmt_ip = config.get("host") or device.host
    interfaces = config.get("data", {}).get("interfaces", {}) or {}

    for name, cfg in (interfaces.get("ethernet", {}) or {}).items():
        _emit_prefixes(entries, machine, mgmt_ip, name, (cfg or {}).get("address"))
    for name, cfg in (interfaces.get("dummy", {}) or {}).items():
        _emit_prefixes(entries, machine, mgmt_ip, name, (cfg or {}).get("address"))
    for bond_name, cfg in (interfaces.get("bonding", {}) or {}).items():
        cfg = cfg or {}
        _emit_prefixes(entries, machine, mgmt_ip, bond_name, cfg.get("address"))
        for vif_id, vcfg in (cfg.get("vif", {}) or {}).items():
            _emit_prefixes(entries, machine, mgmt_ip, f"{bond_name}.{vif_id}",
                           (vcfg or {}).get("address"))

    return entries


if __name__ == "__main__":
    file_path = sys.argv[1] if len(sys.argv) > 1 else None
    if not file_path or not os.path.exists(file_path):
        print("Usage: python fw_lldp_parser.py <full_config.json>")
        sys.exit(1)

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    results = parse_fw_lldp(data, source_path=file_path)
    print(f"{'Machine':<20} {'Interface':<20} {'Voisin IP':<20} {'Port distant'}")
    print("-" * 75)
    for r in results:
        print(f"{r['machine']:<20} {r['interface_locale']:<20} {r['neighbor_ip']:<20} {r['neighbor_port']}")
