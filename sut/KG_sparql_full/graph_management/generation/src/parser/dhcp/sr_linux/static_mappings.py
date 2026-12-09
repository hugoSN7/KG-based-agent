"""DHCP static allocations of a Nokia SR Linux switch (full_config.json).

SR Linux model:
  system.dhcp-server.network-instance[].dhcpv4.static-allocation.host[]{mac, ip-address}

The pool name follows dhcp/sr_linux/parser.py: `<instance>_<network>`, the
network being that of the allocation's own prefix. SR Linux keys a host on its
MAC and gives it no name, so the MAC is the host label here.
"""
import ipaddress
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parser import _as_list, _network_of, _unwrap  # noqa: E402


def parse_srl_static_mappings(config_data):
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
        static = _unwrap(dhcpv4.get("static-allocation"))
        for host in _as_list(static.get("host")):
            entry = _unwrap(host)
            prefix = str(entry.get("ip-address", ""))
            network = _network_of(prefix)
            if not network:
                continue
            mac = str(entry.get("mac", "N/A"))
            results.append({
                "machine": machine_name,
                "pool_name": f"{ni_name}_{network}",
                "network": network,
                "host": mac,
                "mac": mac,
                "ip_address": str(ipaddress.ip_interface(prefix).ip),
            })
    return results


def parse(device):
    """Uniform entry point of the `dhcp` domain, module `static_mappings`."""
    return parse_srl_static_mappings(device.full_config)
