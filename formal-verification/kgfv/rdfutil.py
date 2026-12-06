from __future__ import annotations

from pathlib import Path
from typing import Iterable

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDFS

from .vocab import discover_vocabulary


LEGACY_BASE = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-ontology#"
BASE = LEGACY_BASE


def configure_vocabulary(graph: Graph) -> str:
    """Select the graph's network-management namespace.

    The original verifier silently extracted zero entities from the newer KG
    because its namespace was hard-coded.  Discovery is deliberately strict:
    ambiguous consumed local names are an input error, not an empty model.
    """

    global BASE
    namespace, info = discover_vocabulary(graph)
    BASE = str(namespace)
    return info.namespace


def load_ttl_dir(kg_dir: Path) -> tuple[Graph, list[Path]]:
    graph = Graph()
    files = sorted(kg_dir.glob("*.ttl"))
    if not files:
        raise FileNotFoundError(f"No .ttl files found in {kg_dir}")
    for path in files:
        graph.parse(path, format="turtle")
    return graph, files


def local_name(term: object) -> str:
    text = str(term)
    if "#" in text:
        return text.rsplit("#", 1)[1]
    if "/" in text:
        return text.rstrip("/").rsplit("/", 1)[-1]
    return text


def literal_text(term: object) -> str:
    if isinstance(term, Literal):
        return str(term)
    return local_name(term)


def label_for(graph: Graph, resource: URIRef) -> str:
    for label in graph.objects(resource, RDFS.label):
        return literal_text(label)
    return local_name(resource)


def names(items: Iterable[object]) -> list[str]:
    return sorted(local_name(item) for item in items)


def type_uri(class_name: str) -> URIRef:
    return URIRef(BASE + class_name)


def prop_uri(prop_name: str) -> URIRef:
    return URIRef(BASE + prop_name)


def evidence(s: str, p: str, o: str) -> dict[str, str]:
    return {"subject": s, "predicate": p, "object": o}

