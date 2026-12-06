"""Vocabulary discovery helpers for KG inputs with different base IRIs.

The project has received graphs using both ``network-management-ontology#``
and ``network-management#``.  Conversion rules depend on ontology local names,
not on either spelling of the base IRI.  This module discovers the vocabulary
actually used by a graph and refuses ambiguous local-name collisions.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from rdflib import Graph, Namespace, URIRef


SENTINEL_CLASSES = {
    "PhysicalChassis",
    "L1Interface",
    "L2Interface",
    "L3Interface",
    "L3Address",
    "FirewallRule",
    "VirtualMachine",
}

SENTINEL_PROPERTIES = {
    "belongsTo",
    "isWiredTo",
    "logicallyBoundTo",
    "boundToL2",
    "ipAttachedTo",
    "l2ManagedBy",
    "l3ManagedBy",
}

# Local names whose meaning is consumed by either converter stage.  A graph
# using two distinct URIs for one of these names is not safe to compile.
CONSUMED_TERMS = SENTINEL_CLASSES | SENTINEL_PROPERTIES | {
    "ARPTable",
    "DHCPPool",
    "DHCPService",
    "MLAGDomain",
    "MlagId",
    "NATRule",
    "NetworkService",
    "QoSRule",
    "Route",
    "Routing_Table",
    "SecurityZone",
    "Subnet",
    "VLANid",
    "activatedOnL2",
    "activatedOnL3",
    "addr_prefix",
    "applyTo",
    "assignsDefaultGateway",
    "dhcp_dns_server",
    "dhcp_range_high",
    "dhcp_range_low",
    "enforceShapingRate",
    "fromZone",
    "fwDestinationAddress",
    "fwSourceAddress",
    "fw_action",
    "fw_application",
    "fw_dst_address",
    "fw_flow",
    "fw_order",
    "fw_port",
    "fw_src_address",
    "hasARPEntry",
    "hasNATAction",
    "interfacePartOfZone",
    "interfaceTaggedWithMlag",
    "ipBelongsToSubnet",
    "links",
    "managesPool",
    "managesSubnet",
    "mlagBelongsToDomain",
    "natDestinationSubnet",
    "natFromZone",
    "natSourceSubnet",
    "natToZone",
    "nat_rule_set",
    "nat_type",
    "routeNextHop",
    "routePartOfTable",
    "routeTargetSubnet",
    "routingConfiguredOn",
    "runsNetworkProcess",
    "runsNetworkService",
    "setPriority",
    "setTransmitRate",
    "taggedWith",
    "toZone",
    # Consumed by the HLD compliance rules.
    "ARPEntry",
    "FirewallRuleset",
    "ZonePairPolicy",
    "factKind",
    "ip_address",
    "mlagLocalInterface",
    "natOutboundInterface",
    "natSourceAddress",
    "onVlan",
    "policyFromZone",
    "policyToZone",
    "policyUsesRuleset",
    "routeDiscard",
    "ruleInRuleset",
    "rulesetDefaultAction",
    "zoneOnDevice",
    # Consumed by the hook semantics of the dataplane (network.py).
    "HookPolicy",
    "hookChain",
    "hookOrder",
    "hookTable",
    "policyAppliesAt",
}


class VocabularyDiscoveryError(ValueError):
    """Raised when a graph cannot be mapped to one unambiguous vocabulary."""


@dataclass(frozen=True)
class VocabularyInfo:
    namespace: str
    candidate_scores: dict[str, int]


def local_name(term: object) -> str:
    text = str(term)
    if "#" in text:
        return text.rsplit("#", 1)[1]
    return text.rstrip("/").rsplit("/", 1)[-1]


def namespace_of(term: URIRef) -> str:
    text = str(term)
    if "#" in text:
        return text.rsplit("#", 1)[0] + "#"
    return text.rsplit("/", 1)[0] + "/"


def discover_vocabulary(graph: Graph) -> tuple[Namespace, VocabularyInfo]:
    """Return the network-management namespace used by ``graph``.

    Class objects and predicates carry more weight than incidental instance
    names.  If consumed local names resolve to multiple URIs, compilation stops
    instead of silently combining incompatible vocabularies.
    """

    scores: Counter[str] = Counter()
    terms_by_local: dict[str, set[URIRef]] = defaultdict(set)

    for subject, predicate, obj in graph:
        if isinstance(predicate, URIRef):
            pname = local_name(predicate)
            if pname in SENTINEL_PROPERTIES:
                scores[namespace_of(predicate)] += 4
            if pname in CONSUMED_TERMS:
                terms_by_local[pname].add(predicate)

        if isinstance(obj, URIRef):
            oname = local_name(obj)
            if oname in SENTINEL_CLASSES:
                scores[namespace_of(obj)] += 5
            if oname in CONSUMED_TERMS:
                terms_by_local[oname].add(obj)

        if isinstance(subject, URIRef):
            sname = local_name(subject)
            if sname in CONSUMED_TERMS:
                terms_by_local[sname].add(subject)

    if not scores:
        raise VocabularyDiscoveryError(
            "Cannot discover the network-management vocabulary: no sentinel "
            "classes or properties were found."
        )

    top_score = max(scores.values())
    winners = sorted(namespace for namespace, score in scores.items() if score == top_score)
    if len(winners) != 1:
        rendered = ", ".join(f"{ns}={scores[ns]}" for ns in winners)
        raise VocabularyDiscoveryError(
            f"Ambiguous network-management vocabulary candidates: {rendered}"
        )
    selected = winners[0]

    collisions: list[str] = []
    for name, uris in sorted(terms_by_local.items()):
        relevant = sorted(str(uri) for uri in uris if namespace_of(uri) in scores)
        if len(set(relevant)) > 1:
            collisions.append(f"{name}: {', '.join(relevant)}")
    if collisions:
        raise VocabularyDiscoveryError(
            "Consumed RDF local-name collisions were found: " + "; ".join(collisions)
        )

    info = VocabularyInfo(
        namespace=selected,
        candidate_scores=dict(sorted(scores.items())),
    )
    return Namespace(selected), info
