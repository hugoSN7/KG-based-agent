"""The rules of a graph write that neither the syntax nor the shapes state: what the compiler of the network reads.

A write is the difference between the graph before it and the graph after it (`working_graph.Delta`).
`check_delta` refuses it, kind by kind:

- `too_broad`: more changed triples or touched nodes than an edit of the network takes (`max_triples`,
  `max_subjects`): a pattern that matches more than the model meant. Name the nodes;
- `not_configuration`: a change to a node whose `:factKind` is not "configuration" (an ARP or MAC table read from a
  device, a user endpoint of the inventory, an operating system's default): the compiler compares configuration
  facts only (`kg2network/diff.py`), so the edit would never reach the network;
- `fixed_fact`: a change, on a node that stays, to a fact the ontology marks `:configurable false` (a cable, a
  port's chassis, a route's protocol...), to its `:factKind`, or to its `rdfs:label` (its name on the device). The
  facts derived from an interface's address (`DERIVED`: its subnet) change with it;
- `type_change`: a class added to or removed from a node that stays: a node keeps its class and its IRI;
- `new_node`: a node the write creates without a class of the ontology, with a class of what is read rather than
  configured (`:ObservedState`), without `:factKind "configuration"`, without the label its siblings carry, with an
  IRI that does not start with its class (`:Route_...`), or a new route that is not static;
- `unknown_node`: an IRI the write uses that no node of the graph has and the write does not create (a typo of a
  node's name), with the closest names;
- `dangling`: a node the write deletes while other nodes still point at it;
- `derived_mismatch`: an interface whose address and subnet no longer agree (`:interfaceAddress "10.0.9.1/24"` with
  `:interfaceInSubnet` a subnet whose `:subnetPrefix` is not "10.0.9.0/24");
- `datatype`: a value written with a kind its predicate's range does not take (a value computed by BIND is only
  known here).
"""
from __future__ import annotations

import difflib
import ipaddress
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Iterable

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from ..verifications.syntaxical.check_update import _FAMILIES, _KIND, _WRITTEN, Terms, _family

#: How many triples one write may change, and how many nodes it may touch.
MAX_WRITE_TRIPLES = 80
MAX_WRITE_SUBJECTS = 12
#: The facts derived from an interface's address, marked `:configurable false`, which change with the address.
DERIVED = ("interfaceInSubnet", "subnetPrefix", "addrBelongsToSubnet", "addrDenotesSubnet")
#: The fact kind of what the compiler compares.
CONFIGURATION = "configuration"
#: How many problems a refusal names.
SHOWN = 5


@dataclass(frozen=True)
class PolicyProblem:
    kind: str
    message: str
    nodes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyTerms:
    """What the rules read of the ontology: its namespace, the facts it marks `:configurable false` (the derived ones
    aside), the classes of what is read rather than configured, and the terms of the syntactic check."""

    namespace: str
    fixed: frozenset[str]
    observed_classes: frozenset[str]
    terms: Terms


@cache
def policy_terms(ontology: Path, terms: Terms) -> PolicyTerms:
    graph = Graph().parse(ontology, format="turtle")
    ns = Namespace(terms.namespace)
    fixed = {str(prop) for prop, flag in graph.subject_objects(ns.configurable)
             if str(flag).lower() == "false" and str(prop).startswith(terms.namespace)
             and str(prop)[len(terms.namespace):] not in DERIVED}
    observed = {str(ns.ObservedState)}
    todo = [ns.ObservedState]
    while todo:
        for sub in graph.subjects(RDFS.subClassOf, todo.pop()):
            if isinstance(sub, URIRef) and str(sub) not in observed:
                observed.add(str(sub))
                todo.append(sub)
    return PolicyTerms(terms.namespace, frozenset(fixed), frozenset(observed), terms)


def show(term: object, namespace: str) -> str:
    if isinstance(term, URIRef):
        text = str(term)
        if text.startswith(namespace):
            return ":" + text[len(namespace):]
        for prefix, base in (("rdf", str(RDF)), ("rdfs", str(RDFS)), ("owl", str(OWL))):
            if text.startswith(base):
                return f"{prefix}:{text[len(base):]}"
        return f"<{text}>"
    return term.n3() if hasattr(term, "n3") else str(term)


def _fact_kind(graph: Graph, node: URIRef, namespace: str) -> str | None:
    value = graph.value(node, URIRef(namespace + "factKind"))
    return str(value) if value is not None else None


def _classes(graph: Graph, node: URIRef, namespace: str) -> set[str]:
    return {str(cls) for cls in graph.objects(node, RDF.type) if str(cls).startswith(namespace)}


def _subjects(triples: Iterable[tuple]) -> set[URIRef]:
    return {subject for subject, _, _ in triples if isinstance(subject, URIRef)}


def check_delta(before: Graph, after: Graph, added: set[tuple], removed: set[tuple], policy: PolicyTerms, *,
                max_triples: int = MAX_WRITE_TRIPLES, max_subjects: int = MAX_WRITE_SUBJECTS) -> list[PolicyProblem]:
    """Every rule the write breaks, the first kinds first; empty when it breaks none."""
    ns = policy.namespace
    factkind = URIRef(ns + "factKind")
    touched = _subjects(added) | _subjects(removed)
    changed = len(added) + len(removed)
    if changed > max_triples or len(touched) > max_subjects:
        listed = ", ".join(sorted(show(node, ns) for node in touched)[:8])
        return [PolicyProblem("too_broad", (
            f"the update changes {changed} triples of {len(touched)} nodes ({listed}{', ...' if len(touched) > 8 else ''}), "
            f"more than one write takes (at most {max_triples} triples of {max_subjects} nodes): its pattern matches "
            "more than the nodes you mean. Bind each node by its IRI (VALUES ?node { :... }), or write several "
            "updates"), tuple(sorted(show(node, ns) for node in touched)))]
    problems: list[PolicyProblem] = []
    existed = {node for node in touched if (node, None, None) in before}
    survives = {node for node in existed if (node, None, None) in after}
    created = {node for node in touched if node not in existed and (node, None, None) in after}
    deleted = existed - survives

    for node in sorted(existed):
        kind = _fact_kind(before, node, ns)
        if kind is not None and kind != CONFIGURATION:
            problems.append(PolicyProblem("not_configuration", (
                f"{show(node, ns)} has :factKind \"{kind}\": it says what was read from a device or the inventory, not "
                "its configuration. The compiler of the network compares configuration facts only, so this change "
                "would never reach the network: change the configuration node that sets it"), (show(node, ns),)))

    for node in sorted(survives):
        for subject, predicate, obj in sorted(added | removed):
            if subject != node:
                continue
            if predicate == RDF.type:
                if obj != OWL.NamedIndividual:
                    problems.append(PolicyProblem("type_change", (
                        f"{show(node, ns)} would {'gain' if (subject, predicate, obj) in added else 'lose'} the class "
                        f"{show(obj, ns)}: a node keeps its class and its IRI. To make it another kind of node, delete "
                        "it and create the new one"), (show(node, ns),)))
            elif predicate == factkind:
                problems.append(PolicyProblem("fixed_fact", (
                    f"the :factKind of {show(node, ns)} is not changed: it says where the fact comes from"),
                    (show(node, ns),)))
            elif predicate == RDFS.label:
                problems.append(PolicyProblem("fixed_fact", (
                    f"the rdfs:label of {show(node, ns)} is its name on the device, which the compiler reads: it is not "
                    "changed. To rename it, delete the node and create the new one"), (show(node, ns),)))
            elif str(predicate) in policy.fixed:
                problems.append(PolicyProblem("fixed_fact", (
                    f"{show(predicate, ns)} of {show(node, ns)} is not configured on a device (the ontology marks it "
                    ":configurable false): it is read, derived or a fact of the lab, and no command changes it"),
                    (show(node, ns),)))

    labelled = {str(cls) for subject in before.subjects(RDFS.label, None)
                for cls in before.objects(subject, RDF.type) if str(cls).startswith(ns)}
    names = sorted({str(item)[len(ns):] for item in before.subjects() if str(item).startswith(ns)})

    def unknown(node: URIRef) -> PolicyProblem:
        close = difflib.get_close_matches(str(node)[len(ns):], names, n=3, cutoff=0.7)
        return PolicyProblem("unknown_node", (
            f"{show(node, ns)} is no node of the graph, and the update does not create it (a new node takes its "
            "class)" + (f"; closest: {', '.join(':' + name for name in close)}" if close else "")
            + ". Query the node's IRI first"), (show(node, ns),))

    for node in sorted(created):
        local = str(node)[len(ns):] if str(node).startswith(ns) else str(node)
        classes = _classes(after, node, ns)
        if not classes:
            # A node the write gives facts but no class: most often a typo of an existing node's IRI.
            problems.append(unknown(node))
            continue
        reasons = []
        observed = sorted(show(URIRef(cls), ns) for cls in classes & policy.observed_classes)
        if observed:
            reasons.append(f"its class {', '.join(observed)} is read from the devices, not configured")
        if _fact_kind(after, node, ns) != CONFIGURATION:
            reasons.append('it needs :factKind "configuration"')
        labels = list(after.objects(node, RDFS.label))
        if len(labels) > 1:
            reasons.append("it has several rdfs:label")
        elif not labels and classes & labelled:
            reasons.append("its siblings carry an rdfs:label (their name on the device), and it has none")
        if not any(local.startswith(str(cls)[len(ns):] + "_") for cls in classes):
            reasons.append(f"its IRI starts with no class of its: write :{sorted(classes)[0][len(ns):]}_<device>_<name> "
                           "like its siblings")
        protocol = after.value(node, URIRef(ns + "routeProtocol"))
        if protocol is not None and str(protocol) != "static":
            reasons.append('a route that is configured is static (:routeProtocol "static")')
        if reasons:
            problems.append(PolicyProblem("new_node", f"the new node {show(node, ns)}: " + "; ".join(reasons),
                                          (show(node, ns),)))

    existing = set(before.subjects())
    for _, predicate, obj in sorted(added):
        if (predicate != RDF.type and isinstance(obj, URIRef) and str(obj).startswith(ns)
                and obj not in existing and obj not in created):
            problems.append(unknown(obj))

    for node in sorted(deleted):
        referrers = sorted({show(subject, ns) for subject, _, _ in after.triples((None, None, node))})
        if referrers:
            problems.append(PolicyProblem("dangling", (
                f"{show(node, ns)} is deleted but {', '.join(referrers[:6])}{', ...' if len(referrers) > 6 else ''} "
                "still point at it: delete those links too (DELETE WHERE { ?s ?p " + show(node, ns) + " }), or keep "
                "the node"), (show(node, ns),)))

    problems.extend(_address_problems(before, after, touched, ns))

    for subject, predicate, obj in sorted(added):
        if isinstance(obj, Literal) and isinstance(predicate, URIRef):
            expected = policy.terms.datatype_ranges.get(str(predicate))
            if expected is not None:
                want, have = _FAMILIES.get(expected, expected), _family(obj)
                if want != have:
                    problems.append(PolicyProblem("datatype", (
                        f"{show(subject, ns)} {show(predicate, ns)} {obj.n3()}: {show(predicate, ns)} takes "
                        f"{_WRITTEN.get(want, want)}, not {_KIND.get(have, have)}"), (show(subject, ns),)))
    unique: list[PolicyProblem] = []
    for problem in problems:
        if problem not in unique:
            unique.append(problem)
    return unique


def _address_mismatches(graph: Graph, node: URIRef, ns: str) -> set[str]:
    """The addresses of an interface whose network is the prefix of none of its subnets."""
    prefixes = {str(prefix) for subnet in graph.objects(node, URIRef(ns + "interfaceInSubnet"))
                for prefix in graph.objects(subnet, URIRef(ns + "subnetPrefix"))}
    found = set()
    for address in graph.objects(node, URIRef(ns + "interfaceAddress")):
        try:
            network = str(ipaddress.ip_interface(str(address)).network)
        except ValueError:
            continue  # not an address with its length: the shapes say so
        if network not in prefixes:
            found.add(f"{address} (network {network})")
    return found


def _address_problems(before: Graph, after: Graph, touched: set[URIRef], ns: str) -> list[PolicyProblem]:
    problems = []
    for node in sorted(touched):
        if (node, RDF.type, URIRef(ns + "L3Interface")) not in after:
            continue
        new = _address_mismatches(after, node, ns) - _address_mismatches(before, node, ns)
        if new:
            subnets = sorted({show(subnet, ns) for subnet in after.subjects(RDF.type, URIRef(ns + "Subnet"))
                              for prefix in after.objects(subnet, URIRef(ns + "subnetPrefix"))
                              if any(str(prefix) in item for item in new)})
            fix = (f"point :interfaceInSubnet at {', '.join(subnets)}" if subnets else
                   "point :interfaceInSubnet at the :Subnet of that prefix, creating it if the graph has none "
                   '(:Subnet_<a>_<b>_<c>_<d>_<len> with :subnetPrefix "a.b.c.d/len", :factKind "configuration")')
            problems.append(PolicyProblem("derived_mismatch", (
                f"{show(node, ns)} has the address {', '.join(sorted(new))} but no :interfaceInSubnet with that "
                f"prefix: {fix}"), (show(node, ns),)))
    return problems
