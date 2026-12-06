#!/usr/bin/env python3
"""DHCP pools of a Nokia SR Linux switch (JSON-RPC, native YANG).

Counterpart of dhcp/firewall_vyos/parser.py for SR Linux, feeding the same
dhcp_pools.csv. Read from the *running* datastore (`full_config.json`): the DHCP
server is configuration, and the five state paths the collector fetches into
`operational_data.json` do not cover /system/dhcp-server.

SR Linux model:
  system.dhcp-server.network-instance[].dhcpv4 = {
    admin-state, options{dns-server[], domain-name, lease-time},
    static-allocation.host[]{mac, ip-address, options{router, lease-time}} }

There is no range here: the lab allocates statically, one host per subnet. The
pool is therefore rebuilt per subnet — the network from the `ip-address` prefix
of the allocations, the gateway from their `options router` — and range_low /
range_high stay "N/A", which morph-kgc drops (na_values) rather than turning
into a range that was never configured.

Columns kept: machine, pool_name, interface, network,
  range_low, range_high, router, dns_servers, domain_name
"""
import ipaddress


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-system:system' -> 'system'."""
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


def _network_of(prefix):
    """Network of an allocation prefix: '10.10.10.10/24' -> '10.10.10.0/24'."""
    try:
        return str(ipaddress.ip_interface(prefix).network)
    except ValueError:
        return None


def parse_srl_dhcp(config_data):
    """DHCP pools of an SR Linux switch, from full_config.json.

    One row per (network-instance, subnet). A device with the DHCP server
    disabled returns nothing: the leaves of this lab only relay, and a pool
    exported for them would attribute to the relay the options the server
    actually hands out.
    """
    machine_name = config_data.get("machine", "N/A")
    system = _unwrap(_unwrap(config_data.get("data")).get("system"))
    dhcp = _unwrap(system.get("dhcp-server"))

    if not dhcp or dhcp.get("admin-state") != "enable":
        return []

    results = []
    for instance in _as_list(dhcp.get("network-instance")):
        inst = _unwrap(instance)
        ni_name = inst.get("name", "N/A")
        dhcpv4 = _unwrap(inst.get("dhcpv4"))
        if dhcpv4.get("admin-state") != "enable":
            continue

        options = _unwrap(dhcpv4.get("options"))
        dns_servers = ",".join(str(s) for s in _as_list(options.get("dns-server"))) or "N/A"
        domain_name = options.get("domain-name", "N/A")

        # Grouped by subnet rather than emitted per host: the pool is what the
        # ontology models (managesSubnet, assignsDefaultGateway), and the four
        # allocations of this lab sit in four distinct subnets anyway.
        pools = {}
        static = _unwrap(dhcpv4.get("static-allocation"))
        for host in _as_list(static.get("host")):
            entry = _unwrap(host)
            network = _network_of(str(entry.get("ip-address", "")))
            if not network:
                continue
            router = _unwrap(entry.get("options")).get("router", "N/A")
            pools.setdefault(network, router)

        for network, router in pools.items():
            results.append({
                "machine": machine_name,
                "pool_name": f"{ni_name}_{network}",
                # The SR Linux server is global to the network-instance, not
                # bound to an interface the way a VyOS shared-network is.
                "interface": "N/A",
                "network": network,
                "range_low": "N/A",
                "range_high": "N/A",
                "router": router,
                "dns_servers": dns_servers,
                "domain_name": domain_name,
                # Kea's subnet identifier is a VyOS notion; the lease is the
                # instance's, stated once for every subnet it serves.
                "subnet_id": "N/A",
                "lease_seconds": str(options.get("lease-time", "N/A")),
                "domain_search": "N/A",
            })

    return results


def parse(device):
    """Uniform entry point of the `dhcp` domain (see src/parser/README.md).

    `full_config` rather than `content`: the latter is operational_data.json for
    an SR Linux node, which holds no DHCP server configuration.
    """
    return parse_srl_dhcp(device.full_config)
