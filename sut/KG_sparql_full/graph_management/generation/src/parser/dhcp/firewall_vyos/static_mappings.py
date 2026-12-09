"""DHCP static mappings of a VyOS firewall (full_config.json).

VyOS model:
  service.dhcp-server.shared-network-name.<NAME>.subnet.<CIDR>.static-mapping.<HOST>
      = { mac, ip-address }

The pool name follows dhcp/firewall_vyos/parser.py exactly -- the
shared-network node, ranges excluded -- so a reservation attaches to the pool
individual the pools export creates and to nothing else.
"""


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


def parse_fw_static_mappings(json_data):
    machine_name = json_data.get("machine", "N/A")
    data_root = json_data.get("data", json_data)
    shared = data_root.get("service", {}).get("dhcp-server", {}).get("shared-network-name", {})
    results = []
    for net_name, net_cfg in (shared or {}).items():
        for subnet_cidr, subnet in (net_cfg or {}).get("subnet", {}).items():
            subnet = subnet or {}
            mappings = subnet.get("static-mapping", {}) or {}
            # One row per reservation the subnet holds. The ranges beside them
            # are not pools of their own, and repeating a reservation once per
            # range stated the same `static-mapping user1` as several.
            for host, mapping in mappings.items():
                mapping = mapping or {}
                results.append({
                    "machine": machine_name,
                    "pool_name": net_name,
                    "network": subnet_cidr,
                    "host": host,
                    # As the device spells them: a MAC in lower case here is
                    # the configuration's own spelling.
                    "mac": str(mapping.get("mac", "N/A")),
                    "ip_address": str(mapping.get("ip-address", "N/A")),
                })
    return results


def parse(device):
    """Uniform entry point of the `dhcp` domain, module `static_mappings`."""
    return parse_fw_static_mappings(device.full_config)
