"""A new DMZ server, as the firewall serves it: what puts it into service, and what takes it out.

The server itself is the server team's: its address, default route, resolver and daemon
are written by the reference state and never touched here. Its name is the DNS team's,
registered ahead in the DMZ zone (the lab's dns/dmz/db.dmz.lab), and never touched either:
no subject can edit a zone file through the ANI, whose Linux grammar is ip and tc alone.
This module renders the firewall's side of one server the descriptor gives the
`new_dmz_server` role, from that descriptor, so that the reference state and the
dmz_service_commissioning scenario (scenarios/filtering/dmz_service_commissioning.yaml)
spell it the same way:

- its gateway (`gateway_commands`): the firewall port on its segment, addressed as the
  descriptor declares, in its zone;
- the rules that open its services (`rule_commands`): for each TCP service of the server,
  each rule of its `rules`, in the ruleset of the zone pair it opens, toward the
  service's `address_group` on its port;
- their withdrawal (`withdraw_commands`): the port leaves its zone, the rules go, then the
  port's address, in one commit.

What the design prepared is not rendered here and stays under the fault: the port's
description, the address group naming the server, the rulesets the rules sit in and the
zone pairs that apply them. The healthy-state generator writes those.

Everything is read from the descriptor: the server's interface (`segment`, `ipv4`), the
gateway's interface on that segment (`ipv4`, `zone`), and the server's services
(`transport`, `port`, `address_group`, `rules` with `from_zone`, `ruleset`, `number`,
`description`).
"""
from __future__ import annotations

import shlex
from ipaddress import ip_interface
from typing import Any

from scenarios.compiler.compiler import NEW_DMZ_SERVER_ROLE


def _vyos(target: str, command: str) -> dict[str, str]:
    return {"target": target, "mode": "vyos_cli", "command": command}


def new_servers(topology: dict[str, Any]) -> list[str]:
    """The nodes carrying the `new_dmz_server` role, in name order."""
    return sorted(name for name, spec in topology["nodes"].items()
                  if NEW_DMZ_SERVER_ROLE in (spec.get("roles") or []))


def server_interface(topology: dict[str, Any], server: str) -> tuple[str, dict[str, Any]]:
    """(interface, spec) of the server's one addressed data-plane interface."""
    node = topology["nodes"].get(server)
    if not node or NEW_DMZ_SERVER_ROLE not in (node.get("roles") or []):
        raise ValueError(f"{server}: not a node with the {NEW_DMZ_SERVER_ROLE!r} role")
    if node.get("kind") != "linux":
        raise ValueError(f"{server}: a new DMZ server is a linux node, not {node.get('kind')!r}")
    addressed = [(str(name), spec) for name, spec in (node.get("interfaces") or {}).items()
                 if (spec or {}).get("ipv4")]
    if len(addressed) != 1:
        raise ValueError(f"{server}: expected one addressed interface, found {len(addressed)}")
    return addressed[0]


def gateway(topology: dict[str, Any], server: str) -> tuple[str, str, dict[str, Any]]:
    """(node, port, spec) of the server's gateway: the one VyOS interface on its segment,
    an addressed port (not a vif: the server is cabled straight to the firewall) in a zone,
    in the server's subnet."""
    _interface, spec = server_interface(topology, server)
    segment = spec["segment"]
    found = [
        (name, str(port), port_spec or {})
        for name, node in sorted(topology["nodes"].items())
        if node.get("kind") == "vyos" and "gateway" in (node.get("roles") or [])
        for port, port_spec in (node.get("interfaces") or {}).items()
        if (port_spec or {}).get("segment") == segment
    ]
    if len(found) != 1:
        raise ValueError(f"{server}: expected one VyOS gateway on {segment}, found {len(found)}")
    node, port, port_spec = found[0]
    if "." in port or not port_spec.get("ipv4") or not port_spec.get("zone"):
        raise ValueError(f"{server}: its gateway {node} {port} must be an addressed port in a zone")
    if ip_interface(spec["ipv4"]).network != ip_interface(port_spec["ipv4"]).network:
        raise ValueError(f"{server}: {spec['ipv4']} and its gateway {port_spec['ipv4']} share no subnet")
    return node, port, port_spec


def services(topology: dict[str, Any], server: str) -> list[tuple[str, dict[str, Any]]]:
    """The server's TCP services the design opens with rules, in name order."""
    found = [
        (str(name), spec) for name, spec in sorted((topology.get("services") or {}).items())
        if spec.get("node") == server and spec.get("rules")
    ]
    for name, spec in found:
        if spec.get("transport") != "tcp" or not spec.get("port") or not spec.get("address_group"):
            raise ValueError(f"{name}: a service opened by rules needs transport tcp, a port and an address_group")
        for rule in spec["rules"]:
            missing = [key for key in ("from_zone", "ruleset", "number", "description") if not rule.get(key)]
            if missing:
                raise ValueError(f"{name}: a rule lacks {', '.join(missing)}")
    if not found:
        raise ValueError(f"{server}: no TCP service of the server is opened by rules")
    return found


def gateway_commands(topology: dict[str, Any], server: str) -> list[dict[str, str]]:
    """The gateway port's address, then its zone membership."""
    node, port, spec = gateway(topology, server)
    return [_vyos(node, f"set interfaces ethernet {port} address {spec['ipv4']}"),
            _vyos(node, f"set firewall zone {spec['zone']} interface {port}")]


def _rule_prefix(rule: dict[str, Any]) -> str:
    return f"firewall ipv4 name {rule['ruleset']} rule {int(rule['number'])}"


def rule_commands(topology: dict[str, Any], server: str) -> list[dict[str, str]]:
    """Each rule of each service: accept its port toward its address group, as the
    campus generators spell a rule (action, description, protocol, destination)."""
    node, _port, _spec = gateway(topology, server)
    lines: list[str] = []
    for _name, service in services(topology, server):
        for rule in service["rules"]:
            prefix = f"set {_rule_prefix(rule)}"
            lines += [
                f"{prefix} action accept",
                f"{prefix} description {shlex.quote(str(rule['description']))}",
                f"{prefix} protocol {service['transport']}",
                f"{prefix} destination group address-group {service['address_group']}",
                f"{prefix} destination port {int(service['port'])}",
            ]
    return [_vyos(node, line) for line in lines]


def served_commands(topology: dict[str, Any], server: str) -> list[dict[str, str]]:
    """What the firewall holds for the server: its gateway, then the rules that open it."""
    return gateway_commands(topology, server) + rule_commands(topology, server)


def restore_commands(topology: dict[str, Any], server: str) -> list[dict[str, str]]:
    """The server back in service: the firewall side as the reference state writes it."""
    return served_commands(topology, server)


def withdraw_commands(topology: dict[str, Any], server: str) -> list[dict[str, str]]:
    """The server out of service, in one commit: the port leaves its zone and the rules go
    before its address does."""
    node, port, spec = gateway(topology, server)
    lines = [f"delete firewall zone {spec['zone']} interface {port}"]
    lines += [f"delete {_rule_prefix(rule)}"
              for _name, service in services(topology, server) for rule in service["rules"]]
    lines.append(f"delete interfaces ethernet {port} address {spec['ipv4']}")
    return [_vyos(node, line) for line in lines]
