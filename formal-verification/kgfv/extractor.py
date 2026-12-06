from __future__ import annotations

from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import RDF, RDFS

from .model import KnowledgeFacts
from .rdfutil import (
    configure_vocabulary,
    label_for,
    literal_text,
    local_name,
    names,
    prop_uri,
    type_uri,
)


def _resources_of_type(graph: Graph, class_name: str) -> list[URIRef]:
    return sorted(
        (s for s in graph.subjects(RDF.type, type_uri(class_name)) if isinstance(s, URIRef)),
        key=local_name,
    )


def _objects(graph: Graph, subject: URIRef, prop_name: str) -> list[str]:
    return names(graph.objects(subject, prop_uri(prop_name)))


def _literals(graph: Graph, subject: URIRef, prop_name: str) -> list[str]:
    return [literal_text(o) for o in graph.objects(subject, prop_uri(prop_name))]


def _subjects(graph: Graph, prop_name: str, obj: URIRef) -> list[str]:
    return names(graph.subjects(prop_uri(prop_name), obj))


def _label_dict(graph: Graph) -> dict[str, str]:
    labels: dict[str, str] = {}
    for subject, _, label in graph.triples((None, RDFS.label, None)):
        if isinstance(subject, URIRef):
            labels[local_name(subject)] = literal_text(label)
    return labels


def _type_dict(graph: Graph) -> dict[str, list[str]]:
    typed: dict[str, set[str]] = {}
    for subject, _, obj in graph.triples((None, RDF.type, None)):
        if isinstance(subject, URIRef):
            typed.setdefault(local_name(subject), set()).add(local_name(obj))
    return {key: sorted(value) for key, value in sorted(typed.items())}


def _base_entry(graph: Graph, resource: URIRef) -> dict[str, Any]:
    return {"label": label_for(graph, resource)}


def extract_facts(graph: Graph, kg_dir: Path, files: list[Path]) -> KnowledgeFacts:
    vocabulary_namespace = configure_vocabulary(graph)
    labels = _label_dict(graph)
    types = _type_dict(graph)

    physical_chassis: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "PhysicalChassis"):
        physical_chassis[local_name(res)] = _base_entry(graph, res)

    os_instances: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "VirtualMachine"):
        os_instances[local_name(res)] = {
            **_base_entry(graph, res),
            "hosted_on": _objects(graph, res, "hostedOn"),
            "has_mac_table": _objects(graph, res, "hasMACTable"),
        }

    # Some hosted OS resources are only introduced by relationships in L1.
    for os_res, _, chassis in graph.triples((None, prop_uri("hostedOn"), None)):
        if isinstance(os_res, URIRef):
            os_instances.setdefault(local_name(os_res), _base_entry(graph, os_res))
            os_instances[local_name(os_res)].setdefault("hosted_on", [])
            if isinstance(chassis, URIRef):
                cname = local_name(chassis)
                if cname not in os_instances[local_name(os_res)]["hosted_on"]:
                    os_instances[local_name(os_res)]["hosted_on"].append(cname)

    l1_interfaces: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "L1Interface"):
        l1_interfaces[local_name(res)] = {
            **_base_entry(graph, res),
            "belongs_to": _objects(graph, res, "belongsTo"),
            "wired_to": _objects(graph, res, "isWiredTo"),
        }

    l2_interfaces: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "L2Interface"):
        l2_interfaces[local_name(res)] = {
            **_base_entry(graph, res),
            "l2_managed_by": _objects(graph, res, "l2ManagedBy"),
            "logically_bound_to": _objects(graph, res, "logicallyBoundTo"),
            "tagged_vlans": _subjects(graph, "taggedWith", res),
            "mlag_ids": _objects(graph, res, "interfaceTaggedWithMlag"),
        }
    for l2_res, _, l1_res in graph.triples((None, prop_uri("logicallyBoundTo"), None)):
        if isinstance(l2_res, URIRef):
            entry = l2_interfaces.setdefault(local_name(l2_res), _base_entry(graph, l2_res))
            entry.setdefault("logically_bound_to", [])
            if isinstance(l1_res, URIRef):
                lname = local_name(l1_res)
                if lname not in entry["logically_bound_to"]:
                    entry["logically_bound_to"].append(lname)

    l3_interfaces: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "L3Interface"):
        l3_interfaces[local_name(res)] = {
            **_base_entry(graph, res),
            "l3_managed_by": _objects(graph, res, "l3ManagedBy"),
            "bound_to_l2": _objects(graph, res, "boundToL2"),
            "zones": _objects(graph, res, "interfacePartOfZone"),
            "vlans": _objects(graph, res, "onVlan"),
        }
    for l3_res, _, l2_res in graph.triples((None, prop_uri("boundToL2"), None)):
        if isinstance(l3_res, URIRef):
            entry = l3_interfaces.setdefault(local_name(l3_res), _base_entry(graph, l3_res))
            entry.setdefault("bound_to_l2", [])
            if isinstance(l2_res, URIRef):
                lname = local_name(l2_res)
                if lname not in entry["bound_to_l2"]:
                    entry["bound_to_l2"].append(lname)

    subnets: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "Subnet"):
        subnets[local_name(res)] = _base_entry(graph, res)

    l3_addresses: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "L3Address"):
        l3_addresses[local_name(res)] = {
            **_base_entry(graph, res),
            "ip_attached_to": _objects(graph, res, "ipAttachedTo"),
            "ip_belongs_to_subnet": _objects(graph, res, "ipBelongsToSubnet"),
        }

    routing_tables: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "Routing_Table"):
        routing_tables[local_name(res)] = {
            **_base_entry(graph, res),
            "routing_configured_on": _objects(graph, res, "routingConfiguredOn"),
            "routes": _subjects(graph, "routePartOfTable", res),
        }

    routes: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "Route"):
        routes[local_name(res)] = {
            **_base_entry(graph, res),
            "route_part_of_table": _objects(graph, res, "routePartOfTable"),
            "route_target_subnet": _objects(graph, res, "routeTargetSubnet"),
            "route_exit_interface": _objects(graph, res, "routeExitInterface"),
            "route_next_hop": _objects(graph, res, "routeNextHop"),
            "route_discard": _literals(graph, res, "routeDiscard"),
            "route_protocol": _literals(graph, res, "routeProtocol"),
        }

    security_zones: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "SecurityZone"):
        security_zones[local_name(res)] = {
            **_base_entry(graph, res),
            "interfaces": _subjects(graph, "interfacePartOfZone", res),
            "devices": _objects(graph, res, "zoneOnDevice"),
            "default_action": _literals(graph, res, "zoneDefaultAction"),
        }

    firewall_rules: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "FirewallRule"):
        firewall_rules[local_name(res)] = {
            **_base_entry(graph, res),
            "from_zone": _objects(graph, res, "fromZone"),
            "to_zone": _objects(graph, res, "toZone"),
            "fw_action": _literals(graph, res, "fw_action"),
            "fw_application": _literals(graph, res, "fw_application"),
            "fw_src_address": _literals(graph, res, "fw_src_address"),
            "fw_dst_address": _literals(graph, res, "fw_dst_address"),
            "fw_source_objects": _objects(graph, res, "fwSourceAddress"),
            "fw_destination_objects": _objects(graph, res, "fwDestinationAddress"),
            "fw_flow": _literals(graph, res, "fw_flow"),
            "fw_port": _literals(graph, res, "fw_port"),
            "fw_port_objects": _objects(graph, res, "fwDestinationPort"),
            "fw_order": _literals(graph, res, "fw_order"),
            "ruleset": _objects(graph, res, "ruleInRuleset"),
        }

    zone_pair_policies: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "ZonePairPolicy"):
        zone_pair_policies[local_name(res)] = {
            **_base_entry(graph, res),
            "from_zone": _objects(graph, res, "policyFromZone"),
            "to_zone": _objects(graph, res, "policyToZone"),
            "ruleset": _objects(graph, res, "policyUsesRuleset"),
        }

    # The other application of a ruleset: consulted at a traversal point (a
    # VyOS base chain, device-wide; an SR Linux ACL binding, on one interface).
    hook_policies: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "HookPolicy"):
        hook_policies[local_name(res)] = {
            **_base_entry(graph, res),
            "applies_at": _objects(graph, res, "policyAppliesAt"),
            "chain": _literals(graph, res, "hookChain"),
            "table": _literals(graph, res, "hookTable"),
            "order": _literals(graph, res, "hookOrder"),
            "ruleset": _objects(graph, res, "policyUsesRuleset"),
        }

    # A rule owns no zones: the ontology orients the ruleset's application, read
    # through ruleInRuleset -> ^policyUsesRuleset -> policyFromZone/policyToZone.
    # A direct fromZone/toZone (older graphs) is kept as stated. A rule reached
    # from a hook has no zone at all, by design: `hooks` names those hooks.
    for data in firewall_rules.values():
        policies = [p for p in zone_pair_policies.values() if set(p["ruleset"]) & set(data["ruleset"])]
        if not data["from_zone"]:
            data["from_zone"] = sorted({z for p in policies for z in p["from_zone"]})
        if not data["to_zone"]:
            data["to_zone"] = sorted({z for p in policies for z in p["to_zone"]})
        data["hooks"] = sorted(name for name, hook in hook_policies.items() if set(hook["ruleset"]) & set(data["ruleset"]))

    port_objects: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "PortObject"):
        port_objects[local_name(res)] = {
            **_base_entry(graph, res),
            "spec": _literals(graph, res, "port_spec"),
        }

    nat_rules: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "NATRule"):
        nat_rules[local_name(res)] = {
            **_base_entry(graph, res),
            "nat_type": _literals(graph, res, "nat_type"),
            "nat_rule_set": _literals(graph, res, "nat_rule_set"),
            "nat_action": _literals(graph, res, "nat_action"),
            "nat_src_address": _literals(graph, res, "nat_src_address"),
            "nat_dst_address": _literals(graph, res, "nat_dst_address"),
            "nat_from_zone": _objects(graph, res, "natFromZone"),
            "nat_to_zone": _objects(graph, res, "natToZone"),
            "nat_source_subnet": _objects(graph, res, "natSourceSubnet"),
            "nat_destination_subnet": _objects(graph, res, "natDestinationSubnet"),
            "has_nat_action": _objects(graph, res, "hasNATAction"),
            "nat_source_objects": _objects(graph, res, "natSourceAddress"),
            "nat_destination_objects": _objects(graph, res, "natDestinationAddress"),
            "nat_outbound_interface": _objects(graph, res, "natOutboundInterface"),
            "nat_original_port_objects": _objects(graph, res, "natOriginalPort"),
            "nat_protocol": _literals(graph, res, "nat_protocol"),
        }

    qos_rules: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "QoSRule"):
        qos_rules[local_name(res)] = {
            **_base_entry(graph, res),
            "activated_on_l2": _objects(graph, res, "activatedOnL2"),
            "activated_on_l3": _objects(graph, res, "activatedOnL3"),
            "apply_to": _objects(graph, res, "applyTo"),
            "set_priority": _objects(graph, res, "setPriority"),
            "set_transmit_rate": _objects(graph, res, "setTransmitRate"),
            "set_protocol": _objects(graph, res, "setProtocol"),
            "enforce_shaping_rate": _objects(graph, res, "enforceShapingRate"),
        }

    vlans: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "VLANid"):
        vlans[local_name(res)] = {
            **_base_entry(graph, res),
            "tagged_with": _objects(graph, res, "taggedWith"),
            "number": _literals(graph, res, "vlanNumber"),
        }

    mlags: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "MlagId"):
        mlags[local_name(res)] = {
            **_base_entry(graph, res),
            "domain": _objects(graph, res, "mlagBelongsToDomain"),
            "members": _subjects(graph, "interfaceTaggedWithMlag", res),
        }

    mlag_domains: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "MLAGDomain"):
        mlag_domains[local_name(res)] = {
            **_base_entry(graph, res),
            "linked_os": _subjects(graph, "links", res),
        }

    nat_actions: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "NATAction"):
        nat_actions[local_name(res)] = _base_entry(graph, res)

    dhcp_pools: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "DHCPPool"):
        dhcp_pools[local_name(res)] = {
            **_base_entry(graph, res),
            "managed_subnets": _objects(graph, res, "managesSubnet"),
            "default_gateways": _objects(graph, res, "assignsDefaultGateway"),
            "range_low": _literals(graph, res, "dhcp_range_low"),
            "range_high": _literals(graph, res, "dhcp_range_high"),
            "dns_servers": _literals(graph, res, "dhcp_dns_server"),
        }

    dhcp_services: dict[str, dict[str, Any]] = {}
    for res in _resources_of_type(graph, "DHCPService"):
        dhcp_services[local_name(res)] = {
            **_base_entry(graph, res),
            "managed_pools": _objects(graph, res, "managesPool"),
        }

    def value_objects(class_name: str) -> dict[str, dict[str, Any]]:
        return {
            local_name(res): _base_entry(graph, res)
            for res in _resources_of_type(graph, class_name)
        }

    discriminants = value_objects("Discriminant")
    priorities = value_objects("Priority")
    transmit_rates = value_objects("TransmitRate")
    shaping_rates = value_objects("ShapingRate")

    fact_kinds = {
        local_name(subject): literal_text(kind)
        for subject, _, kind in graph.triples((None, prop_uri("factKind"), None))
        if isinstance(subject, URIRef)
    }

    core_count = sum(
        len(collection)
        for collection in (physical_chassis, l1_interfaces, l2_interfaces, l3_interfaces)
    )
    if core_count == 0:
        raise ValueError(
            "Vocabulary discovery succeeded but no core network entities were extracted; "
            "refusing a false clean verification result."
        )

    return KnowledgeFacts(
        kg_dir=str(kg_dir),
        files=[str(path) for path in files],
        triples_count=len(graph),
        vocabulary_namespace=vocabulary_namespace,
        labels=labels,
        types=types,
        physical_chassis=physical_chassis,
        os_instances=os_instances,
        l1_interfaces=l1_interfaces,
        l2_interfaces=l2_interfaces,
        l3_interfaces=l3_interfaces,
        l3_addresses=l3_addresses,
        subnets=subnets,
        routes=routes,
        routing_tables=routing_tables,
        security_zones=security_zones,
        firewall_rules=firewall_rules,
        nat_rules=nat_rules,
        qos_rules=qos_rules,
        vlans=vlans,
        mlags=mlags,
        mlag_domains=mlag_domains,
        nat_actions=nat_actions,
        dhcp_pools=dhcp_pools,
        dhcp_services=dhcp_services,
        discriminants=discriminants,
        priorities=priorities,
        transmit_rates=transmit_rates,
        shaping_rates=shaping_rates,
        port_objects=port_objects,
        hook_policies=hook_policies,
        fact_kinds=fact_kinds,
    )
