"""The terms of KG_sparql_simple's graph: the simple ontology's (simpleV2, `ontology/ontologySimple.ttl`), as
KG_sparql_full's `sparql` module reads them (`sparql.Vocabulary`).

The prefix `:` is the simple ontology's namespace, `d:` the objects' (`d:firewall`, `d:firewall:eth1`), `nm:` the
base ontology's, where a type or a key the simple ontology does not declare is written (`rdf`). Every class's
predicates come from the ontology's `rdfs:domain` (`:id`, `:name`, `:device` included); its one-line description,
the comment of its ShEx shape, is the ontology's `rdfs:comment` (`RDF_COMMENTS` for the two that speak of the JSON).
An object is named by its `:name` within its device only, and a device by its `:id`: the answer says when a name the
query writes is shared by several of the objects it matches (`names`, `device_name`). simpleV2 names no inverse.
An update names every node: an object by its id, a part after its object (`node_prefix`, `node_naming`).
"""
from __future__ import annotations

from pathlib import Path

import rdflib
from rdflib import OWL, RDF, RDFS

from sut.KG_sparql_full import sparql

from . import rdf

SUBJECT_DIR = Path(__file__).resolve().parent
#: The query examples, in the SHACL form sparql-llm loads.
EXAMPLES_FILE = SUBJECT_DIR / "examples" / "network_examples.ttl"
#: The prefix of every example's IRI in `EXAMPLES_FILE`.
EXAMPLE_IRI = "urn:kg-sparql-simple:example:"
#: The update examples: KG_sparql_full's, in the simple ontology.
UPDATE_EXAMPLES_FILE = SUBJECT_DIR / "examples" / "network_update_examples.ttl"
#: The prefix of every update example's IRI in `UPDATE_EXAMPLES_FILE`.
UPDATE_IRI = "urn:kg-sparql-simple:update:"
#: A percent-encoded byte, which a prefixed name keeps as it is.
_PLX = r"%[0-9A-Fa-f]{2}"
#: The local names `sparql.compact` writes as `prefix:local`: a SPARQL prefixed name's local part (`PN_LOCAL`), in
#: ASCII, as `rdf.local` writes an id: `d:firewall:route:default:0.0.0.0%2F0`.
LOCAL_NAME = rf"(?:[A-Za-z0-9_:]|{_PLX})(?:(?:[A-Za-z0-9_.:-]|{_PLX})*(?:[A-Za-z0-9_:-]|{_PLX}))?"


#: The ontology's comments that speak of the JSON KG_simple_context hands its model (an object right after its
#: device, an interface named by its name), said of the RDF graph: a reference is the object's IRI.
RDF_COMMENTS = {
    "Device": ("A network device (switch, router, firewall, WAN edge) or a server providing a service (web, "
               "application, DNS). Its id is the device's name, the one the tools take, and its IRI d:<id>; every "
               "other object of the device names it as its :device. A user endpoint, whose configuration was not "
               "read, is a Device with :fact_kind \"inventory\" and its cabled interfaces only."),
    "Interface": ("The physical (L1), switching (L2) and IP (L3) sides of one interface name on one device; a "
                  "sub-interface, a VLAN interface or a port channel is an Interface of its own. Its id is "
                  "<device>:<name> and its IRI d:<device>:<name>, which every reference to it holds."),
}


def class_comments(ontology: Path = rdf.ONTOLOGY) -> dict[str, str]:
    """Each class of the simple ontology, by its local name, with its `rdfs:comment`, or its `RDF_COMMENTS`."""
    graph = rdflib.Graph().parse(ontology, format="turtle")
    comments = {str(cls)[len(rdf.SIMPLE_NS):]: " ".join(str(comment).split())
                for cls in graph.subjects(RDF.type, OWL.Class)
                if str(cls).startswith(rdf.SIMPLE_NS) and (comment := graph.value(cls, RDFS.comment)) is not None}
    return {**comments, **{name: text for name, text in RDF_COMMENTS.items() if name in comments}}


#: The simple ontology, the pipeline's graph rewritten in its objects: KG_sparql_simple's vocabulary.
SIMPLE = sparql.Vocabulary(
    namespace=rdf.SIMPLE_NS, ontology=rdf.ONTOLOGY, healthy=rdf.HEALTHY, examples_file=EXAMPLES_FILE,
    example_iri=EXAMPLE_IRI, every_class=(), class_comments=class_comments(),
    extra_prefixes={"d": rdf.DATA_NS, "nm": rdf.NM_NS}, local_name=LOCAL_NAME,
    names=(rdf.SIMPLE_NS + "name",), device_name=rdf.SIMPLE_NS + "id", update_examples_file=UPDATE_EXAMPLES_FILE,
    update_iri=UPDATE_IRI, node_prefix="d",
    node_naming="d:<device>:... for an object, <its object's IRI>:rule:<order> for a rule,")
#: The prefixes a query may use without declaring them.
PREFIXES = SIMPLE.prefixes
