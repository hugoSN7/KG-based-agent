"""The rules of a write to the simple graph that neither the syntax nor the shapes state: KG_sparql_full's
(`sut/KG_sparql_full/graph_management/write_policy.py`), in the simple ontology's terms.

The difference between the graph before a write and the graph after it is refused, kind by kind:

- `too_broad`: more changed triples or touched objects than an edit of the network takes;
- `not_configuration`: a change to what a device reports or the lab's declared topology states (an entry of an ARP or
  MAC table, a user endpoint, an operating system);
- `fixed_fact`: a change, on an object that stays, to a key the ontology marks `:configurable false` or that only a
  device sets on an object of its type (a route's `:protocol`, an interface's `:mac`), or to what
  names it (its `:id`, `:name` and `:device`, a rule's `:label`, a hook's or a routing instance's name);
- `type_change`: a type added to or removed from an object that stays;
- `new_node`: a new object without its `:id`, its `:device` or the `:name` its siblings have, at another IRI than its
  id's, or a new part no object holds or at an IRI that does not say whose it is;
- `unknown_node`: an IRI no object has and the write does not create, with the closest ones;
- `dangling`: an object or a part deleted while others still point at it, or a part left when its object, or its
  object's link to it, goes;
- `datatype`: a value of another kind than its key's (a value computed by BIND is only known here).

What the base graph cannot say is refused after these, by the translation (`translate`: `not_carried`).
"""
from __future__ import annotations

import difflib
from functools import cache
from typing import Any

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management.write_policy import (CONFIGURATION, MAX_WRITE_SUBJECTS, MAX_WRITE_TRIPLES,
                                                              PolicyProblem)
from sut.KG_sparql_full.verifications.syntaxical.check_update import _FAMILIES, _KIND, _WRITTEN, _family

from .. import rdf
from ..rdf import SIMPLE
from ..vocabulary import SIMPLE as VOCABULARY
from .translate import CREATED, Source, _naming, _network_provides, article, kind_of, owners, show

NS = rdf.SIMPLE_NS


#: The keys the simple ontology marks configurable for one type and that a device reports on another: a static
#: mapping's MAC address is configured, an interface's is not.
REPORTED_ON = {"Route": ("protocol",), "Interface": ("mac",)}


@cache
def fixed_keys(kind: str = "") -> frozenset[URIRef]:
    """The keys no command changes on an object of type `kind`: those the simple ontology marks `:configurable false`
    (read off the devices, or facts of the lab), and the type's `REPORTED_ON`."""
    return frozenset(key for key, flag in rdf.tbox().g.subject_objects(SIMPLE.configurable)
                     if str(flag).lower() == "false") | {SIMPLE[name] for name in REPORTED_ON.get(kind, ())}


def _key(predicate: Any) -> str:
    return ":" + str(predicate)[len(NS):] if str(predicate).startswith(NS) else sparql.compact(str(predicate), VOCABULARY)


def check_delta(source: Source, before: Graph, after: Graph, added: set[tuple], removed: set[tuple], *,
                max_triples: int = MAX_WRITE_TRIPLES, max_subjects: int = MAX_WRITE_SUBJECTS) -> list[PolicyProblem]:
    """Every rule the write breaks, the first kinds first; empty when it breaks none."""
    touched = {subject for subject, _, _ in added | removed}
    changed = len(added) + len(removed)
    if changed > max_triples or len(touched) > max_subjects:
        listed = ", ".join(sorted(map(show, touched))[:8])
        return [PolicyProblem("too_broad", (
            f"the update changes {changed} triples of {len(touched)} objects ({listed}"
            f"{', ...' if len(touched) > 8 else ''}), more than one write takes (at most {max_triples} triples of "
            f"{max_subjects} objects): its pattern matches more than the objects you mean. Bind each by its IRI "
            "(VALUES ?object { d:... }), or write several updates"), tuple(sorted(map(show, touched))))]
    problems: list[PolicyProblem] = []

    def refuse(kind: str, node: Any, message: str) -> None:
        problem = PolicyProblem(kind, message, (show(node),))
        if problem not in problems:
            problems.append(problem)

    existed = {node for node in touched if (node, None, None) in before}
    survives = {node for node in existed if (node, None, None) in after}
    created = {node for node in touched if node not in existed}
    deleted = existed - survives

    reported: set[Any] = set()
    for node in sorted(existed):
        kinds = source.fact_kinds(node) - {CONFIGURATION}
        kind = kind_of(before, node) or "node"
        if kinds:
            reported.add(node)
        if kinds and kind != "Route":
            refuse("not_configuration", node, (
                f"{show(node)} is {_origin(kinds)}, not configuration: no command changes it. Change the object that "
                "sets it"))
        elif kinds:
            refuse("not_configuration", node, (
                f"{show(node)} is a connected route: the device makes it from an interface's address, and no command "
                "changes it. Change the interface (:addresses, :admin_status)"))

    for node in sorted(survives - reported):
        kind = kind_of(before, node) or "node"
        names = {SIMPLE[name] for name in _naming(kind)}
        for subject, predicate, obj in sorted(added | removed):
            if subject != node:
                continue
            if predicate == RDF.type:
                refuse("type_change", node, (
                    f"{show(node)} would {'gain' if (subject, predicate, obj) in added else 'lose'} the type "
                    f"{show(obj)}: an object keeps its type and its IRI. To make it another kind of object, delete it "
                    "and create the new one"))
            elif predicate in names:
                refuse("fixed_fact", node, (
                    f"{_key(predicate)} of {show(node)} names it, as its device does: it is not changed. To rename "
                    "it, delete it and create the new one"))
            elif predicate in fixed_keys(kind):
                refuse("fixed_fact", node, (
                    f"{_key(predicate)} of {show(node)} is not configured on a device: it is read, or a fact of the "
                    "lab, and no command changes it"))

    known = sorted({str(node) for node in before.subjects()})

    def unknown(node: Any) -> None:
        close = difflib.get_close_matches(str(node), known, n=3, cutoff=0.9)
        refuse("unknown_node", node, (
            f"{show(node)} is no object of the graph, and the update does not create it (a new object takes its type)"
            + (f"; closest: {', '.join(show(URIRef(name)) for name in close)}" if close else "")
            + ". Query its IRI first"))

    named = {kind_of(before, node) for node in before.subjects(SIMPLE.name, None)}
    for node in sorted(created):
        kind = kind_of(after, node)
        if kind is None:
            unknown(node)
            continue
        if kind not in CREATED:
            refuse("new_node", node, f"{show(node)} is not created: {_network_provides(kind)}")
            continue
        reasons = []
        if SIMPLE[kind] in rdf.tbox().objects:
            ids = list(after.objects(node, SIMPLE.id))
            if len(ids) != 1:
                reasons.append("it needs one :id")
            elif rdf.iri(ids[0]) != node:
                reasons.append(f"the IRI of an object is its id's: {show(rdf.iri(ids[0]))} for :id {show(ids[0])}")
            devices = list(after.objects(node, SIMPLE.device))
            if len(devices) != 1:
                reasons.append("it needs one :device, the IRI of its Device (:device d:<device>)")
            if kind in named and len(list(after.objects(node, SIMPLE.name))) != 1:
                reasons.append("its siblings carry a :name (their name on the device), and it needs one")
        if kind == "Route" and any(str(value) != "static" for value in after.objects(node, SIMPLE.protocol)):
            reasons.append('a route that is configured is static (:protocol "static")')
        if reasons:
            refuse("new_node", node, f"the new {kind} {show(node)}: " + "; ".join(reasons))

    existing = set(before.subjects()) | set(after.subjects())
    for _, predicate, obj in sorted(added):
        if predicate != RDF.type and isinstance(obj, URIRef) and obj not in existing:
            unknown(obj)

    for node in sorted(deleted - reported):
        kind = kind_of(before, node)
        if kind not in CREATED:
            refuse("not_carried", node, f"{show(node)} is not deleted: {_network_provides(kind)}")
            continue
        links = sorted((show(subject), _key(predicate)) for subject, predicate in after.subject_predicates(node))
        if links:
            refuse("dangling", node, (
                f"{show(node)} is deleted but {', '.join(f'{subject} {key}' for subject, key in links[:6])}"
                f"{', ...' if len(links) > 6 else ''} still points at it: delete that link too (DELETE WHERE {{ ?object "
                f"{links[0][1]} {show(node)} }}), or keep {show(node)}"))

    parts = {node for node in survives | created if SIMPLE[kind_of(after, node) or ""] in _parts()}
    parts |= {obj for _, predicate, obj in added | removed if predicate in rdf.tbox().records
              and (obj, None, None) in after}
    for owner in deleted:
        parts |= {obj for predicate in rdf.tbox().records for obj in before.objects(owner, predicate)
                  if (obj, None, None) in after}
    for node in sorted(parts):
        held, kind = owners(after, node), kind_of(after, node)
        if kind is None or kind not in CREATED:
            continue
        key = {"Rule": "rules", "Application": "applied", "StaticMapping": "static_mappings", "Match": "match",
               "Service": "services"}.get(kind, "")
        if not held:
            how = (f"delete its own triples too (DELETE WHERE {{ {show(node)} ?p ?o }})" if node in before.subjects()
                   else f"the object it is a part of points at it (<its object> :{key} {show(node)})")
            refuse("dangling" if node not in created else "new_node", node, (
                f"{article(kind)} is a part of its object, and nothing points at {show(node)}: {how}"))
        elif len(held) > 1:
            refuse("new_node", node, f"{show(node)} is a part of one object, and {len(held)} point at it: "
                                     + ", ".join(show(owner) for owner, _ in held))
        elif node in created:
            stem = f"{held[0][0]}:{rdf.PART_NAMES[kind][0]}:"
            if not str(node).startswith(stem):
                expected = rdf.iri(rdf.part_id(after.value(held[0][0], SIMPLE.id), kind, _record(after, node)))
                refuse("new_node", node, f"the new {kind} {show(node)}: the IRI of a part says whose it is, like its "
                                         f"siblings': write {show(expected)}")

    ranges = sparql.ontology_terms(VOCABULARY).datatype_ranges
    for subject, predicate, obj in sorted(added):
        expected_type = ranges.get(str(predicate))
        if isinstance(obj, Literal) and expected_type is not None:
            want, have = _FAMILIES.get(expected_type, expected_type), _family(obj)
            if want != have:
                refuse("datatype", subject, f"{show(subject)} {_key(predicate)} {obj.n3()}: {_key(predicate)} takes "
                                            f"{_WRITTEN.get(want, want)}, not {_KIND.get(have, have)}")
        elif isinstance(obj, Literal) and predicate in rdf.tbox().object:
            refuse("datatype", subject, f"{show(subject)} {_key(predicate)} {show(obj)}: {_key(predicate)} points at "
                                        "another object, whose IRI it takes, not its name")
        elif isinstance(obj, URIRef) and predicate in rdf.tbox().datatype:
            refuse("datatype", subject, f"{show(subject)} {_key(predicate)} {show(obj)}: {_key(predicate)} takes a "
                                        "value, not an object")
    return problems


def _origin(kinds: set[str]) -> str:
    return " and ".join({"observed": "what a device reported when it was read",
                         "inventory": "a fact of the lab's declared topology",
                         "deployment-default": "what the deployment sets"}.get(kind, kind) for kind in sorted(kinds))


@cache
def _parts() -> frozenset[URIRef]:
    return frozenset(rdf.tbox().classes - rdf.tbox().objects)


def _record(graph: Graph, node: URIRef) -> dict[str, str]:
    """A part's keys as `rdf.part_id` names it by: a reference by its object's name."""
    record = {}
    for predicate, obj in graph.predicate_objects(node):
        if str(predicate).startswith(NS):
            name = graph.value(obj, SIMPLE.name) if isinstance(obj, URIRef) else obj
            record[str(predicate)[len(NS):]] = str(name if name is not None else obj)
    return record


__all__ = ["check_delta", "fixed_keys"]
