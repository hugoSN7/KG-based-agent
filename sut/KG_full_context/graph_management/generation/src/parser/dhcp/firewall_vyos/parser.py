import json


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


def _joined(option, key):
    """A multi-valued option as a ','-joined string, 'N/A' when absent.

    No space after the comma: the SR Linux parser joins the same way, and the
    KG stage splits both on the comma alone.
    """
    values = option.get(key)
    if values is None:
        return 'N/A'
    return ','.join(str(v) for v in ensure_list(values)) or 'N/A'


def _extract_dns(option):
    """DNS servers (VyOS name-server) as a ','-joined string."""
    return _joined(option, 'name-server')


def _build_ip_to_interface(interfaces):
    """Build {ip_without_mask -> interface_name} from the VyOS interface config.

    Covers ethernet.ethX, dummy.dumX, bonding.bondX (direct address) and
    bonding.bondX.vif.<id> (VLAN subinterface).
    """
    mapping = {}

    def _add(name, addr_field):
        if not addr_field:
            return
        for cidr in ensure_list(addr_field):
            if isinstance(cidr, str) and ':' not in cidr:
                mapping[cidr.split('/')[0]] = name

    for name, cfg in (interfaces.get('ethernet', {}) or {}).items():
        _add(name, (cfg or {}).get('address'))
    for name, cfg in (interfaces.get('dummy', {}) or {}).items():
        _add(name, (cfg or {}).get('address'))
    for bond_name, cfg in (interfaces.get('bonding', {}) or {}).items():
        cfg = cfg or {}
        _add(bond_name, cfg.get('address'))
        for vif_id, vcfg in (cfg.get('vif', {}) or {}).items():
            _add(f"{bond_name}.{vif_id}", (vcfg or {}).get('address'))

    return mapping


def parse_fw_dhcp(json_data, source_path=None):
    """
    Returns the DHCP pools of a VyOS firewall (full_config.json).

    VyOS model:
      service.dhcp-server.shared-network-name.<NAME>.subnet.<CIDR> = {
        option.default-router, option.name-server, option.domain-name,
        range.<POOL>.start, range.<POOL>.stop, subnet-id }

    Columns kept: machine, pool_name, interface, network,
      range_low, range_high, router, dns_servers, domain_name

    One row per (shared-network, subnet, range), named by the shared-network
    alone: a subnet handing out two ranges states two pairs of bounds about one
    pool, not two pools.
    """
    machine_name = json_data.get('machine', 'N/A')

    data_root = json_data.get('data', json_data)
    dhcp = data_root.get('service', {}).get('dhcp-server', {})
    shared = dhcp.get('shared-network-name', {})
    if not shared:
        print(f"   ℹ️  {machine_name}: no DHCP pool found.")
        return []

    ip_to_iface = _build_ip_to_interface(data_root.get('interfaces', {}) or {})

    results = []
    for net_name, net_cfg in shared.items():
        for subnet_cidr, subnet in (net_cfg or {}).get('subnet', {}).items():
            subnet = subnet or {}
            option = subnet.get('option', {}) or {}
            router = option.get('default-router', 'N/A')
            dns_servers = _extract_dns(option)
            domain_name = option.get('domain-name', 'N/A')
            domain_search = _joined(option, 'domain-search')
            # Read as the device spells them; a subnet without either says so.
            subnet_id = str(subnet.get('subnet-id', 'N/A'))
            lease_seconds = str(subnet.get('lease', 'N/A'))
            interface = ip_to_iface.get(router, 'N/A')

            ranges = subnet.get('range', {}) or {}
            # `pool_name` is the shared-network node the device holds the subnet
            # under, and nothing else: it is what a writer types after
            # `shared-network-name`, and a range is a child of the subnet naming
            # no node of its own. Spelling it "<network>/<range>" produced a name
            # VyOS refuses -- a '/' is not a node name -- and one no lookup of a
            # running configuration finds, so a pool that hands out a range read
            # as a vacant seat. Which subnet a row is about is the `network`
            # column's job; the two columns together are the seat.
            for rng in (list(ranges.values()) or [None]):
                rng = rng or {}
                results.append({
                    'machine': machine_name, 'pool_name': net_name,
                    'interface': interface, 'network': subnet_cidr,
                    'range_low': rng.get('start', 'N/A'), 'range_high': rng.get('stop', 'N/A'),
                    'router': router, 'dns_servers': dns_servers, 'domain_name': domain_name,
                    'subnet_id': subnet_id, 'lease_seconds': lease_seconds,
                    'domain_search': domain_search,
                })

    return results



def parse(device):
    """Uniform entry point of the `dhcp` domain (see src/parser/README.md)."""
    return parse_fw_dhcp(device.content, source_path=device.config_path)


if __name__ == "__main__":
    import sys
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    entries = parse_fw_dhcp(data, source_path=file_path)
    header = f"{'Pool':<16} {'Interface':<12} {'Network':<18} {'Low':<16} {'High':<16} {'Router':<14} {'DNS'}"
    print(header)
    print("-" * len(header))
    for e in entries:
        print(f"{e['pool_name']:<16} {e['interface']:<12} {e['network']:<18} {e['range_low']:<16} "
              f"{e['range_high']:<16} {e['router']:<14} {e['dns_servers']}")
