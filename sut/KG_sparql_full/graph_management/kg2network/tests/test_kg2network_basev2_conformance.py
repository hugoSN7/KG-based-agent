"""The compiler speaks baseV2 only.

The package was ported from the base ontology. These checks keep the two from mixing
again: no code constant names a term baseV2 dropped, and every class and predicate the
registry, the seat inputs or the consumed-predicate declarations name is one the
ontology this SUT ships declares.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from rdflib import OWL, RDF, Graph, URIRef

from sut.KG_sparql_full.graph_management.kg2network import consumed, registry

PACKAGE = Path(__file__).resolve().parents[1]
ONTOLOGY = PACKAGE.parents[1] / "ontology" / "ontologyMultiLayers.ttl"
NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"

#: Declared by the base ontology and absent from baseV2, with what replaced them.
REMOVED = {
    ":VirtualMachine": ":Device",
    ":L3Address": ":L3Interface :interfaceAddress",
    ":hasIpValue": ":interfaceAddress",
    ":ipAttachedTo": ":interfaceAddress on the interface",
    ":ipBelongsToSubnet": ":interfaceInSubnet",
    ":taggedWith": ":accessVlan / :trunkAllowedVlan",
    ":ForwardingL3": ":Device :ipForwarding",
}


def _declared() -> set[str]:
    graph = Graph().parse(ONTOLOGY)
    out: set[str] = set()
    for kind in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty,
                 OWL.AnnotationProperty, RDF.Property):
        for subject in graph.subjects(RDF.type, kind):
            if isinstance(subject, URIRef) and str(subject).startswith(NS):
                out.add(":" + str(subject)[len(NS):])
    return out


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                ids.add(id(body[0].value))
    return ids


def test_the_removed_terms_are_really_gone_from_the_shipped_ontology() -> None:
    assert not set(REMOVED) & _declared()


def test_no_code_constant_names_a_removed_base_term() -> None:
    """Docstrings may record the port; a string the code uses may not."""
    pattern = re.compile("|".join(re.escape(term) + r"\b" for term in REMOVED))
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = _docstring_ids(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings):
                for match in pattern.finditer(node.value):
                    found.append(f"{path.relative_to(PACKAGE)}:{node.lineno}: {match.group(0)}")
    assert found == [], found


def test_every_term_the_compiler_grants_or_reads_is_declared_by_baseV2() -> None:
    declared = _declared()
    named: set[str] = set()
    for cls, predicates in registry.SUPPORT.items():
        named.add(cls)
        named.update(predicates)
    for cls, predicates in registry.SEAT_INPUTS.items():
        named.add(cls)
        named.update(predicates)
    named.update(registry.REMOVAL_COMPLETE)
    for declared_set in (consumed.CONSUMED_PROJECT_PREDICATES,
                         consumed.NEUTRAL_RIDER_PREDICATES,
                         consumed.VALIDATION_ONLY_PREDICATES):
        named.update(term.lstrip("^") for term in declared_set)
    undeclared = sorted(term for term in named
                        if term.startswith(":") and term not in declared)
    assert undeclared == [], undeclared
