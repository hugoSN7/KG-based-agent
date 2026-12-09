import json
from ipaddress import ip_interface


def _make_row(machine, interface, cidr):
    iface_obj = ip_interface(cidr)
    return {
        "machine":       machine,
        "interface":     interface,
        "ip_address":    str(iface_obj.ip),
        "prefix_length": str(iface_obj.network.prefixlen),
        "subnet":        str(iface_obj.network),
    }


def _emit(results, machine, interface, addr_field):
    """Append one row per CIDR IPv4 address of the VyOS 'address' field."""
    if not addr_field:
        return
    for cidr in (addr_field if isinstance(addr_field, list) else [addr_field]):
        if not isinstance(cidr, str) or "/" not in cidr or ":" in cidr:
            continue
        try:
            results.append(_make_row(machine, interface, cidr))
        except ValueError:
            continue


def parse_fw_ip_prefixes(json_data):
    """
    IP addresses (with mask) per interface of a VyOS firewall (full_config.json).

    Covers ethernet.ethX, dummy.dumX, bonding.bondX (direct address) and
    bonding.bondX.vif.<id>.

    Columns: machine, interface, ip_address, prefix_length, subnet
    """
    machine = json_data.get("machine", "N/A")
    data_root = json_data.get("data", json_data)
    interfaces = data_root.get("interfaces", {}) or {}

    results = []
    for name, cfg in (interfaces.get("ethernet", {}) or {}).items():
        _emit(results, machine, name, (cfg or {}).get("address"))
    for name, cfg in (interfaces.get("dummy", {}) or {}).items():
        _emit(results, machine, name, (cfg or {}).get("address"))
    for bond_name, cfg in (interfaces.get("bonding", {}) or {}).items():
        cfg = cfg or {}
        _emit(results, machine, bond_name, cfg.get("address"))
        for vif_id, vcfg in (cfg.get("vif", {}) or {}).items():
            _emit(results, machine, f"{bond_name}.{vif_id}", (vcfg or {}).get("address"))

    return results



def parse(device):
    """Uniform entry point of the `ip_prefixes` domain (see src/parser/README.md)."""
    return parse_fw_ip_prefixes(device.full_config)


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else \
        "data/network_configs/firewall-interne/full_config.json"
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    entries = parse_fw_ip_prefixes(data)
    print(f"{'Interface':<20} {'IP':<20} {'Prefix':<8} {'Subnet'}")
    print("-" * 70)
    for e in entries:
        print(f"{e['interface']:<20} {e['ip_address']:<20} {e['prefix_length']:<8} {e['subnet']}")
