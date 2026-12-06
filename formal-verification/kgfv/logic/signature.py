"""The vocabulary Σ of the ontology and its axioms, by how they are translated.

* **Horn axioms** become derivation rules of the theory (closed by Clark
  completion in ``theory.py``): ``SubClassOf`` and ``SubPropertyOf`` between
  named terms, named ``rdfs:domain`` / ``rdfs:range``, ``SymmetricProperty`` and
  ``inverseOf`` (unfolded once).
* **Integrity constraints** are checked against the closed model, never used to
  derive: functional, inverse-functional, irreflexive and asymmetric
  properties, class disjointness (``disjointWith``, ``AllDisjointClasses``, the
  disjointness half of ``disjointUnionOf``), union domains and ``hasKey``.
* **Untranslated axioms** are listed with the reason: transitivity,
  restrictions and other anonymous class expressions, the covering half of
  ``disjointUnionOf``, and gUFO punning (classes and properties typed as gUFO
  individuals, a meta-level statement).

The Horn program must be acyclic, so that its completion has exactly one model
(its least model); ``build_signature`` raises otherwise.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from rdflib import OWL, RDF, RDFS, BNode, Graph, Literal, URIRef
from rdflib.collection import Collection

from ..rdfutil import local_name
from .ontology import BUILTIN_NAMESPACES, Ontology, OntologyError

GUFO = "http://purl.org/nemo/gufo#"
RESERVED = {"rank", "Ind", "Action", "true", "false"}


class TranslationError(OntologyError):
    """The ontology falls outside the translated fragment in a way that would
    make the theory unsound (a cyclic Horn program)."""


@dataclass
class ClassInfo:
    iri: URIRef
    name: str
    subclasses: set[URIRef] = field(default_factory=set)


@dataclass
class PropertyInfo:
    iri: URIRef
    name: str
    kind: str  # object | data
    subproperties: set[URIRef] = field(default_factory=set)
    domains: set[URIRef] = field(default_factory=set)
    union_domains: list[tuple[URIRef, ...]] = field(default_factory=list)
    ranges: set[URIRef] = field(default_factory=set)
    datatype: URIRef | None = None
    functional: bool = False
    inverse_functional: bool = False
    irreflexive: bool = False
    asymmetric: bool = False
    symmetric: bool = False
    transitive: bool = False
    inverses: set[URIRef] = field(default_factory=set)
    deprecated: bool = False


@dataclass
class Disjointness:
    source: str
    members: tuple[URIRef, ...]


@dataclass
class Key:
    cls: URIRef
    properties: tuple[URIRef, ...]


@dataclass
class Signature:
    classes: dict[URIRef, ClassInfo]
    properties: dict[URIRef, PropertyInfo]
    disjoint: list[Disjointness]
    keys: list[Key]
    untranslated: list[dict[str, str]]
    names: dict[URIRef, str]

    def name(self, iri: URIRef) -> str:
        return self.names[iri]

    @property
    def object_properties(self) -> dict[URIRef, PropertyInfo]:
        return {iri: p for iri, p in self.properties.items() if p.kind == "object"}

    @property
    def data_properties(self) -> dict[URIRef, PropertyInfo]:
        return {iri: p for iri, p in self.properties.items() if p.kind == "data"}

    def horn_axiom_count(self) -> dict[str, int]:
        return {
            "SubClassOf": sum(len(c.subclasses) for c in self.classes.values()),
            "SubPropertyOf": sum(len(p.subproperties) for p in self.properties.values()),
            "Domain": sum(len(p.domains) for p in self.properties.values()),
            "Range": sum(len(p.ranges) for p in self.object_properties.values()),
            "SymmetricProperty": sum(p.symmetric for p in self.properties.values()),
            "InverseObjectProperties": sum(len(p.inverses) for p in self.properties.values()) // 2,
        }

    def constraint_count(self) -> dict[str, int]:
        return {
            "FunctionalProperty": sum(p.functional for p in self.properties.values()),
            "InverseFunctionalProperty": sum(p.inverse_functional for p in self.properties.values()),
            "IrreflexiveProperty": sum(p.irreflexive for p in self.properties.values()),
            "AsymmetricProperty": sum(p.asymmetric for p in self.properties.values()),
            "Disjointness": len(self.disjoint),
            "UnionDomain": sum(len(p.union_domains) for p in self.properties.values()),
            "HasKey": len(self.keys),
        }

    def summary(self) -> dict[str, object]:
        reasons = Counter(item["reason"] for item in self.untranslated)
        return {
            "classes": len(self.classes),
            "object_properties": len(self.object_properties),
            "data_properties": len(self.data_properties),
            "horn_axioms": self.horn_axiom_count(),
            "integrity_constraints": self.constraint_count(),
            "untranslated": dict(reasons),
            "untranslated_axioms": self.untranslated,
        }


def _symbol(iri: URIRef, taken: set[str]) -> str:
    base = local_name(iri)
    if str(iri).startswith(GUFO):
        base = f"gufo_{base}"
    name = base if base not in RESERVED else f"{base}_"
    suffix = 2
    while name in taken:
        name = f"{base}_{suffix}"
        suffix += 1
    taken.add(name)
    return name


def _members(graph: Graph, node: object) -> list[object]:
    try:
        return list(Collection(graph, node))
    except Exception:  # not a well-formed RDF list
        return []


def _describe(graph: Graph, node: object) -> str:
    if isinstance(node, URIRef):
        return local_name(node)
    if isinstance(node, BNode):
        for kind in (OWL.someValuesFrom, OWL.allValuesFrom, OWL.hasValue, OWL.qualifiedCardinality,
                     OWL.minQualifiedCardinality, OWL.maxQualifiedCardinality, OWL.cardinality,
                     OWL.minCardinality, OWL.maxCardinality):
            value = graph.value(node, kind)
            if value is not None:
                prop = graph.value(node, OWL.onProperty)
                return f"{local_name(kind)}({local_name(prop) if prop else '?'}, {local_name(value) if not isinstance(value, Literal) else value})"
        for kind in (OWL.unionOf, OWL.intersectionOf):
            value = graph.value(node, kind)
            if value is not None:
                return f"{local_name(kind)}({', '.join(_describe(graph, m) for m in _members(graph, value))})"
        value = graph.value(node, OWL.complementOf)
        if value is not None:
            return f"complementOf({_describe(graph, value)})"
        return "<anonymous class>"
    return str(node)


def build_signature(onto: Ontology) -> Signature:
    g = onto.tbox
    untranslated: list[dict[str, str]] = []

    def skip(axiom: str, reason: str) -> None:
        untranslated.append({"axiom": axiom, "reason": reason})

    class_iris = sorted({c for c in g.subjects(RDF.type, OWL.Class) if isinstance(c, URIRef)}, key=str)
    object_iris = sorted({p for p in g.subjects(RDF.type, OWL.ObjectProperty) if isinstance(p, URIRef)}, key=str)
    data_iris = sorted({p for p in g.subjects(RDF.type, OWL.DatatypeProperty) if isinstance(p, URIRef)}, key=str)
    taken: set[str] = set()
    names: dict[URIRef, str] = {}
    for iri in class_iris + object_iris + data_iris:
        names[iri] = _symbol(iri, taken)
    classes = {iri: ClassInfo(iri, names[iri]) for iri in class_iris}
    properties = {iri: PropertyInfo(iri, names[iri], "object") for iri in object_iris}
    properties.update({iri: PropertyInfo(iri, names[iri], "data") for iri in data_iris})

    for sub, sup in g.subject_objects(RDFS.subClassOf):
        if isinstance(sub, URIRef) and isinstance(sup, URIRef) and sub in classes and sup in classes:
            if sub != sup:
                classes[sup].subclasses.add(sub)
        elif sup != OWL.Thing:
            skip(f"SubClassOf({_describe(g, sub)}, {_describe(g, sup)})", "anonymous class expression (restriction)")
    for a, b in g.subject_objects(OWL.equivalentClass):
        skip(f"EquivalentClasses({_describe(g, a)}, {_describe(g, b)})", "equivalent classes")
    for sub, sup in g.subject_objects(RDFS.subPropertyOf):
        if sub in properties and sup in properties and properties[sub].kind == properties[sup].kind:
            if sub != sup:
                properties[sup].subproperties.add(sub)
        else:
            skip(f"SubPropertyOf({_describe(g, sub)}, {_describe(g, sup)})", "property outside the signature")

    for prop, dom in g.subject_objects(RDFS.domain):
        if prop not in properties:
            continue
        info = properties[prop]
        if isinstance(dom, URIRef) and dom in classes:
            info.domains.add(dom)
        elif isinstance(dom, BNode) and g.value(dom, OWL.unionOf) is not None:
            members = tuple(m for m in _members(g, g.value(dom, OWL.unionOf)) if isinstance(m, URIRef) and m in classes)
            info.union_domains.append(members)
        elif dom != OWL.Thing:
            skip(f"Domain({info.name}, {_describe(g, dom)})", "anonymous class expression (restriction)")
    for prop, rng in g.subject_objects(RDFS.range):
        if prop not in properties:
            continue
        info = properties[prop]
        if info.kind == "data":
            if isinstance(rng, URIRef):
                info.datatype = rng
            continue
        if isinstance(rng, URIRef) and rng in classes:
            info.ranges.add(rng)
        elif rng != OWL.Thing:
            skip(f"Range({info.name}, {_describe(g, rng)})", "anonymous class expression (restriction)")

    flags = {
        OWL.FunctionalProperty: "functional",
        OWL.InverseFunctionalProperty: "inverse_functional",
        OWL.IrreflexiveProperty: "irreflexive",
        OWL.AsymmetricProperty: "asymmetric",
        OWL.SymmetricProperty: "symmetric",
        OWL.TransitiveProperty: "transitive",
    }
    for kind, attr in flags.items():
        for prop in g.subjects(RDF.type, kind):
            if prop in properties:
                setattr(properties[prop], attr, True)
                if attr == "transitive":
                    skip(f"TransitiveProperty({properties[prop].name})", "transitivity (not first-order definable)")
    for kind in (OWL.ReflexiveProperty,):
        for prop in g.subjects(RDF.type, kind):
            skip(f"{local_name(kind)}({_describe(g, prop)})", "reflexivity")
    for chain_prop in g.subjects(OWL.propertyChainAxiom, None):
        skip(f"SubPropertyChainOf(…, {_describe(g, chain_prop)})", "property chain")
    for a, b in g.subject_objects(OWL.inverseOf):
        if a in properties and b in properties:
            properties[a].inverses.add(b)
            properties[b].inverses.add(a)
    for prop in g.subjects(OWL.deprecated, Literal(True)):
        if prop in properties:
            properties[prop].deprecated = True

    disjoint: list[Disjointness] = []
    for a, b in g.subject_objects(OWL.disjointWith):
        if a in classes and b in classes:
            disjoint.append(Disjointness(f"DisjointClasses({names[a]}, {names[b]})", (a, b)))
        else:
            skip(f"DisjointClasses({_describe(g, a)}, {_describe(g, b)})", "anonymous class expression (restriction)")
    for node in g.subjects(RDF.type, OWL.AllDisjointClasses):
        members = tuple(m for m in _members(g, g.value(node, OWL.members)) if m in classes)
        if len(members) > 1:
            disjoint.append(Disjointness(f"AllDisjointClasses({len(members)} classes: {', '.join(names[m] for m in members[:4])}{', …' if len(members) > 4 else ''})", members))
    for cls, node in g.subject_objects(OWL.disjointUnionOf):
        members = tuple(m for m in _members(g, node) if m in classes)
        if len(members) > 1:
            disjoint.append(Disjointness(f"DisjointUnion({_describe(g, cls)}: {', '.join(names[m] for m in members)})", members))
        skip(f"DisjointUnion({_describe(g, cls)}) covering part", "covering axiom (not Horn)")
    for cls in g.subjects(OWL.complementOf, None):
        skip(_describe(g, cls), "complement")

    keys: list[Key] = []
    for cls, node in g.subject_objects(OWL.hasKey):
        props = tuple(p for p in _members(g, node) if p in properties)
        if cls in classes and props:
            keys.append(Key(cls, props))

    # gUFO punning: classes and properties typed as instances of gUFO classes.
    punned = Counter()
    for subject, obj in g.subject_objects(RDF.type):
        if (subject in classes or subject in properties) and isinstance(obj, URIRef) and not str(obj).startswith(BUILTIN_NAMESPACES):
            punned[local_name(obj)] += 1
    for meta, count in sorted(punned.items()):
        skip(f"{count} term(s) typed gufo:{meta}", "punning (meta-level statement about a class or property)")

    sig = Signature(classes, properties, sorted(disjoint, key=lambda d: d.source), keys, untranslated, names)
    _check_acyclic(sig)
    return sig


def horn_dependencies(sig: Signature) -> dict[URIRef, set[URIRef]]:
    """predicate -> predicates its completion refers to."""
    deps: dict[URIRef, set[URIRef]] = defaultdict(set)
    for iri, cls in sig.classes.items():
        deps[iri] |= cls.subclasses
    for iri, prop in sig.properties.items():
        deps[iri] |= prop.subproperties
        for inverse in prop.inverses:
            deps[iri] |= sig.properties[inverse].subproperties
        for cls in prop.domains:
            deps[cls].add(iri)
        for cls in prop.ranges:
            deps[cls].add(iri)
    return deps


def _check_acyclic(sig: Signature) -> None:
    deps = horn_dependencies(sig)
    state: dict[URIRef, int] = {}
    stack: list[URIRef] = []

    def visit(node: URIRef) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in deps.get(node, ()):
            if state.get(nxt) == 1:
                cycle = stack[stack.index(nxt):] + [nxt]
                raise TranslationError(
                    "The Horn part of the ontology is cyclic, so its completion would not have a unique model: "
                    + " -> ".join(sig.names.get(n, str(n)) for n in cycle)
                )
            if nxt not in state:
                visit(nxt)
        stack.pop()
        state[node] = 2

    for node in list(deps):
        if node not in state:
            visit(node)
