"""The # Ontology section of KG_sparql_full's prompt, in sentences, from the ontology the graph is built in.

`python -m sut.KG_sparql_full.ontology.verbalize` prints it; prompts/default.txt holds its output, under its heading,
and tests/test_kg_sparql_full.py checks the two still agree. The sentences are those of KG_full_context's section,
for the terms both name, and baseV2 (2.0.0) adds three kinds (ontology_correction.md of ibn-agentic-ai-eval):

- the named inverses (:hosts of :hostedOn...), which the graph never stores: one sentence each, after the relations,
  and none of the relation sentences, so that the model walks the stored relation backwards instead (`^:hostedOn`);
- :configurable, true when an operator writes the value in the device's configuration, false when the device reports
  it, the build derives it or the inventory states it (point 8): one sentence per stored relation, and one for
  :ObservedState, which annotates the class;
- :ObservedState, the ARP and MAC tables and their entries: an ordinary superclass, verbalized as the others are.

Relations and subclasses follow the order of their local names, as Python sorts them (`addrDenotesSubnet` before
`addr_prefix`); the classes of a union, that of theirs.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, XSD

ONTOLOGY = Path(__file__).with_name("ontologyMultiLayers.ttl")
NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
CONFIGURABLE = URIRef(NS + "configurable")
HEADING = "# Ontology"

#: The datatypes of the graph's values, as a sentence names them.
VALUES = {XSD.string: "a string value", XSD.integer: "an integer value", XSD.boolean: "a boolean value",
          XSD.dateTime: "a date-time value"}

INTRO = (
    "A multi-layer model of a network's control plane (L1, L2, L3, L4, QoS and services), in sentences. It is a "
    "schema: it names no device of this lab and holds no state. A relation appears once for each pair of classes it "
    "links, and a class once for each relation it takes part in. Classes and relations are named as the ontology "
    "writes them.\n\n"
    "A relation is configurable when an operator writes its value in a device's configuration. One that is not is "
    "a fact the device reports when it is read (its ARP and MAC tables, the protocol of a route it computed, its "
    "hardware addresses and operating system), that the graph build derives, or that the lab inventory states.\n\n"
    "Each relation is stored in one direction only. Where the ontology names its inverse, the graph never holds the "
    "inverse: a query walks the stored relation backwards (`?chassis ^:hostedOn ?device`)."
)


def local(term: URIRef) -> str:
    return str(term)[len(NS):] if str(term).startswith(NS) else str(term).rsplit("#", 1)[-1]


def article(name: str) -> str:
    """`An` before a vowel sound: AddressObject, ARPEntry, L3Interface, MLAGDomain, MlagId; `A` before NATRule,
    MACAddress, DHCPPool, VLANid."""
    return "An" if name[0] in "AEIOU" or name.startswith(("L1", "L2", "L3", "MLAG", "Mlag")) else "A"


def _members(graph: Graph, node) -> list[URIRef]:
    """The classes a domain or range names: one class, or each of an owl:unionOf."""
    if isinstance(node, BNode):
        union = graph.value(node, OWL.unionOf)
        return sorted(Collection(graph, union), key=local) if union is not None else []
    return [node]


def _classes(graph: Graph, prop: URIRef, which: URIRef) -> list[URIRef]:
    return sorted({member for node in graph.objects(prop, which) for member in _members(graph, node)}, key=local)


def _configurable(graph: Graph, term: URIRef) -> bool | None:
    value = graph.value(term, CONFIGURABLE)
    return value.toPython() if isinstance(value, Literal) else None


#: Whether a relation's sentence for one pair of classes is kept: (relation, its class, the class or datatype it
#: links to), each class by its local name, None for any object or any value; and whether its value is a datatype's.
KeepPair = Callable[[str, "str | None", "str | None", bool], bool]
#: Whether a sentence about a class is kept: (the class, the class it is a kind of, or None).
KeepClass = Callable[[str, "str | None"], bool]


def verbalize(graph: Graph, *, keep_pair: KeepPair | None = None, keep_class: KeepClass | None = None,
              intro: str = INTRO) -> str:
    """The section's body: the introduction, then a paragraph of subclasses, one of relations, one of inverses.

    With `keep_pair` and `keep_class`, only the sentences they keep: the part of the ontology one domain reads
    (KG_sparql_full_specialists' `domains`). A relation's sentence of facts (functional, configurable, deprecated)
    stays when one of its pair sentences does, and an inverse's when the relation it is the inverse of does. Without
    them, the whole section, as the prompt of KG_sparql_full holds it."""
    inverses = {name: stored for name, stored in graph.subject_objects(OWL.inverseOf)
                if str(name).startswith(NS)}
    subclasses = sorted(((sub, sup) for sub, sup in graph.subject_objects(RDFS.subClassOf)
                         if str(sub).startswith(NS) and str(sup).startswith(NS)),
                        key=lambda pair: (local(pair[0]), local(pair[1])))
    kinds = [f"{article(local(sub))} {local(sub)} is a kind of {local(sup)}." for sub, sup in subclasses
             if keep_class is None or keep_class(local(sub), local(sup))]
    for cls in sorted({cls for cls in graph.subjects(CONFIGURABLE, None) if (cls, RDF.type, OWL.Class) in graph},
                      key=local):
        if _configurable(graph, cls) is False and (keep_class is None or keep_class(local(cls), None)):
            kinds.append(f"No relation of {article(local(cls)).lower()} {local(cls)} is configurable: the device "
                         f"reports it when it is read.")

    properties = {prop for kind in (OWL.ObjectProperty, OWL.DatatypeProperty)
                  for prop in graph.subjects(RDF.type, kind)
                  if str(prop).startswith(NS) and prop not in inverses}
    relations: list[str] = []
    kept_relations: set[str] = set()
    for prop in sorted(properties, key=local):
        name = local(prop)
        datatype = (OWL.DatatypeProperty in set(graph.objects(prop, RDF.type))
                    and OWL.ObjectProperty not in set(graph.objects(prop, RDF.type)))
        domains = _classes(graph, prop, RDFS.domain) or [None]
        ranges = _classes(graph, prop, RDFS.range) or [None]
        pairs = 0
        for domain in domains:
            subject = f"{article(local(domain))} {local(domain)}" if domain is not None else "Any object"
            for rng in ranges:
                if keep_pair is not None and not keep_pair(name, local(domain) if domain is not None else None,
                                                           local(rng) if rng is not None else None, datatype):
                    continue
                pairs += 1
                if datatype:
                    value = VALUES.get(rng, f"a {local(rng)} value") if rng is not None else "a value"
                    relations.append(f"{subject} can hold {value} through the relation {name}.")
                else:
                    target = f"{article(local(rng)).lower()} {local(rng)}" if rng is not None else "any object"
                    relations.append(f"{subject} can be linked to {target} by the relation {name}.")
        if not pairs:
            continue
        kept_relations.add(name)
        facts = []
        if (prop, RDF.type, OWL.FunctionalProperty) in graph:
            facts.append("has one value per object")
        configurable = _configurable(graph, prop)
        if configurable is not None:
            facts.append("is configurable" if configurable else "is not configurable")
        if facts:
            relations.append(f"The relation {name} {' and '.join(facts)}.")
        if graph.value(prop, OWL.deprecated) is not None and graph.value(prop, OWL.deprecated).toPython():
            relations.append(f"The term {name} is deprecated.")

    named = [f"The relation {local(name)} is the inverse of {local(stored)}: the graph never stores it."
             for name, stored in sorted(inverses.items(), key=lambda item: local(item[0]))
             if str(stored).startswith(NS) and local(stored) in kept_relations]
    return "\n\n".join(part for part in [intro, "\n".join(kinds), "\n".join(relations), "\n".join(named)]
                       if part or keep_pair is None)


def section(path: Path = ONTOLOGY) -> str:
    """The section as the prompt holds it: its heading, then its body."""
    return f"{HEADING}\n\n{verbalize(Graph().parse(path))}"


if __name__ == "__main__":
    sys.stdout.write(section(Path(sys.argv[1]) if len(sys.argv) > 1 else ONTOLOGY) + "\n")
