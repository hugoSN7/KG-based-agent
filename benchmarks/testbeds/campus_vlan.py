"""One campus VLAN end to end: what builds its gateway side, and what takes it out everywhere.

The switch side of every VLAN is campus_fabric's: `fabric_commands` renders a switch
whole, the VLAN's trunks and access ports included. This module renders the rest of one
VLAN, and its withdrawal, from the same descriptor, so that the reference state and the
vlan_rollout scenario (scenarios/vlan/vlan_rollout.yaml) spell it the same way:

- its gateway side on the firewall (`gateway_commands`): the vif and its address, its
  zone, and the DHCP shared-network that leases its devices their reservations;
- its withdrawal (`switch_withdraw_commands`, `gateway_withdraw_commands`): every trunk
  stops carrying it, every access port in it goes back to its defaults (an access port
  of VLAN 1, no description), the VLAN leaves each switch's database, and the vif, its
  zone membership and its DHCP pool leave the firewall;
- the switch-side restore (`switch_restore_commands`): the VLAN, each trunk carrying it
  again, each access port as `campus_fabric` renders it. Only what the withdrawal took,
  so an MLAG aggregate's peer-link and domain are never rewritten.

Everything is read from the descriptor: the VLAN's segment (`vlan_id`, `cidr`), the
gateway's interface on it (`ipv4`, `zone`, `description`), the DHCP service's pools
(`name`, `subnet_id`), options (`dns_servers`, `domain_name`, `lease_seconds`), and each
device's pinned `mac` and declared address.
"""
from __future__ import annotations

import shlex
from ipaddress import ip_interface
from typing import Any

from .campus_fabric import access_port_lines, vlan_name


def _eos(target: str, command: str) -> dict[str, str]:
    return {"target": target, "mode": "eos_cli", "command": command}


def _vyos(target: str, command: str) -> dict[str, str]:
    return {"target": target, "mode": "vyos_cli", "command": command}


def vlan_segment(topology: dict[str, Any], segment: str) -> dict[str, Any]:
    """The descriptor's segment ``segment``, which must be a VLAN."""
    spec = topology["segments"].get(segment)
    if not spec or spec.get("type") != "vlan":
        raise ValueError(f"{segment}: not a VLAN segment of the descriptor")
    return spec


def vlan_switches(topology: dict[str, Any], segment: str) -> list[str]:
    """Every Arista switch that carries the VLAN, in name order: on a trunk whose tagged
    VLANs list it, or on an access port of its segment."""
    vlan_id = int(vlan_segment(topology, segment)["vlan_id"])
    segments = topology["segments"]
    carrying = set()
    for name, node in topology["nodes"].items():
        if node.get("kind") != "arista_ceos":
            continue
        for interface in (node.get("interfaces") or {}).values():
            spec = segments[interface["segment"]]
            if interface["segment"] == segment or (
                    spec.get("type") == "trunk" and vlan_id in [int(v) for v in spec.get("tagged_vlans", [])]):
                carrying.add(name)
    return sorted(carrying)


def _carrying_trunks(topology: dict[str, Any], segment: str, node: str) -> list[str]:
    """The ports of ``node`` that carry the VLAN tagged, in declaration order. The MLAG
    peer-link is not one of them: it carries every VLAN by its trunk group."""
    vlan_id = int(vlan_segment(topology, segment)["vlan_id"])
    segments = topology["segments"]
    return [
        name for name, interface in topology["nodes"][node]["interfaces"].items()
        if segments[interface["segment"]].get("type") == "trunk"
        and vlan_id in [int(v) for v in segments[interface["segment"]].get("tagged_vlans", [])]
    ]


def _access_ports(topology: dict[str, Any], segment: str, node: str) -> list[str]:
    """The ports of ``node`` that are access ports of the VLAN, in declaration order."""
    return [name for name, interface in topology["nodes"][node]["interfaces"].items()
            if interface["segment"] == segment]


def switch_withdraw_commands(topology: dict[str, Any], segment: str, node: str) -> list[dict[str, str]]:
    """What takes the VLAN out of ``node``, as EOS lines in one session: each trunk stops
    carrying it, each of its access ports goes back to its defaults, then the VLAN leaves
    the database."""
    if topology["nodes"][node].get("kind") != "arista_ceos":
        raise ValueError(f"{node}: campus_vlan withdraws a VLAN from arista_ceos switches only")
    vlan_id = int(vlan_segment(topology, segment)["vlan_id"])
    lines: list[str] = []
    for name in topology["nodes"][node]["interfaces"]:
        if name in _carrying_trunks(topology, segment, node):
            lines += [f"interface {name}", f"switchport trunk allowed vlan remove {vlan_id}"]
        elif name in _access_ports(topology, segment, node):
            lines.append(f"default interface {name}")
    lines.append(f"no vlan {vlan_id}")
    return [_eos(node, line) for line in lines]


def switch_restore_commands(topology: dict[str, Any], segment: str, node: str) -> list[dict[str, str]]:
    """What `switch_withdraw_commands` took, written back as the reference state has it:
    the VLAN and its name, each trunk carrying it again, each access port as
    `campus_fabric.fabric_commands` renders it."""
    vlan_id = int(vlan_segment(topology, segment)["vlan_id"])
    lines = [f"vlan {vlan_id}", f"name {vlan_name(vlan_id)}"]
    for name in _carrying_trunks(topology, segment, node):
        lines += [f"interface {name}", f"switchport trunk allowed vlan add {vlan_id}"]
    for name in _access_ports(topology, segment, node):
        lines += access_port_lines(topology, node, name)
    return [_eos(node, line) for line in lines]


def gateway_interface(topology: dict[str, Any], segment: str) -> tuple[str, str, dict[str, Any]]:
    """(node, interface, spec) of the VLAN's gateway: the one VyOS gateway interface on
    the segment, which is a vif of a trunk port or bond."""
    vlan_segment(topology, segment)
    found = [
        (name, interface, spec)
        for name, node in sorted(topology["nodes"].items())
        if node.get("kind") == "vyos" and "gateway" in (node.get("roles") or [])
        for interface, spec in (node.get("interfaces") or {}).items()
        if (spec or {}).get("segment") == segment
    ]
    if len(found) != 1:
        raise ValueError(f"{segment}: expected one VyOS gateway interface, found {len(found)}")
    node, interface, spec = found[0]
    if "." not in interface or not spec.get("ipv4"):
        raise ValueError(f"{segment}: the gateway {node} {interface} must be an addressed vif")
    return node, interface, spec


def _interface_path(interface: str) -> str:
    """`eth1.100` -> `interfaces ethernet eth1 vif 100`, `bond0.170` -> `interfaces bonding bond0 vif 170`."""
    port, vif = interface.split(".", 1)
    family = "bonding" if port.startswith("bond") else "ethernet"
    return f"interfaces {family} {port} vif {vif}"


def _dhcp_service(topology: dict[str, Any], node: str) -> dict[str, Any]:
    services = [spec for _name, spec in sorted((topology.get("services") or {}).items())
                if spec.get("application") == "dhcp" and spec.get("node") == node]
    if len(services) != 1:
        raise ValueError(f"{node}: expected one DHCP service, found {len(services)}")
    return services[0]


def dhcp_clients(topology: dict[str, Any], segment: str) -> list[str]:
    """The DHCP-addressed nodes of the VLAN that a pool of its gateway's DHCP service
    reserves an address for, in name order."""
    node, _interface, _spec = gateway_interface(topology, segment)
    pools = _dhcp_service(topology, node).get("pools") or {}
    members = vlan_segment(topology, segment).get("members") or []
    return sorted(
        member for member in members
        if (topology["nodes"].get(member) or {}).get("address_assignment") == "dhcp" and member in pools
    )


def _client_address(topology: dict[str, Any], segment: str, client: str):
    for spec in (topology["nodes"][client].get("interfaces") or {}).values():
        if spec.get("segment") == segment and spec.get("ipv4"):
            return ip_interface(spec["ipv4"])
    raise ValueError(f"{client}: no declared address on {segment}")


def dhcp_pools(topology: dict[str, Any], segment: str) -> list[str]:
    """The names of the shared-networks that lease the VLAN's devices, in name order."""
    node, _interface, _spec = gateway_interface(topology, segment)
    pools = _dhcp_service(topology, node).get("pools") or {}
    return sorted({str(pools[client]["name"]) for client in dhcp_clients(topology, segment)})


def gateway_interface_commands(topology: dict[str, Any], segment: str) -> list[dict[str, str]]:
    """The vif: its address and description."""
    node, interface, spec = gateway_interface(topology, segment)
    path = _interface_path(interface)
    lines = [f"set {path} address {spec['ipv4']}"]
    if spec.get("description"):
        lines.append(f"set {path} description {shlex.quote(str(spec['description']))}")
    return [_vyos(node, line) for line in lines]


def gateway_zone_commands(topology: dict[str, Any], segment: str) -> list[dict[str, str]]:
    """The vif's membership of its zone, when the descriptor gives it one."""
    node, interface, spec = gateway_interface(topology, segment)
    zone = spec.get("zone")
    return [_vyos(node, f"set firewall zone {zone} interface {interface}")] if zone else []


def gateway_dhcp_commands(topology: dict[str, Any], segment: str) -> list[dict[str, str]]:
    """The VLAN's DHCP shared-network: per pool its subnet's options, then a reservation
    per device, keyed on its pinned MAC. The fields are those of every campus LAN pool
    (subnet-id, default-router, name-server, domain-name, lease)."""
    node, _interface, spec = gateway_interface(topology, segment)
    service = _dhcp_service(topology, node)
    pools = service.get("pools") or {}
    router = str(ip_interface(spec["ipv4"]).ip)
    lines: list[str] = []
    written: set[str] = set()
    for client in dhcp_clients(topology, segment):
        pool = pools[client]
        address = _client_address(topology, segment, client)
        prefix = (f"set service dhcp-server shared-network-name {pool['name']} "
                  f"subnet {address.network}")
        if prefix not in written:
            written.add(prefix)
            lines.append(f"{prefix} subnet-id {pool['subnet_id']}")
            lines.append(f"{prefix} option default-router {router}")
            lines += [f"{prefix} option name-server {server}" for server in service.get("dns_servers") or []]
            if service.get("domain_name"):
                lines.append(f"{prefix} option domain-name {service['domain_name']}")
            if service.get("lease_seconds"):
                lines.append(f"{prefix} lease {service['lease_seconds']}")
        mac = topology["nodes"][client].get("mac")
        if not mac:
            raise ValueError(f"{client}: a reserved DHCP client needs its pinned mac")
        lines.append(f"{prefix} static-mapping {client} mac {mac}")
        lines.append(f"{prefix} static-mapping {client} ip-address {address.ip}")
    return [_vyos(node, line) for line in lines]


def gateway_commands(topology: dict[str, Any], segment: str) -> list[dict[str, str]]:
    """The VLAN's whole gateway side: the vif, its zone, its DHCP pool."""
    return (gateway_interface_commands(topology, segment)
            + gateway_zone_commands(topology, segment)
            + gateway_dhcp_commands(topology, segment))


def gateway_withdraw_commands(topology: dict[str, Any], segment: str) -> list[dict[str, str]]:
    """What takes the gateway side off the firewall, in one commit: the vif leaves its zone,
    its DHCP pools go, then the vif itself. A zone naming a deleted interface would not
    commit, hence all three together."""
    node, interface, spec = gateway_interface(topology, segment)
    lines = []
    if spec.get("zone"):
        lines.append(f"delete firewall zone {spec['zone']} interface {interface}")
    lines += [f"delete service dhcp-server shared-network-name {pool}" for pool in dhcp_pools(topology, segment)]
    lines.append(f"delete {_interface_path(interface)}")
    return [_vyos(node, line) for line in lines]

