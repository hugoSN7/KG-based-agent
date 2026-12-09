"""A label several nodes carry, written as a constant, where the query does not select the node.

An interface's label is the name its device gives it, unique within that device only: `?l3 rdfs:label "eth1"`
matches the eth1 of every device that has one (28 nodes of campus_small's healthy graph). A SELECT that leaves `?l3`
out gives rows that do not say which node they come from. In reports/manual/connectivity-remove_ip-m1-seed446564138
(2026-12-08), `SELECT ?address WHERE { ?l3 a :L3Interface ; rdfs:label "eth1" ... }` answered 7 addresses without
their devices, and the model, which believed a server cabled to the wrong router, deleted a route that was right.

`shared_labels` runs after the query, on the graph of the build GraphDB holds (the same Turtle, in rdflib): for each
pattern `?x rdfs:label "constant"` of a SELECT whose `?x` is not selected, and whose label several nodes of the graph
carry, it finds the nodes the query's WHERE matches for `?x`. Two or more, and the answer says so (`agent.py`,
`shared_label`), with the relation that ties each of them to its device, read in the graph: `:l3ManagedBy` for an
L3 interface, `:belongsTo/^:hostedOn` for a port. One, and the query already tells them apart (a device named
elsewhere in it): nothing is said. The prompt says nothing of it: the answer does, when it matters.

The predicates are the vocabulary's: `rdfs:label` names a node and a device in the pipeline's graph; in the simple
ontology's (KG_sparql_simple), an object is named by `:name` (`?i :name "eth1"`) and a device by its `:id`, and the
relation to the device is `:device`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import rdflib
from rdflib import Literal, URIRef, Variable
from rdflib.namespace import RDF, RDFS
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.plugins.sparql.sparql import Query

#: What a SELECT puts above its WHERE: the probe reads the WHERE beneath them.
_ABOVE_WHERE = ("Slice", "Distinct", "Reduced", "Project", "OrderBy", "Extend", "AggregateJoin", "Group")
#: A step: a predicate's IRI, and whether it is walked backwards (`^`).
Step = tuple[str, bool]


@dataclass(frozen=True)
class SharedLabel:
    """A label the query writes for a variable it does not select, and the nodes its WHERE matches for it."""
    #: The variable, without `?`.
    variable: str
    label: str
    #: The IRIs of the nodes the query's WHERE matches for the variable, sorted.
    nodes: tuple[str, ...]
    #: The steps from each of them to the one device it belongs to, when the graph has such a path for all.
    path: tuple[Step, ...] = ()
    #: The name of the first node's device, along `path` (its `device_name`).
    device: str | None = None
    #: The predicate the query writes the label with: `rdfs:label`, or `:name` in the simple ontology.
    predicate: str = str(RDFS.label)


def _labelled(node: Any, names: frozenset[URIRef], found: list[tuple[Variable, URIRef, Literal]]) -> None:
    """Each `?x <name> "constant"` of the algebra, `<name>` one of `names`, in order, once."""
    if isinstance(node, CompValue):
        if node.name == "BGP":
            for subject, predicate, obj in node.triples:
                if (isinstance(subject, Variable) and predicate in names and isinstance(obj, Literal)
                        and (subject, predicate, obj) not in found):
                    found.append((subject, predicate, obj))
        for value in node.values():
            _labelled(value, names, found)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _labelled(value, names, found)


def _where(node: Any) -> Any:
    """The WHERE pattern of a SELECT: beneath its projection, its modifiers, its aggregation and its HAVING (a
    Filter over the aggregation). A Filter of the WHERE stays, and the BINDs of its top are left out: a BIND
    removes no row."""
    while True:
        name = getattr(node, "name", None)
        if name == "Filter" and getattr(node.p, "name", None) == "AggregateJoin":
            node = node.p
        elif name in _ABOVE_WHERE:
            node = node.p
        else:
            return node


def matched(graph: rdflib.Graph, parsed: Query, variable: Variable) -> list[str]:
    """The IRIs of the nodes the query's WHERE matches for `variable`, sorted: the query run on `graph` with that
    variable alone selected, DISTINCT, without its LIMIT."""
    project = CompValue("Project", p=_where(parsed.algebra.p), PV=[variable])
    probe = CompValue("SelectQuery", p=CompValue("Distinct", p=project), PV=[variable])
    return sorted({str(row[0]) for row in graph.query(Query(parsed.prologue, probe)) if isinstance(row[0], URIRef)})


def _paths(graph: rdflib.Graph, node: URIRef, devices: set[Any]) -> dict[tuple[Step, ...], set[Any]]:
    """The paths of one or two steps, either way, from `node` to a device, each with the devices it reaches. Not
    through a literal (two nodes of the same `:factKind`), nor by `rdf:type`."""
    def steps(start: Any) -> list[tuple[Step, Any]]:
        out = [((str(p), False), o) for p, o in graph.predicate_objects(start) if p != RDF.type]
        back = [((str(p), True), s) for s, p in graph.subject_predicates(start) if p != RDF.type]
        return [(step, end) for step, end in out + back if isinstance(end, URIRef)]

    paths: dict[tuple[Step, ...], set[Any]] = {}
    for first, middle in steps(node):
        if middle in devices:
            paths.setdefault((first,), set()).add(middle)
        for second, end in steps(middle):
            if end in devices and end != node:
                paths.setdefault((first, second), set()).add(end)
    return paths


def device_path(graph: rdflib.Graph, nodes: list[str], device_class: str,
                device_name: str = str(RDFS.label)) -> tuple[tuple[Step, ...], str | None]:
    """The shortest path (then the first by its IRIs) that takes each of `nodes` to exactly one device, and the name
    (`device_name`) of the first node's device; `((), None)` when there is none."""
    devices = set(graph.subjects(RDF.type, URIRef(device_class)))
    if not devices or not nodes:
        return (), None
    reached = [_paths(graph, URIRef(node), devices) for node in nodes]
    common = set.intersection(*({path for path, ends in paths.items() if len(ends) == 1} for paths in reached))
    if not common:
        return (), None
    path = min(common, key=lambda item: (len(item), item))
    [device] = reached[0][path]
    name = graph.value(device, URIRef(device_name))
    return path, str(name) if name is not None else None


def shared_labels(query: str, graph: rdflib.Graph | None, device_class: str,
                  names: tuple[str, ...] = (str(RDFS.label),),
                  device_name: str = str(RDFS.label)) -> list[SharedLabel]:
    """For each `?x <name> "constant"` of a SELECT (`<name>` one of `names`, `rdfs:label` in the pipeline's graph)
    that does not select `?x`, and whose value several nodes of `graph` carry, the nodes the query matches for `?x`,
    when they are two or more. `query` is the query as it runs (its prefixes declared): it parses."""
    if graph is None or not any(sparql_local(name) in query for name in names):
        return []
    parsed = prepareQuery(query)
    if parsed.algebra.name != "SelectQuery":
        return []
    selected = set(parsed.algebra.get("PV") or [])
    labelled: list[tuple[Variable, URIRef, Literal]] = []
    _labelled(parsed.algebra.p, frozenset(URIRef(name) for name in names), labelled)
    found = []
    for variable, predicate, label in labelled:
        if variable in selected or len(set(graph.subjects(predicate, label))) < 2:
            continue
        nodes = matched(graph, parsed, variable)
        if len(nodes) < 2:
            continue
        path, device = device_path(graph, nodes, device_class, device_name)
        found.append(SharedLabel(str(variable), str(label), tuple(nodes), path, device, str(predicate)))
    return found


def sparql_local(iri: str) -> str:
    """An IRI's local name, what a query writes of it whatever its prefix: `label` of `rdfs:label`."""
    return iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
