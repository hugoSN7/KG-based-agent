"""The five domains of the specialists, checked against what KG_sparql_full and KG_sparql_simple ship: their ontologies
(baseV2, simpleV2), the `# Ontology` section of their prompts, and the query examples and class schemas their
retrieval indexes. A class, relation, type or key added there without a home here fails here, before a specialist is
left without it."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from rdflib import OWL, RDF, Graph, URIRef

from sut.common.langchain.delegation import prompt_sections
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.ontology import verbalize
from sut.KG_sparql_full_specialists import domains
from sut.KG_sparql_simple import rdf as simple_rdf
from sut.KG_sparql_simple.vocabulary import SIMPLE

ROOT = Path(__file__).resolve().parents[3]
SIMPLE_PROMPT = ROOT / "sut" / "KG_sparql_simple" / "prompts" / "default.txt"


def local(term) -> str:
    return str(term).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def named(graph: Graph, *kinds) -> set[str]:
    return {local(term) for kind in kinds for term in graph.subjects(RDF.type, kind) if isinstance(term, URIRef)}


def simple_section() -> str:
    return prompt_sections(SIMPLE_PROMPT.read_text(encoding="utf-8"))["Ontology"]


@pytest.fixture(scope="module")
def full_slices() -> dict[str, str]:
    return {domain: domains.full_section(domain) for domain in domains.DOMAINS}


# --- baseV2 ---------------------------------------------------------------------------------------

def test_every_class_of_basev2_has_one_home():
    classes = named(Graph().parse(verbalize.ONTOLOGY), OWL.Class)
    placed = [*domains.FULL_ANCHORS, *(cls for listed in domains.FULL_CLASSES.values() for cls in listed)]
    assert len(placed) == len(set(placed)), "a class is placed twice"
    assert set(placed) == classes
    assert {domains.full_home(cls) for cls in classes} == {*domains.DOMAINS, domains.ANCHOR}
    with pytest.raises(KeyError, match="FULL_CLASSES"):
        domains.full_home("NotAClass")


def test_every_relation_of_basev2_is_read_by_a_domain():
    graph = Graph().parse(verbalize.ONTOLOGY)
    relations = named(graph, OWL.ObjectProperty, OWL.DatatypeProperty)
    read = domains.full_relation_domains()
    # A relation no domain reads is an inverse the graph never stores: a slice names it beside its stored relation.
    inverses = {local(term) for pair in graph.subject_objects(OWL.inverseOf) for term in pair}
    assert relations - set(read) <= inverses, relations - set(read) - inverses
    assert set(domains.FULL_RELATION_DOMAINS) <= relations
    # Read by every domain: where a fact comes from, and a device's operating system.
    every = frozenset(domains.DOMAINS)
    assert {name for name, reading in read.items() if reading == every} == {
        "factKind", "observedAt", "osVendor", "osVersion", "runsOS"}
    # A relation between two domains is read by both; a device's forwarding by routing alone.
    assert read["interfacePartOfZone"] == {"routing", "filtering"}
    assert read["ipForwarding"] == {"routing"}


def test_every_sentence_of_the_ontology_section_reaches_a_domain(full_slices):
    body = verbalize.section().split("\n", 1)[1]
    sentences = [line for line in body.splitlines() if line.strip()]
    missing = [line for line in sentences if not any(line in text for text in full_slices.values())]
    assert missing == []
    # Each slice is a part of the section, its introduction kept, in the same order.
    for domain, text in full_slices.items():
        kept = [line for line in text.splitlines() if line.strip()]
        assert kept[0] == sentences[0] and len(kept) < len(sentences), domain
        positions = [sentences.index(line) for line in kept]
        assert positions == sorted(positions), domain


def test_a_slice_holds_its_classes_and_names_the_others_only_at_a_boundary(full_slices):
    names = {domain: set(re.findall(r"\b[a-z]\w+\b", text)) for domain, text in full_slices.items()}
    assert {"routeNextHop", "ipForwarding", "interfacePartOfZone"} <= names["routing"]
    assert not {"fw_action", "assignsDefaultGateway"} & names["routing"]
    assert {"interfacePartOfZone", "fw_action"} <= names["filtering"]
    assert not {"routeNextHop", "accessVlan"} & names["qos"]
    # The whole section with no filter is the prompt's, unchanged.
    assert verbalize.verbalize(Graph().parse(verbalize.ONTOLOGY)) in verbalize.section()


# --- simpleV2 -------------------------------------------------------------------------------------

def test_every_type_and_key_of_simplev2_has_a_home():
    graph = Graph().parse(simple_rdf.ONTOLOGY)
    types = named(graph, OWL.Class)
    placed = [*domains.SIMPLE_ANCHOR_TYPES, *(name for listed in domains.SIMPLE_TYPES.values() for name in listed)]
    assert len(placed) == len(set(placed)) and set(placed) == types
    keys = named(graph, OWL.ObjectProperty, OWL.DatatypeProperty, RDF.Property)
    known = set(domains.SIMPLE_ANCHOR_KEYS).union(*domains.SIMPLE_KEYS.values())
    assert keys == known, (keys - known, known - keys)


def test_every_sentence_of_the_simple_section_reaches_its_domains():
    section = simple_section()
    slices = {domain: domains.simple_section(domain, section) for domain in domains.DOMAINS}
    for piece, kind, reading in domains.simple_sentences(section):
        if not piece:
            continue
        for domain in (domains.DOMAINS if domains.ANCHOR in reading else reading):
            assert piece in slices[domain], (domain, kind, piece[:80])
    # A Device bullet keeps the sentences of the domain and the anchors only.
    assert "`ip_forwarding`" in slices["routing"] and "`ip_forwarding`" not in slices["qos"]
    assert "`shaping_rate`" in slices["qos"] and "`shaping_rate`" not in slices["routing"]
    assert all(len(text) < len(section) for text in slices.values())


def test_a_key_no_domain_holds_fails_loudly():
    with pytest.raises(KeyError, match="SIMPLE_SENTENCE_DOMAINS"):
        domains.simple_sentences("- Interface: an interface. `not_a_key` is a value.")
    with pytest.raises(KeyError, match="SIMPLE_TYPE_DOMAINS"):
        domains.simple_sentences("- Widget: a widget.")


# --- what each domain retrieves -------------------------------------------------------------------

def stored(vocabulary: sparql.Vocabulary) -> list[dict[str, str]]:
    """The retrieval's documents, as `Index.search` hands them to its filter."""
    return [{**doc.metadata, "question": doc.page_content}
            for doc in index_module.Index("unused", vocabulary=vocabulary).documents()]


@pytest.mark.parametrize("name", ["full", "simple"])
def test_every_example_and_schema_is_retrieved_by_a_domain_and_every_domain_has_its_own(name):
    vocabulary, partition = ((sparql.FULL, domains.full_partition()) if name == "full" else
                             (SIMPLE, domains.simple_partition(simple_section)))
    documents = [doc for doc in stored(vocabulary) if doc["doc_type"] in (index_module.EXAMPLES, index_module.CLASSES)]
    keeps = {domain: partition.keep(domain) for domain in domains.DOMAINS}
    kept = {domain: [doc for doc in documents if keeps[domain](doc)] for domain in domains.DOMAINS}
    orphans = [doc["iri"] for doc in documents if not any(doc in listed for listed in kept.values())]
    assert orphans == []
    for domain in domains.DOMAINS:
        own = [doc for doc in kept[domain] if doc["doc_type"] == index_module.EXAMPLES
               and not all(keeps[other](doc) for other in domains.DOMAINS)]
        assert own, f"no query example is the {domain} domain's own"
        shapes = {local(doc["iri"]) for doc in kept[domain] if doc["doc_type"] == index_module.CLASSES}
        assert shapes == partition.domain_classes[domain] | partition.anchor_classes


def test_the_domains_read_the_retrievals_type_of_class_schemas():
    assert domains.CLASS_SCHEMAS == index_module.CLASSES


def test_a_node_named_by_its_id_counts_as_its_class():
    partition = domains.full_partition()
    assert partition.term("L3Interface_node1_eth8_998") == "L3Interface"
    assert partition.term("Routing_Table_node1_default") == "Routing_Table"
    assert partition.term("routeNextHop") == "routeNextHop"
    query = "DESCRIBE :L3Interface_node1_eth8_998"
    assert partition.keeps_query("routing", query) and not partition.keeps_query("qos", query)
    # A name of another prefix is no term of the graph's own namespace.
    assert domains.query_terms("?x rdfs:label ?l ; :accessVlan ?v . d:node1 nm:x ?y") == {"accessVlan"}
