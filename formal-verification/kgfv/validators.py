from __future__ import annotations

import ast
import ipaddress
import re
from collections import defaultdict
from typing import Any, Iterable

from .model import KnowledgeFacts, ValidationResult
from .logic.datatypes import normalize_action, parse_port_spec
from .rdfutil import evidence


KNOWN_QOS_PRIORITIES = {"low", "medium", "high", "strict-high", "best-effort"}
KNOWN_NAT_TYPES = {"source", "destination", "static"}
NAT_ADDRESS_CLASSES = {"AddressObject", "AddressGroup", "NetworkGroup"}


def run_all_validations(facts: KnowledgeFacts) -> ValidationResult:
    result = ValidationResult()
    _validate_topology(facts, result)
    _validate_interface_mapping(facts, result)
    _validate_ip_subnets(facts, result)
    _validate_routing(facts, result)
    _validate_firewall(facts, result)
    _validate_nat(facts, result)
    _validate_qos(facts, result)
    _validate_dhcp(facts, result)
    return result


def _label(facts: KnowledgeFacts, name: str, collection: dict[str, dict[str, Any]] | None = None) -> str:
    if collection and name in collection:
        return str(collection[name].get("label") or facts.labels.get(name) or name)
    return str(facts.labels.get(name) or name)


def _first(values: Iterable[str] | None) -> str | None:
    for value in values or []:
        return value
    return None


def _fail(
    result: ValidationResult,
    rule_id: str,
    message: str,
    ev: list[dict[str, str]] | None = None,
) -> None:
    result.add_finding("fail", rule_id, message, ev)


def _warn(
    result: ValidationResult,
    rule_id: str,
    message: str,
    ev: list[dict[str, str]] | None = None,
) -> None:
    result.add_finding("warn", rule_id, message, ev)


def _unknown(
    result: ValidationResult,
    rule_id: str,
    message: str,
    ev: list[dict[str, str]] | None = None,
) -> None:
    result.add_finding("unknown", rule_id, message, ev)


def _info(
    result: ValidationResult,
    rule_id: str,
    message: str,
    ev: list[dict[str, str]] | None = None,
) -> None:
    result.add_finding("info", rule_id, message, ev)


def _validate_topology(facts: KnowledgeFacts, result: ValidationResult) -> None:
    for intf, data in facts.l1_interfaces.items():
        owners = data.get("belongs_to", [])
        peers = sorted(set(data.get("wired_to", [])))

        if not owners:
            _fail(
                result,
                "TOPO_L1_MISSING_OWNER",
                f"L1 interface {intf} has no belongsTo chassis.",
                [evidence(intf, "belongsTo", "<missing>")],
            )
        elif len(owners) > 1:
            _warn(
                result,
                "TOPO_L1_MULTIPLE_OWNERS",
                f"L1 interface {intf} belongs to multiple chassis: {owners}.",
                [evidence(intf, "belongsTo", owner) for owner in owners],
            )
        else:
            result.pass_check()

        if len(peers) > 1:
            _fail(
                result,
                "TOPO_MULTI_ATTACHMENT",
                f"L1 interface {intf} is wired to multiple physical peers: {peers}.",
                [evidence(intf, "isWiredTo", peer) for peer in peers],
            )
            result.add_counterexample(
                "TOPO_MULTI_ATTACHMENT",
                "A physical L1 port is wired to several distinct peer ports.",
                {"interface": intf, "peer_candidates": peers},
            )
        else:
            result.pass_check()

        for peer in peers:
            if peer not in facts.l1_interfaces:
                _fail(
                    result,
                    "TOPO_UNKNOWN_PEER",
                    f"L1 interface {intf} is wired to unknown L1 interface {peer}.",
                    [evidence(intf, "isWiredTo", peer)],
                )
                continue

            if peer == intf:
                _fail(
                    result,
                    "TOPO_SELF_LINK",
                    f"L1 interface {intf} is wired to itself.",
                    [evidence(intf, "isWiredTo", peer)],
                )
            else:
                result.pass_check()

            peer_links = set(facts.l1_interfaces[peer].get("wired_to", []))
            if intf not in peer_links:
                _warn(
                    result,
                    "TOPO_ASYMMETRIC_LINK",
                    f"isWiredTo is not symmetric: {intf} points to {peer}, but the reverse triple is missing.",
                    [evidence(intf, "isWiredTo", peer)],
                )
            else:
                result.pass_check()

            intf_owner = _first(owners)
            peer_owner = facts.device_of_l1.get(peer)
            if intf_owner and peer_owner and intf_owner == peer_owner and intf != peer:
                _warn(
                    result,
                    "TOPO_SAME_CHASSIS_LINK",
                    f"L1 link {intf} <-> {peer} stays inside the same chassis {intf_owner}.",
                    [
                        evidence(intf, "belongsTo", intf_owner),
                        evidence(peer, "belongsTo", peer_owner),
                    ],
                )
            elif intf_owner and peer_owner:
                result.pass_check()


def _validate_interface_mapping(facts: KnowledgeFacts, result: ValidationResult) -> None:
    for l2, data in facts.l2_interfaces.items():
        managers = data.get("l2_managed_by", [])
        l1_refs = data.get("logically_bound_to", [])

        if not managers:
            _warn(
                result,
                "MAP_L2_MISSING_MANAGER",
                f"L2 interface {l2} has no l2ManagedBy OS.",
                [evidence(l2, "l2ManagedBy", "<missing>")],
            )
        for manager in managers:
            if manager not in facts.os_instances:
                _fail(
                    result,
                    "MAP_L2_UNKNOWN_MANAGER",
                    f"L2 interface {l2} references unknown OS {manager}.",
                    [evidence(l2, "l2ManagedBy", manager)],
                )
            else:
                result.pass_check()

        for l1 in l1_refs:
            if l1 not in facts.l1_interfaces:
                _fail(
                    result,
                    "MAP_L2_UNKNOWN_L1",
                    f"L2 interface {l2} is logically bound to unknown L1 interface {l1}.",
                    [evidence(l2, "logicallyBoundTo", l1)],
                )
                continue

            manager = _first(managers)
            manager_chassis = facts.device_of_os.get(manager or "")
            l1_chassis = facts.device_of_l1.get(l1)
            if manager_chassis and l1_chassis and manager_chassis != l1_chassis:
                _fail(
                    result,
                    "MAP_L2_L1_CHASSIS_MISMATCH",
                    f"L2 interface {l2} is managed by OS on {manager_chassis}, but bound L1 {l1} belongs to {l1_chassis}.",
                    [
                        evidence(l2, "l2ManagedBy", manager or "<missing>"),
                        evidence(l2, "logicallyBoundTo", l1),
                        evidence(l1, "belongsTo", l1_chassis),
                    ],
                )
            else:
                result.pass_check()

    for l3, data in facts.l3_interfaces.items():
        managers = data.get("l3_managed_by", [])
        l2_refs = data.get("bound_to_l2", [])

        if not managers:
            _warn(
                result,
                "MAP_L3_MISSING_MANAGER",
                f"L3 interface {l3} has no l3ManagedBy OS.",
                [evidence(l3, "l3ManagedBy", "<missing>")],
            )
        for manager in managers:
            if manager not in facts.os_instances:
                _fail(
                    result,
                    "MAP_L3_UNKNOWN_MANAGER",
                    f"L3 interface {l3} references unknown OS {manager}.",
                    [evidence(l3, "l3ManagedBy", manager)],
                )
            else:
                result.pass_check()

        for l2 in l2_refs:
            if l2 not in facts.l2_interfaces:
                _fail(
                    result,
                    "MAP_L3_UNKNOWN_L2",
                    f"L3 interface {l3} is bound to unknown L2 interface {l2}.",
                    [evidence(l3, "boundToL2", l2)],
                )
                continue

            l3_manager = _first(managers)
            l2_manager = _first(facts.l2_interfaces[l2].get("l2_managed_by", []))
            if l3_manager and l2_manager and l3_manager != l2_manager:
                _warn(
                    result,
                    "MAP_L3_L2_MANAGER_MISMATCH",
                    f"L3 interface {l3} is managed by {l3_manager}, but bound L2 {l2} is managed by {l2_manager}.",
                    [
                        evidence(l3, "l3ManagedBy", l3_manager),
                        evidence(l3, "boundToL2", l2),
                        evidence(l2, "l2ManagedBy", l2_manager),
                    ],
                )
            else:
                result.pass_check()


def _parse_ip(value: str) -> tuple[ipaddress._BaseAddress | None, str | None]:
    try:
        return ipaddress.ip_address(value), None
    except ValueError as exc:
        return None, str(exc)


def _parse_network(value: str) -> tuple[ipaddress._BaseNetwork | None, str | None]:
    try:
        return ipaddress.ip_network(value, strict=False), None
    except ValueError as exc:
        return None, str(exc)


def _validate_ip_subnets(facts: KnowledgeFacts, result: ValidationResult) -> None:
    parsed_subnets: dict[str, ipaddress._BaseNetwork] = {}
    for subnet, data in facts.subnets.items():
        label = _label(facts, subnet, facts.subnets)
        network, error = _parse_network(label)
        if network is None:
            _fail(
                result,
                "IP_INVALID_SUBNET",
                f"Subnet {subnet} has invalid CIDR label {label!r}: {error}.",
                [evidence(subnet, "rdfs:label", label)],
            )
        else:
            parsed_subnets[subnet] = network
            result.pass_check()

    parsed_ips: dict[str, ipaddress._BaseAddress] = {}
    ip_to_interfaces: dict[str, set[str]] = defaultdict(set)
    interface_to_ips: dict[str, set[str]] = defaultdict(set)

    for ip_name, data in facts.l3_addresses.items():
        ip_label = _label(facts, ip_name, facts.l3_addresses)
        address, error = _parse_ip(ip_label)
        if address is None:
            _fail(
                result,
                "IP_INVALID_ADDRESS",
                f"L3 address {ip_name} has invalid IP label {ip_label!r}: {error}.",
                [evidence(ip_name, "rdfs:label", ip_label)],
            )
            continue
        parsed_ips[ip_name] = address
        result.pass_check()

        attachments = data.get("ip_attached_to", [])
        if not attachments:
            _warn(
                result,
                "IP_MISSING_INTERFACE",
                f"L3 address {ip_name} is not attached to any L3 interface.",
                [evidence(ip_name, "ipAttachedTo", "<missing>")],
            )
        for intf in attachments:
            if intf not in facts.l3_interfaces:
                _fail(
                    result,
                    "IP_UNKNOWN_INTERFACE",
                    f"L3 address {ip_name} attaches to unknown L3 interface {intf}.",
                    [evidence(ip_name, "ipAttachedTo", intf)],
                )
            else:
                result.pass_check()
                ip_to_interfaces[ip_label].add(intf)
                interface_to_ips[intf].add(ip_label)

        memberships = data.get("ip_belongs_to_subnet", [])
        if not memberships:
            _warn(
                result,
                "IP_MISSING_SUBNET_MEMBERSHIP",
                f"L3 address {ip_name} has no ipBelongsToSubnet relation.",
                [evidence(ip_name, "ipBelongsToSubnet", "<missing>")],
            )
        for subnet in memberships:
            if subnet not in facts.subnets:
                _fail(
                    result,
                    "IP_UNKNOWN_SUBNET",
                    f"L3 address {ip_name} belongs to unknown subnet {subnet}.",
                    [evidence(ip_name, "ipBelongsToSubnet", subnet)],
                )
                continue
            network = parsed_subnets.get(subnet)
            if network and address not in network:
                _fail(
                    result,
                    "IP_SUBNET_MISMATCH",
                    f"IP {ip_label} is declared in subnet {_label(facts, subnet, facts.subnets)}, but it is outside that CIDR.",
                    [
                        evidence(ip_name, "rdfs:label", ip_label),
                        evidence(ip_name, "ipBelongsToSubnet", subnet),
                    ],
                )
            elif network:
                result.pass_check()

    # An address on several interfaces that are not MLAG peers is the
    # first-order rule IP_DUPLICATE_ASSIGNMENT (kgfv/rules/addressing.py); the
    # structural part only names the addresses MLAG peers share on purpose.
    for ip_label, interfaces in sorted(ip_to_interfaces.items()):
        if len(interfaces) > 1:
            shared_mlag_ids = _shared_mlag_ids(facts, interfaces)
            if shared_mlag_ids:
                _info(
                    result,
                    "IP_MLAG_SHARED_ADDRESS",
                    f"IP address {ip_label} is intentionally shared by MLAG peer SVIs {sorted(interfaces)}; common MLAG IDs: {sorted(shared_mlag_ids)}.",
                    [evidence(ip_label, "ipAttachedTo", intf) for intf in sorted(interfaces)]
                    + [evidence(intf, "through boundToL2/interfaceTaggedWithMlag", mlag) for intf in sorted(interfaces) for mlag in sorted(shared_mlag_ids)],
                )
                result.pass_check()

    for intf, ips in sorted(interface_to_ips.items()):
        if len(ips) > 1:
            _warn(
                result,
                "IP_MULTIPLE_ADDRESSES_ON_INTERFACE",
                f"L3 interface {intf} has multiple IP addresses: {sorted(ips)}.",
                [evidence(intf, "has-ip", ip) for ip in sorted(ips)],
            )
        else:
            result.pass_check()


def _shared_mlag_ids(facts: KnowledgeFacts, interfaces: set[str] | list[str]) -> set[str]:
    mlag_sets: list[set[str]] = []
    managers: set[str] = set()
    for intf in interfaces:
        l3 = facts.l3_interfaces.get(intf, {})
        managers.update(l3.get("l3_managed_by", []))
        ids = {
            mlag
            for l2 in l3.get("bound_to_l2", [])
            for mlag in facts.l2_interfaces.get(l2, {}).get("mlag_ids", [])
        }
        mlag_sets.append(ids)
    common = set.intersection(*mlag_sets) if mlag_sets and all(mlag_sets) else set()
    # A shared address on two interfaces managed by one OS is not MLAG peer
    # semantics even if both happen to reference the same local bundle ID.
    return common if len(managers) == len(list(interfaces)) and len(managers) > 1 else set()


def _connected_subnets_by_os(
    facts: KnowledgeFacts,
) -> dict[str, list[tuple[str, str, ipaddress._BaseNetwork]]]:
    parsed_subnets: dict[str, ipaddress._BaseNetwork] = {}
    for subnet, data in facts.subnets.items():
        network, _ = _parse_network(_label(facts, subnet, facts.subnets))
        if network:
            parsed_subnets[subnet] = network

    owners: dict[str, list[tuple[str, str, ipaddress._BaseNetwork]]] = defaultdict(list)
    for ip_name, ip_data in facts.l3_addresses.items():
        for intf in ip_data.get("ip_attached_to", []):
            managers = facts.l3_interfaces.get(intf, {}).get("l3_managed_by", [])
            for subnet in ip_data.get("ip_belongs_to_subnet", []):
                network = parsed_subnets.get(subnet)
                if not network:
                    continue
                for manager in managers:
                    owners[manager].append((intf, subnet, network))
    return owners


def _validate_routing(facts: KnowledgeFacts, result: ValidationResult) -> None:
    connected = _connected_subnets_by_os(facts)

    for table, data in facts.routing_tables.items():
        owners = data.get("routing_configured_on", [])
        if not owners:
            _warn(
                result,
                "ROUTE_TABLE_MISSING_OWNER",
                f"Routing table {table} has no routingConfiguredOn OS.",
                [evidence(table, "routingConfiguredOn", "<missing>")],
            )
        for owner in owners:
            if owner not in facts.os_instances:
                _fail(
                    result,
                    "ROUTE_TABLE_UNKNOWN_OWNER",
                    f"Routing table {table} references unknown OS {owner}.",
                    [evidence(table, "routingConfiguredOn", owner)],
                )
            else:
                result.pass_check()

    for route, data in facts.routes.items():
        tables = data.get("route_part_of_table", [])
        targets = data.get("route_target_subnet", [])
        next_hops = data.get("route_next_hop", [])
        exit_interfaces = data.get("route_exit_interface", [])

        if not tables:
            _fail(
                result,
                "ROUTE_MISSING_TABLE",
                f"Route {route} has no routePartOfTable.",
                [evidence(route, "routePartOfTable", "<missing>")],
            )
        for table in tables:
            if table not in facts.routing_tables:
                _fail(
                    result,
                    "ROUTE_UNKNOWN_TABLE",
                    f"Route {route} references unknown routing table {table}.",
                    [evidence(route, "routePartOfTable", table)],
                )
            else:
                result.pass_check()

        if not targets:
            _fail(
                result,
                "ROUTE_MISSING_TARGET",
                f"Route {route} has no routeTargetSubnet.",
                [evidence(route, "routeTargetSubnet", "<missing>")],
            )
        for target in targets:
            if target not in facts.subnets:
                _fail(
                    result,
                    "ROUTE_UNKNOWN_TARGET",
                    f"Route {route} targets unknown subnet {target}.",
                    [evidence(route, "routeTargetSubnet", target)],
                )
            else:
                result.pass_check()

        discard = any(str(v).strip().lower() == "true" for v in data.get("route_discard") or [])
        is_connected = any(str(v).strip().lower() == "connected" for v in data.get("route_protocol") or [])
        if is_connected and not next_hops and not exit_interfaces:
            # A connected route delivers on the device's own interface in the
            # target subnet: it needs an address there, not a next hop.
            device = facts.device_of_route.get(route)
            own = [
                a for a, ad in facts.l3_addresses.items()
                if set(ad.get("ip_belongs_to_subnet") or []) & set(targets)
                and any(facts.device_of_l3.get(i) == device for i in ad.get("ip_attached_to") or [])
            ]
            if own:
                result.pass_check()
            else:
                _warn(
                    result,
                    "ROUTE_MISSING_FORWARDING_HINT",
                    f"Connected route {route} targets {targets}, where {device or 'its device'} has no address.",
                    [evidence(route, "routeProtocol", "connected")] + [evidence(route, "routeTargetSubnet", t) for t in targets],
                )
        elif not next_hops and not exit_interfaces and not discard:
            _warn(
                result,
                "ROUTE_MISSING_FORWARDING_HINT",
                f"Route {route} has neither routeNextHop nor routeExitInterface.",
                [
                    evidence(route, "routeNextHop", "<missing>"),
                    evidence(route, "routeExitInterface", "<missing>"),
                ],
            )
        if next_hops and not exit_interfaces:
            _info(
                result,
                "ROUTE_MISSING_EXIT_INTERFACE",
                f"Route {route} has a next-hop but no routeExitInterface; the outbound interface can be inferred from the connected subnet containing the next-hop.",
                [evidence(route, "routeExitInterface", "<missing>")],
            )

        owner_oses: set[str] = set()
        for table in tables:
            owner_oses.update(facts.routing_tables.get(table, {}).get("routing_configured_on", []))

        for hop in next_hops:
            if hop not in facts.l3_addresses:
                _fail(
                    result,
                    "ROUTE_UNKNOWN_NEXT_HOP",
                    f"Route {route} references unknown next-hop IP object {hop}.",
                    [evidence(route, "routeNextHop", hop)],
                )
                continue

            hop_ip, _ = _parse_ip(_label(facts, hop, facts.l3_addresses))
            if hop_ip is None:
                continue

            if not owner_oses:
                continue

            reachable = False
            checked_any = False
            for owner in owner_oses:
                for _intf, _subnet, network in connected.get(owner, []):
                    checked_any = True
                    if hop_ip in network:
                        reachable = True
                        break
                if reachable:
                    break

            if checked_any and not reachable:
                _fail(
                    result,
                    "ROUTE_NEXT_HOP_UNREACHABLE",
                    f"Route {route} next-hop {_label(facts, hop, facts.l3_addresses)} is not inside any connected subnet of route owner(s) {sorted(owner_oses)}.",
                    [evidence(route, "routeNextHop", hop)],
                )
            elif checked_any:
                result.pass_check()


def _parse_scalar_list(values: list[str] | None) -> list[str]:
    parsed: list[str] = []
    for value in values or []:
        text = str(value).strip()
        if not text:
            continue
        try:
            literal = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            literal = text
        if isinstance(literal, (list, tuple, set)):
            parsed.extend(str(item).strip() for item in literal if str(item).strip())
        else:
            parsed.append(str(literal).strip())
    return parsed


def _validate_firewall(facts: KnowledgeFacts, result: ValidationResult) -> None:
    """Structural checks on each firewall rule.

    Packet-level analysis -- first-match conflicts, shadowing, contradictory or
    any-to-any rules -- is decided by Z3 in rules/firewall.py, per first-match list.
    """
    # fw_order must be unique within one first-match list: a ruleset, or the
    # zone pair of rules that belong to no ruleset.
    orders_by_list: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))

    for rule, data in facts.firewall_rules.items():
        from_zones = data.get("from_zone", [])
        to_zones = data.get("to_zone", [])
        actions = [item.lower() for item in _parse_scalar_list(data.get("fw_action"))]
        orders = _parse_scalar_list(data.get("fw_order"))

        # Zones come from fromZone/toZone, or from the ZonePairPolicy applying
        # the rule's ruleset (ruleInRuleset -> ^policyUsesRuleset). A rule whose
        # ruleset a HookPolicy applies is consulted at a traversal point
        # instead, and has no zone by design.
        hooked = bool(data.get("hooks"))
        if not from_zones and not hooked:
            _fail(
                result,
                "FW_MISSING_FROM_ZONE",
                f"Firewall rule {rule} has no source zone: no fromZone, and neither a ZonePairPolicy nor a HookPolicy applies its ruleset.",
                [evidence(rule, "ruleInRuleset", (data.get("ruleset") or ["<missing>"])[0])],
            )
        if not to_zones and not hooked:
            _fail(
                result,
                "FW_MISSING_TO_ZONE",
                f"Firewall rule {rule} has no destination zone: no toZone, and neither a ZonePairPolicy nor a HookPolicy applies its ruleset.",
                [evidence(rule, "ruleInRuleset", (data.get("ruleset") or ["<missing>"])[0])],
            )
        for ref in data.get("fw_port_objects") or []:
            specs = facts.port_objects.get(ref, {}).get("spec") or []
            if not specs or any(parse_port_spec(spec) is None for spec in specs):
                _fail(
                    result,
                    "FW_INVALID_PORT",
                    f"Firewall rule {rule} references port object {ref} without a readable port_spec ({specs}).",
                    [evidence(ref, "port_spec", spec) for spec in specs] or [evidence(ref, "port_spec", "<missing>")],
                )
            else:
                result.pass_check()
        if not actions:
            _fail(
                result,
                "FW_MISSING_ACTION",
                f"Firewall rule {rule} has no fw_action.",
                [evidence(rule, "fw_action", "<missing>")],
            )

        for zone in from_zones:
            if zone not in facts.security_zones:
                _fail(
                    result,
                    "FW_UNKNOWN_FROM_ZONE",
                    f"Firewall rule {rule} references unknown fromZone {zone}.",
                    [evidence(rule, "fromZone", zone)],
                )
            else:
                result.pass_check()
        for zone in to_zones:
            if zone not in facts.security_zones:
                _fail(
                    result,
                    "FW_UNKNOWN_TO_ZONE",
                    f"Firewall rule {rule} references unknown toZone {zone}.",
                    [evidence(rule, "toZone", zone)],
                )
            else:
                result.pass_check()

        for action in actions:
            if normalize_action(action) is None:
                _fail(
                    result,
                    "FW_UNKNOWN_ACTION",
                    f"Firewall rule {rule} has unknown action {action!r}.",
                    [evidence(rule, "fw_action", action)],
                )
            else:
                result.pass_check()

        if not orders:
            _unknown(
                result,
                "FW_MISSING_ORDER",
                f"Firewall rule {rule} has no fw_order, so first-match behavior cannot be proven.",
                [evidence(rule, "fw_order", "<missing>")],
            )
        parsed_orders: list[int] = []
        for raw in orders:
            try:
                parsed_orders.append(int(raw))
            except ValueError:
                _fail(
                    result,
                    "FW_INVALID_ORDER",
                    f"Firewall rule {rule} has non-integer fw_order {raw!r}.",
                    [evidence(rule, "fw_order", raw)],
                )

        lists = data.get("ruleset") or [f"{f}->{t}" for f in from_zones for t in to_zones]
        for key in lists:
            for order in parsed_orders:
                orders_by_list[key][order].append(rule)

    for key, order_map in sorted(orders_by_list.items()):
        for order, rules in sorted(order_map.items()):
            if len(rules) > 1:
                _fail(
                    result,
                    "FW_DUPLICATE_ORDER",
                    f"Firewall rule list {key} has multiple rules at order {order}: {sorted(rules)}.",
                    [evidence(rule, "fw_order", str(order)) for rule in sorted(rules)],
                )


def _validate_nat(facts: KnowledgeFacts, result: ValidationResult) -> None:
    for rule, data in facts.nat_rules.items():
        path_gaps: list[tuple[str, str]] = []
        nat_types = [item.lower() for item in _parse_scalar_list(data.get("nat_type"))]
        if not nat_types:
            _fail(
                result,
                "NAT_MISSING_TYPE",
                f"NAT rule {rule} has no nat_type.",
                [evidence(rule, "nat_type", "<missing>")],
            )
        for nat_type in nat_types:
            if nat_type not in KNOWN_NAT_TYPES:
                _fail(
                    result,
                    "NAT_UNKNOWN_TYPE",
                    f"NAT rule {rule} has unknown nat_type {nat_type!r}.",
                    [evidence(rule, "nat_type", nat_type)],
                )
            else:
                result.pass_check()

        # Zones and subnets are how a NAT rule used to say where it applies. The
        # network-management ontology has since retired all four of these predicates
        # with `owl:deprecated true` and moved the attachment onto interfaces and
        # address objects, so a rule that omits them is conforming, not incomplete.
        # Demanding them made every graph with a NAT rule carry a fixed floor of
        # failures -- 15 of them on the firewall topology -- which buried the findings
        # that were real. They are still checked where a graph carries them, so an
        # older export keeps its dangling references reported.
        deprecated_object_fields = {
            "nat_from_zone": ("natFromZone", facts.security_zones),
            "nat_to_zone": ("natToZone", facts.security_zones),
            "nat_source_subnet": ("natSourceSubnet", facts.subnets),
        }
        for field, (predicate, collection) in deprecated_object_fields.items():
            values = data.get(field, [])
            if not values:
                result.pass_check()
            for value in values:
                if value not in collection:
                    path_gaps.append((predicate, value))
                    _unknown(
                        result,
                        "NAT_UNKNOWN_REFERENCE",
                        f"NAT rule {rule} references {predicate} object {value}, but it is not a typed object in the corresponding KG collection; effective NAT path cannot be proven.",
                        [evidence(rule, predicate, value)],
                    )
                else:
                    result.pass_check()

        # The current ontology attaches a NAT rule through address objects and
        # its outbound interface; each reference must resolve to a KG entity of
        # the expected type, or the rule cannot be placed on any path.
        current_object_fields = {
            "nat_source_objects": ("natSourceAddress", NAT_ADDRESS_CLASSES),
            "nat_destination_objects": ("natDestinationAddress", NAT_ADDRESS_CLASSES),
            "nat_outbound_interface": ("natOutboundInterface", {"L3Interface"}),
        }
        for field, (predicate, classes) in current_object_fields.items():
            for value in data.get(field, []):
                if classes & set(facts.types.get(value, [])):
                    result.pass_check()
                    continue
                path_gaps.append((predicate, value))
                _fail(
                    result,
                    "NAT_UNKNOWN_REFERENCE",
                    f"NAT rule {rule} references {predicate} {value}, which is not typed as {' or '.join(sorted(classes))} in the KG.",
                    [evidence(rule, predicate, value)],
                )

        if not data.get("has_nat_action") and not data.get("nat_action"):
            _fail(
                result,
                "NAT_MISSING_ACTION",
                f"NAT rule {rule} has neither hasNATAction nor nat_action.",
                [
                    evidence(rule, "hasNATAction", "<missing>"),
                    evidence(rule, "nat_action", "<missing>"),
                ],
            )
        for action in data.get("has_nat_action", []):
            if action not in facts.nat_actions:
                _fail(
                    result,
                    "NAT_UNKNOWN_ACTION",
                    f"NAT rule {rule} references unknown NAT action {action}.",
                    [evidence(rule, "hasNATAction", action)],
                )
            else:
                result.pass_check()

        for subnet in data.get("nat_destination_subnet", []):
            if subnet not in facts.subnets:
                path_gaps.append(("natDestinationSubnet", subnet))
                _unknown(
                    result,
                    "NAT_UNKNOWN_REFERENCE",
                    f"NAT rule {rule} references natDestinationSubnet {subnet}, but that resource is not typed as a Subnet in the KG.",
                    [evidence(rule, "natDestinationSubnet", subnet)],
                )
            else:
                result.pass_check()

        if path_gaps:
            _unknown(
                result,
                "NAT_EFFECTIVE_PATH_UNKNOWN",
                f"NAT rule {rule} cannot be connected to a complete ingress/egress L3 path using explicit KG facts.",
                [evidence(rule, predicate, value) for predicate, value in path_gaps],
            )


def _parse_percent(value: str) -> tuple[float | None, bool]:
    text = value.strip().lower()
    if text == "remainder":
        return None, True
    if not text.endswith("%"):
        return None, False
    try:
        percentage = float(text[:-1])
    except ValueError:
        return None, False
    return percentage, 0 <= percentage <= 100


def _is_bandwidth_label(value: str) -> bool:
    return bool(
        re.fullmatch(
            r"\d+(?:\.\d+)?\s*(?:bps|kbps|mbps|gbps|tbps|kbit|mbit|gbit|tbit|k|m|g|t)",
            value.strip().lower(),
        )
    )


def _validate_qos(facts: KnowledgeFacts, result: ValidationResult) -> None:
    rates_by_shaping: dict[str, list[tuple[str, str]]] = defaultdict(list)

    for rule, data in facts.qos_rules.items():
        activated_l2 = data.get("activated_on_l2", [])
        activated_l3 = data.get("activated_on_l3", [])
        if not activated_l2 and not activated_l3:
            _fail(
                result,
                "QOS_MISSING_ACTIVATION_TARGET",
                f"QoS rule {rule} has neither activatedOnL2 nor activatedOnL3.",
                [
                    evidence(rule, "activatedOnL2", "<missing>"),
                    evidence(rule, "activatedOnL3", "<missing>"),
                ],
            )
        for intf in activated_l2:
            if intf not in facts.l2_interfaces:
                _fail(
                    result,
                    "QOS_UNKNOWN_L2_TARGET",
                    f"QoS rule {rule} activates on unknown L2 interface {intf}.",
                    [evidence(rule, "activatedOnL2", intf)],
                )
            else:
                result.pass_check()
        for intf in activated_l3:
            if intf not in facts.l3_interfaces:
                _fail(
                    result,
                    "QOS_UNKNOWN_L3_TARGET",
                    f"QoS rule {rule} activates on unknown L3 interface {intf}.",
                    [evidence(rule, "activatedOnL3", intf)],
                )
            else:
                result.pass_check()

        if not data.get("apply_to"):
            _warn(
                result,
                "QOS_MISSING_DISCRIMINANT",
                f"QoS rule {rule} has no applyTo discriminant.",
                [evidence(rule, "applyTo", "<missing>")],
            )

        for priority_ref in data.get("set_priority", []):
            priority = _label(facts, priority_ref).lower()
            numeric_priority = priority.isdigit() and 0 <= int(priority) <= 7
            if priority not in KNOWN_QOS_PRIORITIES and not numeric_priority:
                _fail(
                    result,
                    "QOS_INVALID_PRIORITY",
                    f"QoS rule {rule} references invalid priority label {priority!r}.",
                    [evidence(rule, "setPriority", priority_ref)],
                )
            else:
                result.pass_check()

        if not data.get("set_transmit_rate"):
            _warn(
                result,
                "QOS_MISSING_TRANSMIT_RATE",
                f"QoS rule {rule} has no setTransmitRate.",
                [evidence(rule, "setTransmitRate", "<missing>")],
            )
        for rate_ref in data.get("set_transmit_rate", []):
            rate = _label(facts, rate_ref).lower()
            _percent, ok = _parse_percent(rate)
            if not ok:
                _fail(
                    result,
                    "QOS_INVALID_TRANSMIT_RATE",
                    f"QoS rule {rule} references invalid transmit rate label {rate!r}; expected percentage or 'remainder'.",
                    [evidence(rule, "setTransmitRate", rate_ref)],
                )
            else:
                result.pass_check()
            shaping_key = ",".join(data.get("enforce_shaping_rate", [])) or "<no-shaping-rate>"
            rates_by_shaping[shaping_key].append((rule, rate))

        for shaping_ref in data.get("enforce_shaping_rate", []):
            shaping = _label(facts, shaping_ref).lower()
            if not (_is_bandwidth_label(shaping) or _parse_percent(shaping)[1]):
                _fail(
                    result,
                    "QOS_INVALID_SHAPING_RATE",
                    f"QoS rule {rule} references invalid shaping rate label {shaping!r}.",
                    [evidence(rule, "enforceShapingRate", shaping_ref)],
                )
            else:
                result.pass_check()

    for shaping, rates in sorted(rates_by_shaping.items()):
        percentage_sum = 0.0
        remainders = 0
        for _rule, rate in rates:
            percent, ok = _parse_percent(rate)
            if not ok:
                continue
            if percent is None:
                remainders += 1
            else:
                percentage_sum += percent

        if percentage_sum > 100:
            _warn(
                result,
                "QOS_PERCENT_SUM_EXCEEDS_100",
                f"QoS transmit rates for shaping bucket {shaping} sum to {percentage_sum}%. This is infeasible if the values are guaranteed shares, but the KG does not state whether they are guarantees, ceilings, or weights.",
                [evidence(rule, "setTransmitRate", rate) for rule, rate in rates],
            )
            result.add_counterexample(
                "QOS_PERCENT_SUM_EXCEEDS_100",
                "The guaranteed-share interpretation exceeds the shaping bucket capacity.",
                {
                    "shaping_bucket": shaping,
                    "rates": {rule: rate for rule, rate in rates},
                    "sum_percent": percentage_sum,
                    "interpretation": "conditional: transmit rates are guaranteed shares",
                },
            )
        elif remainders > 1:
            _warn(
                result,
                "QOS_MULTIPLE_REMAINDER_RATES",
                f"QoS shaping bucket {shaping} has multiple 'remainder' transmit rates.",
                [evidence(rule, "setTransmitRate", rate) for rule, rate in rates],
            )
        else:
            result.pass_check()


def _validate_dhcp(facts: KnowledgeFacts, result: ValidationResult) -> None:
    parsed_subnets: dict[str, ipaddress._BaseNetwork] = {}
    for name in facts.subnets:
        network, _ = _parse_network(_label(facts, name, facts.subnets))
        if network is not None:
            parsed_subnets[name] = network

    static_ips = {
        address
        for name in facts.l3_addresses
        for address in [_parse_ip(_label(facts, name, facts.l3_addresses))[0]]
        if address is not None
    }

    for service, data in facts.dhcp_services.items():
        pools = data.get("managed_pools", [])
        if not pools:
            _fail(result, "DHCP_SERVICE_MISSING_POOL", f"DHCP service {service} manages no pool.", [evidence(service, "managesPool", "<missing>")])
        for pool in pools:
            if pool not in facts.dhcp_pools:
                _fail(result, "DHCP_SERVICE_UNKNOWN_POOL", f"DHCP service {service} references unknown pool {pool}.", [evidence(service, "managesPool", pool)])
            else:
                result.pass_check()

    for pool, data in facts.dhcp_pools.items():
        subnets = [(name, parsed_subnets[name]) for name in data.get("managed_subnets", []) if name in parsed_subnets]
        lows = [_parse_ip(value)[0] for value in data.get("range_low", [])]
        highs = [_parse_ip(value)[0] for value in data.get("range_high", [])]
        gateways = [
            (ref, _parse_ip(_label(facts, ref, facts.l3_addresses))[0])
            for ref in data.get("default_gateways", [])
            if ref in facts.l3_addresses
        ]

        if not subnets or not lows or not highs:
            _fail(
                result,
                "DHCP_POOL_INCOMPLETE",
                f"DHCP pool {pool} needs managed subnet(s), low range(s), and high range(s).",
                [evidence(pool, "DHCP fields", "incomplete")],
            )
            continue

        assignments: list[tuple[ipaddress._BaseNetwork, ipaddress._BaseAddress, ipaddress._BaseAddress]] = []
        for subnet_name, network in subnets:
            subnet_lows = [value for value in lows if value is not None and value in network]
            subnet_highs = [value for value in highs if value is not None and value in network]
            if len(subnet_lows) != 1 or len(subnet_highs) != 1:
                _fail(
                    result,
                    "DHCP_RANGE_SUBNET_AMBIGUOUS",
                    f"DHCP pool {pool} cannot uniquely pair a low/high range with subnet {_label(facts, subnet_name, facts.subnets)}.",
                    [evidence(pool, "managesSubnet", subnet_name)],
                )
                continue
            low, high = subnet_lows[0], subnet_highs[0]
            assignments.append((network, low, high))
            if int(low) > int(high):
                _fail(result, "DHCP_RANGE_REVERSED", f"DHCP pool {pool} has low address {low} after high address {high}.", [evidence(pool, "dhcp_range_low/high", f"{low}-{high}")])
            else:
                result.pass_check()
            collisions = sorted(str(value) for value in static_ips if low <= value <= high)
            if collisions:
                _fail(
                    result,
                    "DHCP_RANGE_STATIC_COLLISION",
                    f"DHCP pool {pool} range {low}-{high} includes static KG address(es) {collisions}.",
                    [evidence(pool, "dynamic range contains static", value) for value in collisions],
                )
            else:
                result.pass_check()

            matching_gateways = [(ref, value) for ref, value in gateways if value is not None and value in network]
            if len(matching_gateways) != 1:
                _fail(
                    result,
                    "DHCP_GATEWAY_SUBNET_MISMATCH",
                    f"DHCP pool {pool} does not have exactly one default gateway in {network}.",
                    [evidence(pool, "assignsDefaultGateway", ref) for ref, _ in gateways],
                )
            elif low <= matching_gateways[0][1] <= high:
                _fail(
                    result,
                    "DHCP_GATEWAY_IN_DYNAMIC_RANGE",
                    f"DHCP gateway {matching_gateways[0][1]} lies inside dynamic range {low}-{high}.",
                    [evidence(pool, "assignsDefaultGateway", matching_gateways[0][0])],
                )
            else:
                result.pass_check()

        for index, (net_a, low_a, high_a) in enumerate(assignments):
            for net_b, low_b, high_b in assignments[index + 1 :]:
                if max(int(low_a), int(low_b)) <= min(int(high_a), int(high_b)):
                    _fail(
                        result,
                        "DHCP_POOL_OVERLAP",
                        f"DHCP pool {pool} has overlapping dynamic ranges {low_a}-{high_a} and {low_b}-{high_b}.",
                        [evidence(pool, "overlapping ranges", f"{net_a} / {net_b}")],
                    )
