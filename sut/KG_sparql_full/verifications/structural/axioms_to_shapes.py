"""The disjointness axioms of baseV2 as SHACL shapes, so that one pyshacl pass checks them with the other shapes.

`ontology/axiome_reasoner.ttl` (NetworkManagementOntology, `data/ontology/baseV2/axiome_reasoner.ttl`) is OWL, written
for a reasoner (HermiT, through owlready2 and Java): every kind of the ontology is disjoint from the others, so that a
node typed with two of them makes the ontology inconsistent. The subject runs no reasoner. Each `owl:AllDisjointClasses`
and each `owl:disjointWith` becomes, for each class C it names, one node shape:

    ax:Disjoint_C a sh:NodeShape ; sh:targetClass :C ;
        sh:property [ sh:path rdf:type ; sh:not [ sh:in ( <the other classes and their subclasses> ) ] ;
                      sh:message "..." ] .

A node of C (or of a subclass of C: pyshacl reads the hierarchy from the ontology it is given) whose types include a
class disjoint with C is a violation, its value that class. The subclasses are listed from the ontology
(`ontology/ontologyMultiLayers.ttl`), so the shapes need no reasoning at validation time.

The other half of what the axioms were written for, a relation used on a node of the wrong kind, is caught without
them by `shapes_generated_baseV2.ttl` (the domain and range of every object property, `sh:class`).

The shapes are generated, written to `shapes/axioms_generated_baseV2.ttl` and committed; a test regenerates them and
compares. An axiom of any other form raises `UnsupportedAxiom`: nothing of the file is left out silently.

    python -m sut.KG_sparql_full.verifications.structural.axioms_to_shapes --check | --write
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS

SH = Namespace("http://www.w3.org/ns/shacl#")
#: The namespace of the generated shapes.
AX = Namespace("http://www.semanticweb.org/ternardin/ontologies/2026/4/network-shapes/axioms#")
NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"

SUBJECT_DIR = Path(__file__).resolve().parents[2]
AXIOMS = SUBJECT_DIR / "ontology" / "axiome_reasoner.ttl"
ONTOLOGY = SUBJECT_DIR / "ontology" / "ontologyMultiLayers.ttl"
OUTPUT = Path(__file__).resolve().parent / "shapes" / "axioms_generated_baseV2.ttl"

HEADER = """\
# ==========================================================================
# AUTO-GENERATED FILE by verifications/structural/axioms_to_shapes.py: DO NOT EDIT BY HAND.
# The owl:AllDisjointClasses and owl:disjointWith axioms of ontology/axiome_reasoner.ttl
# (NetworkManagementOntology baseV2), one node shape per class they name: a node of the
# class must not also be typed with a class disjoint from it (or a subclass of one).
# Regenerate after any change to the axioms or the ontology's hierarchy (--write).
# ==========================================================================
"""


class UnsupportedAxiom(ValueError):
    """A statement of the axioms file the generator has no shape for."""


def local(term: URIRef) -> str:
    text = str(term)
    return text.split("#", 1)[1] if "#" in text else text.rsplit("/", 1)[-1]


def disjoint_groups(axioms: Graph) -> list[tuple[URIRef, ...]]:
    """Every group of pairwise disjoint classes the file states, in a stable order. Any statement that is neither the
    ontology's header nor part of a disjointness axiom raises `UnsupportedAxiom`."""
    used: set[tuple] = set()
    groups: list[tuple[URIRef, ...]] = []
    for ontology in axioms.subjects(RDF.type, OWL.Ontology):
        used.update(axioms.triples((ontology, None, None)))
    for axiom in axioms.subjects(RDF.type, OWL.AllDisjointClasses):
        head = axioms.value(axiom, OWL.members)
        if head is None:
            raise UnsupportedAxiom(f"an owl:AllDisjointClasses without owl:members: {axiom}")
        used.update(axioms.triples((axiom, None, None)))
        cell = head
        while cell is not None and cell != RDF.nil:
            used.update(axioms.triples((cell, None, None)))
            cell = axioms.value(cell, RDF.rest)
        members = tuple(Collection(axioms, head))
        if any(not isinstance(member, URIRef) for member in members):
            raise UnsupportedAxiom(f"an owl:AllDisjointClasses with a member that is no named class: {axiom}")
        groups.append(members)
    for first, second in axioms.subject_objects(OWL.disjointWith):
        if not (isinstance(first, URIRef) and isinstance(second, URIRef)):
            raise UnsupportedAxiom(f"an owl:disjointWith between anonymous classes: {first} {second}")
        used.add((first, OWL.disjointWith, second))
        groups.append((first, second))
    left = [triple for triple in axioms if triple not in used]
    if left:
        shown = "; ".join(" ".join(term.n3() for term in triple) for triple in sorted(left)[:5])
        raise UnsupportedAxiom(f"{len(left)} statements are no disjointness axiom: {shown}")
    return sorted(groups, key=lambda group: [str(member) for member in group])


def descendants(ontology: Graph, cls: URIRef) -> set[URIRef]:
    """The named subclasses of `cls`, at any depth, `cls` left out."""
    found: set[URIRef] = set()
    todo = [cls]
    while todo:
        for sub in ontology.subjects(RDFS.subClassOf, todo.pop()):
            if isinstance(sub, URIRef) and sub not in found and sub != cls:
                found.add(sub)
                todo.append(sub)
    return found


def generate(axioms: Graph, ontology: Graph) -> Graph:
    """The node shapes of the axioms, one per class they name."""
    forbidden: dict[URIRef, set[URIRef]] = {}
    for group in disjoint_groups(axioms):
        for cls in group:
            own = {cls, *descendants(ontology, cls)}
            others = set()
            for other in group:
                if other != cls:
                    others |= {other, *descendants(ontology, other)}
            forbidden.setdefault(cls, set()).update(others - own)
    shapes = Graph()
    shapes.bind("sh", SH)
    shapes.bind("ax", AX)
    shapes.bind("", Namespace(NS))
    for cls in sorted(forbidden, key=str):
        shape = AX[f"Disjoint_{local(cls)}"]
        prop, inner, head = BNode(f"p_{local(cls)}"), BNode(f"not_{local(cls)}"), BNode(f"in_{local(cls)}")
        shapes.add((shape, RDF.type, SH.NodeShape))
        shapes.add((shape, SH.targetClass, cls))
        shapes.add((shape, SH.property, prop))
        shapes.add((prop, SH.path, RDF.type))
        shapes.add((prop, SH["not"], inner))
        shapes.add((inner, SH["in"], head))
        Collection(shapes, head, sorted(forbidden[cls], key=str))
        shapes.add((prop, SH.message, Literal(
            f"A :{local(cls)} is not also of a class disjoint with it (ontology/axiome_reasoner.ttl): every node "
            "instantiates exactly one kind.")))
    return shapes


def generated(axioms_file: Path = AXIOMS, ontology_file: Path = ONTOLOGY) -> Graph:
    return generate(Graph().parse(axioms_file), Graph().parse(ontology_file))


def write(path: Path = OUTPUT) -> Path:
    path.write_text(HEADER + generated().serialize(format="turtle"), encoding="utf-8")
    return path


def signature(shapes: Graph) -> dict[URIRef, tuple]:
    """Each named shape as what it says (its target class, the classes it excludes, its message), and every
    statement besides theirs: what makes two files of these shapes the same, without comparing blank nodes one by
    one as `rdflib.compare.isomorphic` does (a minute on these 43 lists)."""
    said: dict[URIRef, tuple] = {}
    used: set[tuple] = set()
    for shape in shapes.subjects(RDF.type, SH.NodeShape):
        parts = []
        used.update(shapes.triples((shape, None, None)))
        for prop in shapes.objects(shape, SH.property):
            used.update(shapes.triples((prop, None, None)))
            members: list[str] = []
            for inner in shapes.objects(prop, SH["not"]):
                used.update(shapes.triples((inner, None, None)))
                for head in shapes.objects(inner, SH["in"]):
                    cell = head
                    while cell is not None and cell != RDF.nil:
                        used.update(shapes.triples((cell, None, None)))
                        cell = shapes.value(cell, RDF.rest)
                    members.extend(str(member) for member in Collection(shapes, head))
            parts.append((str(shapes.value(prop, SH.path)), tuple(sorted(members)), str(shapes.value(prop, SH.message))))
        said[shape] = (tuple(sorted(str(cls) for cls in shapes.objects(shape, SH.targetClass))), tuple(sorted(parts)))
    said[URIRef("urn:left-over")] = tuple(sorted(" ".join(term.n3() for term in triple)
                                                 for triple in shapes if triple not in used))
    return said


def in_sync(path: Path = OUTPUT) -> bool:
    """Whether the committed shapes are those the axioms and the ontology give now."""
    return path.exists() and signature(Graph().parse(path)) == signature(generated())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="exit 1 if the committed shapes are stale")
    action.add_argument("--write", action="store_true", help="regenerate the committed shapes")
    args = parser.parse_args(argv)
    if args.write:
        print(f"wrote {write()}")
        return 0
    if in_sync():
        print(f"{OUTPUT} is in sync")
        return 0
    print(f"{OUTPUT} is stale: run with --write", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
