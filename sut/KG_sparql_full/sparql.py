"""The graph's schema as sparql-llm reads it, the check of a query before it runs, and its results as the model reads them.

Schema. sparql-llm describes an endpoint by a VoID description: for each class, the predicates its instances carry
and the classes or datatypes of their objects. The subject writes that description itself (`void_turtle`), from two
sources: the `rdfs:domain` and `rdfs:range` of the pipeline's ontology (`ONTOLOGY`, baseV2 2.0.0, each `owl:unionOf`
unfolded and each class given its superclasses' predicates; its named inverses left out, the graph never storing
them), and what the graph of the healthy campus_small holds (`HEALTHY`).
The copied loaders read it to write one ShEx shape per class (`sparql_llm/loaders/sparql_void_shapes_loader.py`),
with the label and comment `labels_turtle` gives each class: the ontology has none.

Check. `check` is the syntactic verification of `verifications/syntaxical` (re-exported here): it declares the
prefixes a query uses and does not declare (`PREFIXES`), reads a named inverse the graph never stores as the relation
it is the inverse of walked backwards (`inverses`), refuses an update, a federated query (SERVICE) and a query
rdflib cannot parse, and runs sparql-llm's validation against the schema (`sparql_llm.validate_sparql`): a class the
graph does not have, a predicate a class does not carry; and it names a variable a SELECT projects and nothing binds.
Those are warnings: the query still runs, and the model reads them beside its results.

Results. `format_results` writes a SELECT's rows with every IRI of the graph's namespace as `:local`, at most
`MAX_ROWS` of them, cut to the characters the subject allows a tool result.

Vocabulary. What sets one graph's SPARQL apart is a `Vocabulary`: its namespace and prefixes, its ontology, its
healthy graph, its query examples and the comments of its classes. `FULL` is this subject's, the pipeline's ontology;
every function takes it by default, and the module's constants (`NS`, `PREFIXES`, `HEALTHY`...) are its values.
`sut/KG_sparql_simple` passes its own, the simple ontology, with its update examples and its nodes' prefix.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Iterable, Mapping

import rdflib
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, XSD

from .sparql_llm.utils import SchemaDict
from .verifications.syntaxical import check as _syntaxical
from .verifications.syntaxical import check_update as _updates
from .verifications.syntaxical.check import FORMS, UPDATE_KEYWORDS, Checked, is_update  # noqa: F401 - re-exported
from .verifications.syntaxical.check_update import CheckedUpdate, Terms  # noqa: F401 - re-exported

SUBJECT_DIR = Path(__file__).resolve().parent
#: The namespace of every class, predicate and node of the graph, the prefix `:` of the queries.
NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
#: The prefixes a query may use without declaring them: `check` declares those it uses.
PREFIXES = {"": NS, "rdf": str(RDF), "rdfs": str(RDFS), "owl": str(OWL), "xsd": str(XSD)}
#: The name sparql-llm's validation and documents give the one graph the subject queries.
ENDPOINT = "network-kg"
#: The ontology the graph is built in: baseV2 2.0.0 of NetworkManagementOntology
#: (`data/ontology/baseV2/ontologyMultiLayers.ttl`, commit d2fd0f5), copied. Same term namespace as base.
ONTOLOGY = SUBJECT_DIR / "ontology" / "ontologyMultiLayers.ttl"
#: The graph this subject's pipeline (`graph_management/generation`) builds from the healthy campus_small (the
#: healthy device reads of main08, qwen38-27b-think, in ibn-agentic-ai-eval's `reports/manual/post_repair_kg`, with
#: the lab's declared topology; `graph.build_snapshot`): what the schema adds to the ontology, and the graph the
#: examples are checked on (`tests/test_kg_sparql_full.py`).
HEALTHY = SUBJECT_DIR / "examples" / "campus_small_healthy"
#: The query examples, in the SHACL form sparql-llm loads (`sh:SPARQLExecutable`).
EXAMPLES_FILE = SUBJECT_DIR / "examples" / "network_examples.ttl"
#: The update examples, in the same form (`sh:SPARQLUpdateExecutable`, `sh:update`): what the model searches before
#: it changes the graph (`search_sparql_update_examples`).
UPDATE_EXAMPLES_FILE = SUBJECT_DIR / "examples" / "network_update_examples.ttl"
#: The most rows of a SELECT the model reads in one answer.
MAX_ROWS = 200

VOID = rdflib.Namespace("http://rdfs.org/ns/void#")
VOID_EXT = rdflib.Namespace("http://ldf.fi/void-ext#")
#: The predicates the pipeline gives a node: its label, and where it took the fact from. A class the healthy graph
#: has nodes of carries them only if one of its nodes does (`base_schema`): no ZonePairPolicy or MACTableEntry has
#: a label.
EVERY_CLASS = (str(RDFS.label), NS + "factKind")
#: A language-tagged string's datatype: the labels of graphs written before baseV2 ("firewall"@en).
LANG_STRING = str(RDF.langString)

#: What each class of the graph is, in a line: the comment of its ShEx shape, which the retrieval searches as one
#: document. The ontology gives its classes neither label nor comment.
CLASS_COMMENTS = {
    "Device": ("A device of the lab, its rdfs:label the device name the tools take: its OS, whether it forwards IP "
               "(ipForwarding), its processes, services, ARP and MAC tables, MLAG settings. A user endpoint only the "
               "inventory knows is a Device with factKind \"inventory\"."),
    "PhysicalChassis": "The hardware a device is hosted on (hostedOn), whose ports belong to it (belongsTo).",
    "NetworkOS": "The operating system a device runs, with its vendor and version.",
    "NetworkProcess": "A process a device runs, such as switching or traffic filtering.",
    "ForwardingL2": "Layer 2 forwarding (switching) run by a device.",
    "TrafficFiltering": "Traffic filtering (a firewall) run by a device.",
    "L1Interface": "A physical port of a device, its cable to another port (isWiredTo) and its admin status.",
    "L2Interface": ("A switching interface bound to a port: its mode (access or trunk), its access VLAN or the VLANs "
                    "its trunk allows, its admin status when its port does not carry it, MLAG id."),
    "L3Interface": ("A routed interface: its addresses with their prefix length (interfaceAddress), its subnets "
                    "(interfaceInSubnet), MTU, admin status when no lower layer of its name carries it, VLAN, VRF, "
                    "security zone."),
    "MACAddress": "A MAC address and the L2 interface it is attached to.",
    "Subnet": "An IP subnet, its prefix (subnetPrefix).",
    "VLANid": "A VLAN by its number, which access ports (accessVlan) and trunks (trunkAllowedVlan) name.",
    "Routing_Table": "A routing instance (VRF) of a device: its name, type (default, ip-vrf, mac-vrf), admin status.",
    "Route": ("A route of a routing table: target subnet, next hop address, exit interface, protocol, discard, "
              "preference; a connected route is read in the table (factKind \"observed\")."),
    "SecurityZone": "A firewall security zone on a device, with its default action and its interfaces.",
    "RulesetApplication": "Where a firewall ruleset is applied: a zone pair or a hook.",
    "ZonePairPolicy": "A firewall policy from one security zone to another, which uses a ruleset.",
    "HookPolicy": "A firewall ruleset applied at a hook (table, chain, order) instead of between zones.",
    "FirewallRuleset": "A named list of firewall rules with its default action.",
    "FirewallRule": "One rule of a ruleset: fw_order, action, flow, state, source and destination address, port.",
    "AddressObject": "A firewall address object: a prefix or the subnet it belongs to.",
    "AddressGroup": "A firewall address group.",
    "NetworkGroup": "A firewall network group, which denotes subnets.",
    "PortObject": "A firewall or NAT port specification.",
    "NATRule": "A NAT rule: type, rule set, protocol, addresses, ports, interfaces, zones and its NAT action.",
    "NATAction": "What a NAT rule does to the packets it matches.",
    "NetworkService": "A service a device runs, such as DHCP or DNS.",
    "DHCPService": "A DHCP server on a device, with its pools and the DNS service it hands out.",
    "DNSService": "A DNS service, the resolver a DHCP service hands out.",
    "DHCPPool": "A DHCP pool: its subnet, default gateway address, DNS server, domain name, lease and range.",
    "DHCPStaticMapping": "A DHCP reservation of an address for a MAC address in a pool.",
    "ObservedState": "What a device learned and reports, read at one instant: its ARP and MAC tables and entries.",
    "ARPTable": "The ARP table of a device, read at one instant (observedAt).",
    "ARPEntry": "An ARP entry: IP address, MAC address, interface and type.",
    "MACTable": "The MAC address table of a device, read at one instant (observedAt).",
    "MACTableEntry": "A MAC table entry: MAC address, L2 interface and VLAN.",
    "QoSRule": "A QoS (traffic control) rule: what it matches, its priority, rates and ceilings, where it is active.",
    "Discriminant": "What a QoS rule matches: source prefix, DSCP, application, filter preference.",
    "Priority": "The priority a QoS rule sets.",
    "QoSProtocol": "The protocol a QoS rule sets.",
    "TransmitRate": "A guaranteed transmit rate of a QoS class.",
    "ShapingRate": "A shaping rate or ceiling of a QoS class or interface.",
    "MLAGDomain": "An MLAG domain, which joins the two switches of a pair.",
    "MlagId": "An MLAG id, which joins the port channels of the two switches of an MLAG pair.",
}
#: The prefix of every example's IRI (`examples/network_examples.ttl`).
EXAMPLE_IRI = "urn:kg-sparql:example:"
#: The prefix of every update example's IRI (`examples/network_update_examples.ttl`).
UPDATE_IRI = "urn:kg-sparql:update:"
#: A local name `compact` writes as `prefix:local`; any other is written `<iri>`.
LOCAL_NAME = r"[A-Za-z_][\w.-]*"
#: The prefixes every vocabulary declares besides its own namespace, in the order `check` declares them.
STANDARD_PREFIXES = {"rdf": str(RDF), "rdfs": str(RDFS), "owl": str(OWL), "xsd": str(XSD)}


@dataclass(frozen=True, eq=False)
class Vocabulary:
    """One graph's terms, as its queries, its schema and its documents use them. Compared and hashed by identity,
    so that the schemas computed from it are cached once per vocabulary."""

    #: The namespace of every class and predicate, the prefix `:` of the queries.
    namespace: str
    #: The ontology the graph is written in: the schema's `rdfs:domain` and `rdfs:range`.
    ontology: Path
    #: A directory of Turtle: the graph of the healthy campus_small, what the schema adds to the ontology.
    healthy: Path
    #: The query examples, in the SHACL form sparql-llm loads.
    examples_file: Path
    #: The prefix of every example's IRI in `examples_file`.
    example_iri: str
    #: The predicates the graph's nodes carry whatever their class, claimed for a class the healthy graph has no
    #: node of; a class it has nodes of carries what they carry (`base_schema`).
    every_class: tuple[str, ...]
    #: What each class is, in a line, by its local name: the comment of its ShEx shape.
    class_comments: Mapping[str, str]
    #: Prefixes besides `:` and the standard ones, such as the namespace of the graph's nodes.
    extra_prefixes: Mapping[str, str] = field(default_factory=dict)
    #: The datatype of the graph's labels: tagged @en before baseV2, plain strings since.
    label_datatype: str = LANG_STRING
    #: Whether the ontology names inverses the graph never stores (`owl:inverseOf` on the inverse, baseV2): the
    #: schema then leaves them out, and a query using one as a step reads the relation it is the inverse of,
    #: backwards (`inverses`).
    named_inverses: bool = False
    #: The local names `compact` writes as `prefix:local`.
    local_name: str = LOCAL_NAME
    #: The predicates that name a node within its device only, such as an interface's name: a value one of them
    #: has on several nodes, written as a constant for a node the query does not select, is said in the answer
    #: (`verifications/content`).
    names: tuple[str, ...] = (str(RDFS.label),)
    #: The predicate a device's name is written with, by which that answer keeps one of those nodes.
    device_name: str = str(RDFS.label)
    #: The update examples, for a subject whose model changes the graph; None for one that only reads it, whose
    #: index then holds no update.
    update_examples_file: Path | None = None
    #: The prefix of every update example's IRI in `update_examples_file`.
    update_iri: str = UPDATE_IRI
    #: The prefix the graph's nodes are under: `:` as the ontology's terms, or one of `extra_prefixes`.
    node_prefix: str = ""
    #: The form of a node's name, which an update with a blank node is told.
    node_naming: str = ":<Class>_<device>_<name>"

    @property
    def device_class(self) -> str:
        """The class of the graph's devices, which a shared label's note ties each node to (`verifications/content`)."""
        return self.namespace + "Device"

    @property
    def prefixes(self) -> dict[str, str]:
        """The prefixes a query may use without declaring them: `check` declares those it uses."""
        return {"": self.namespace, **STANDARD_PREFIXES, **self.extra_prefixes}


#: The pipeline's ontology, KG_full_context's graph: this subject's vocabulary.
FULL = Vocabulary(namespace=NS, ontology=ONTOLOGY, healthy=HEALTHY, examples_file=EXAMPLES_FILE,
                  example_iri=EXAMPLE_IRI, every_class=EVERY_CLASS, class_comments=CLASS_COMMENTS,
                  label_datatype=str(XSD.string), named_inverses=True, update_examples_file=UPDATE_EXAMPLES_FILE)


def local_name(iri: str) -> str:
    return iri.rsplit("#", 1)[-1] if "#" in iri else iri


#: The words of a class's name where `humanized` cannot find them.
NAMED = {"VLANid": "VLAN id", "QoSRule": "QoS rule", "QoSProtocol": "QoS protocol", "MlagId": "MLAG id",
         "MLAGDomain": "MLAG domain"}


def humanized(name: str) -> str:
    """A class's local name in words, its label: `L1Interface` is `L1 interface`, `Routing_Table` `routing table`."""
    if name in NAMED:
        return NAMED[name]
    words = re.findall(r"[A-Z0-9]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z0-9]+", name.replace("_", " "))
    return " ".join(word if word.isupper() or any(c.isdigit() for c in word) else word.lower()
                    for word in words) or name


def read_turtle(directory: str | Path) -> rdflib.Graph:
    """Every `*.ttl` file of `directory` in one graph."""
    graph = rdflib.Graph()
    for path in sorted(Path(directory).glob("*.ttl")):
        graph.parse(path, format="turtle")
    return graph


def merge(*schemas: Mapping[str, Mapping[str, Iterable[str]]]) -> SchemaDict:
    """The union of several schemas, each class's predicates and each predicate's objects once, in first-seen order."""
    merged: SchemaDict = {}
    for schema in schemas:
        for cls, predicates in schema.items():
            into = merged.setdefault(cls, {})
            for predicate, objects in predicates.items():
                kept = into.setdefault(predicate, [])
                kept.extend(item for item in objects if item not in kept)
    return merged


def _members(graph: rdflib.Graph, node: Any) -> list[str]:
    """A class or datatype, or each class of an `owl:unionOf`."""
    if isinstance(node, rdflib.URIRef):
        return [str(node)]
    union = graph.value(node, OWL.unionOf)
    return [str(item) for item in Collection(graph, union) if isinstance(item, rdflib.URIRef)] if union else []


@cache
def inverses(vocabulary: Vocabulary = FULL) -> dict[str, str]:
    """The named inverses the graph never stores, each IRI with the IRI of the relation it is the inverse of, which
    the graph stores: what `check` reads backwards (`verifications.syntaxical.check.rewrite_inverses`). Those of a
    relation outside the vocabulary's namespace are left out (`:hasComponent`, gUFO's whole-to-part relation, which no
    node carries either way). None when the vocabulary names no inverse."""
    if not vocabulary.named_inverses:
        return {}
    graph = rdflib.Graph().parse(vocabulary.ontology, format="turtle")
    return {str(inverse): str(stored) for inverse, stored in graph.subject_objects(OWL.inverseOf)
            if str(inverse).startswith(vocabulary.namespace) and str(stored).startswith(vocabulary.namespace)}


@cache
def ontology_terms(vocabulary: Vocabulary = FULL) -> Terms:
    """The ontology's terms an update is checked against (`verifications.syntaxical.check_update`): its classes, the
    object and datatype properties of its namespace (an inverse of a relation outside it left out: no node carries
    it either way), the XML Schema range of each datatype property, and its named inverses (`inverses`)."""
    graph = rdflib.Graph().parse(vocabulary.ontology, format="turtle")
    namespace = vocabulary.namespace
    mapped = inverses(vocabulary)
    unmapped = {str(inverse) for inverse in graph.subjects(OWL.inverseOf, None)} - set(mapped)
    classes = {str(cls) for cls in graph.subjects(RDF.type, OWL.Class)
               if isinstance(cls, rdflib.URIRef) and str(cls).startswith(namespace)}
    properties = {str(prop) for kind in (OWL.ObjectProperty, OWL.DatatypeProperty)
                  for prop in graph.subjects(RDF.type, kind) if str(prop).startswith(namespace)} - unmapped
    ranges = {str(prop): str(datatype) for prop in graph.subjects(RDF.type, OWL.DatatypeProperty)
              for datatype in graph.objects(prop, RDFS.range)
              if isinstance(datatype, rdflib.URIRef) and str(datatype).startswith(str(XSD))}
    nodes = (vocabulary.node_prefix, vocabulary.prefixes[vocabulary.node_prefix]) if vocabulary.node_prefix else None
    return Terms(namespace, frozenset(classes), frozenset(properties), ranges, mapped, nodes, vocabulary.node_naming)


@cache
def ontology_schema(vocabulary: Vocabulary = FULL) -> SchemaDict:
    """Each class of the vocabulary's ontology with the predicates its `rdfs:domain` gives it, their `rdfs:range`,
    and its superclasses' predicates."""
    graph = rdflib.Graph().parse(vocabulary.ontology, format="turtle")
    classes = [str(cls) for cls in graph.subjects(RDF.type, OWL.Class)
               if isinstance(cls, rdflib.URIRef) and str(cls).startswith(vocabulary.namespace)]
    schema: SchemaDict = {cls: {} for cls in sorted(classes)}
    never_stored = set(graph.subjects(OWL.inverseOf, None)) if vocabulary.named_inverses else set()
    for kind in (OWL.ObjectProperty, OWL.DatatypeProperty):
        for prop in sorted(set(graph.subjects(RDF.type, kind)) - never_stored, key=str):
            ranges = [item for node in graph.objects(prop, RDFS.range) for item in _members(graph, node)]
            for node in graph.objects(prop, RDFS.domain):
                for cls in _members(graph, node):
                    kept = schema.setdefault(cls, {}).setdefault(str(prop), [])
                    kept.extend(item for item in ranges if item not in kept)
    # A class carries its superclasses' predicates (AddressGroup the prefix of an AddressObject).
    for cls in list(schema):
        for parent in graph.transitive_objects(rdflib.URIRef(cls), RDFS.subClassOf):
            if str(parent) != cls and str(parent) in schema:
                schema[cls] = merge({cls: schema[cls]}, {cls: schema[str(parent)]})[cls]
    return schema


def observed_schema(graph: rdflib.Graph) -> SchemaDict:
    """Each class of the graph's nodes with the predicates its nodes carry and the classes or datatypes of their
    objects (`xsd:string` for a plain literal, `rdf:langString` for a tagged one). The `owl:Ontology` header of
    each Turtle file is left out."""
    headers = set(graph.subjects(RDF.type, OWL.Ontology))
    types: dict[Any, list[str]] = {}
    for subject, cls in graph.subject_objects(RDF.type):
        if subject not in headers and cls != OWL.NamedIndividual and isinstance(cls, rdflib.URIRef):
            types.setdefault(subject, []).append(str(cls))
    schema: SchemaDict = {}
    for subject, classes in types.items():
        for predicate, obj in graph.predicate_objects(subject):
            if predicate == RDF.type:
                continue
            if isinstance(obj, rdflib.Literal):
                objects = [str(obj.datatype) if obj.datatype else LANG_STRING if obj.language else str(XSD.string)]
            else:
                objects = sorted(types.get(obj, []))
            for cls in classes:
                kept = schema.setdefault(cls, {}).setdefault(str(predicate), [])
                kept.extend(item for item in objects if item not in kept)
    return schema


def classes_with_nodes(graph: rdflib.Graph) -> set[str]:
    """The classes the graph has a node of."""
    return {str(cls) for cls in graph.objects(None, RDF.type) if isinstance(cls, rdflib.URIRef)}


@cache
def base_schema(vocabulary: Vocabulary = FULL) -> SchemaDict:
    """The ontology's schema and what the healthy graph holds: the schema the retrieval's class shapes are written
    from, and the one every query is checked against with what its own build adds (`schema_for_validation`).

    The vocabulary's `every_class` (a label, a factKind) is claimed for a class the healthy graph has no node of
    only: one it has nodes of carries what they carry. The pipeline gives no ZonePairPolicy and no MACTableEntry a
    label, and a query asking for theirs found nothing without a word (`?policy a :ZonePairPolicy ; rdfs:label ?name`
    in reports/manual/connectivity-remove_ip-m1-seed446564138, 2026-12-08: the model concluded the firewall had no
    policy between its zones). It is now warned that the class does not carry the predicate."""
    healthy = read_turtle(vocabulary.healthy)
    ontology = ontology_schema(vocabulary)
    seen = classes_with_nodes(healthy)
    unseen = {cls: {predicate: [vocabulary.label_datatype if predicate == str(RDFS.label) else str(XSD.string)]
                    for predicate in vocabulary.every_class}
              for cls in ontology if cls not in seen}
    return merge(ontology, observed_schema(healthy), unseen)


def schema_for_validation(graph: rdflib.Graph | None = None, vocabulary: Vocabulary = FULL) -> SchemaDict:
    """`base_schema`, with what `graph` (the Turtle of the episode's build) holds besides: a class or a predicate a
    lab has and campus_small has not (an MLAG pair, a VRF's type) is no warning."""
    base = base_schema(vocabulary)
    return merge(base, observed_schema(graph)) if graph is not None else base


def void_turtle(schema: SchemaDict, vocabulary: Vocabulary = FULL) -> str:
    """The schema as the VoID description sparql-llm reads (`sparql_llm.utils.GET_VOID_DESC`): a class partition per
    class, a property partition per predicate, and the classes (`void:classPartition`) or datatypes
    (`void-ext:datatypePartition`) of its objects."""
    graph = rdflib.Graph()
    graph.bind("void", VOID)
    graph.bind("void-ext", VOID_EXT)
    graph.bind("", rdflib.Namespace(vocabulary.namespace))
    graph.bind("xsd", XSD)
    dataset = rdflib.URIRef("urn:kg-sparql:void")
    graph.add((dataset, RDF.type, VOID.Dataset))
    for cls, predicates in sorted(schema.items()):
        partition = rdflib.BNode()
        graph.add((dataset, VOID.classPartition, partition))
        graph.add((partition, VOID["class"], rdflib.URIRef(cls)))
        for predicate, objects in sorted(predicates.items()):
            prop = rdflib.BNode()
            graph.add((partition, VOID.propertyPartition, prop))
            graph.add((prop, VOID.property, rdflib.URIRef(predicate)))
            for obj in objects:
                target = rdflib.BNode()
                if obj.startswith(str(XSD)) or obj == LANG_STRING:
                    graph.add((prop, VOID_EXT.datatypePartition, target))
                    graph.add((target, VOID_EXT.datatype, rdflib.URIRef(obj)))
                else:
                    graph.add((prop, VOID.classPartition, target))
                    graph.add((target, VOID["class"], rdflib.URIRef(obj)))
    return graph.serialize(format="turtle")


def labels_turtle(schema: SchemaDict, vocabulary: Vocabulary = FULL) -> str:
    """Each class of the schema as an `owl:Class` with a label (its name in words, then its local name) and a
    comment (the vocabulary's `class_comments`): what the copied shapes loader reads with `labels_file`."""
    graph = rdflib.Graph()
    graph.bind("", rdflib.Namespace(vocabulary.namespace))
    for cls in sorted(schema):
        if not cls.startswith(vocabulary.namespace):
            continue
        name = local_name(cls)
        node = rdflib.URIRef(cls)
        graph.add((node, RDF.type, OWL.Class))
        graph.add((node, RDFS.label, rdflib.Literal(f"{humanized(name)} (:{name})")))
        if name in vocabulary.class_comments:
            graph.add((node, RDFS.comment, rdflib.Literal(vocabulary.class_comments[name])))
    return graph.serialize(format="turtle")


def declare_prefixes(query: str, prefixes: Mapping[str, str] | None = None) -> str:
    """`verifications.syntaxical.declare_prefixes` with this subject's prefixes (`PREFIXES`) by default."""
    return _syntaxical.declare_prefixes(query, prefixes or PREFIXES)


def check(query: str, schema: SchemaDict, vocabulary: Vocabulary = FULL) -> Checked:
    """The syntactic verification (`verifications.syntaxical.check`) of a query against `schema`, with the
    vocabulary's prefixes, its named inverses and the graph's endpoint name: the query declared, parsed and
    validated, or refused (an update, a federated query, a query rdflib cannot parse)."""
    return _syntaxical.check(query, schema, vocabulary.prefixes, ENDPOINT, inverses(vocabulary))


def check_update(update: str, schema: SchemaDict, vocabulary: Vocabulary = FULL) -> CheckedUpdate:
    """The syntactic verification of an update (`verifications.syntaxical.check_update`) against `schema` and the
    vocabulary's ontology: the update declared, parsed, its named inverses written in the stored direction and its
    terms checked, or refused."""
    return _updates.check_update(update, schema, vocabulary.prefixes, ENDPOINT, ontology_terms(vocabulary))


def compact(iri: str, vocabulary: Vocabulary = FULL) -> str:
    """An IRI as `prefix:local` when a prefix of the vocabulary names its namespace and the local name is one the
    vocabulary writes so (`local_name`), `<iri>` otherwise."""
    for prefix, namespace in sorted(vocabulary.prefixes.items(), key=lambda item: -len(item[1])):
        if iri.startswith(namespace) and re.fullmatch(vocabulary.local_name, iri[len(namespace):] or "-"):
            return f"{prefix}:{iri[len(namespace):]}"
    return f"<{iri}>"


def term(binding: Mapping[str, Any] | None, vocabulary: Vocabulary = FULL) -> Any:
    """One value of a SPARQL JSON result row: an IRI compacted, a literal's value (a number as a number), a blank
    node `_:id`, None when the variable is unbound."""
    if not binding:
        return None
    kind, value = binding.get("type"), binding.get("value")
    if kind == "uri":
        return compact(str(value), vocabulary)
    if kind == "bnode":
        return f"_:{value}"
    datatype = binding.get("datatype", "")
    if datatype in (str(XSD.integer), str(XSD.int), str(XSD.long), str(XSD.short)):
        try:
            return int(value)
        except (TypeError, ValueError):
            return value
    if datatype in (str(XSD.decimal), str(XSD.double), str(XSD.float)):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if datatype == str(XSD.boolean):
        return str(value).lower() == "true"
    return value


@dataclass
class Results:
    """A query's answer as the model reads it, and what the record keeps of it."""
    text: str
    rows: int | None
    shown: int | None
    truncated: bool


def format_results(form: str | None, answer: Any, max_chars: int | None, max_rows: int = MAX_ROWS,
                   vocabulary: Vocabulary = FULL) -> Results:
    """A SELECT's JSON results as `{"columns", "rows", "row_count"}` with at most `max_rows` rows, fewer when they do
    not fit in `max_chars`; an ASK's boolean; a CONSTRUCT's or DESCRIBE's Turtle cut at a line within `max_chars`."""
    if form in ("CONSTRUCT", "DESCRIBE"):
        text = str(answer or "")
        triples = sum(1 for line in text.splitlines() if line.rstrip().endswith((".", ";", ",")))
        if max_chars and len(text) > max_chars:
            cut = text.rfind("\n", 0, max_chars - 80)
            text = text[: cut if cut > 0 else max_chars - 80] + "\n# [cut: the graph is longer than one answer holds]"
            return Results(text, triples, None, True)
        return Results(text, triples, None, False)
    if form == "ASK":
        return Results(json.dumps({"boolean": bool((answer or {}).get("boolean"))}), None, None, False)
    columns = list(((answer or {}).get("head") or {}).get("vars") or [])
    bindings = list(((answer or {}).get("results") or {}).get("bindings") or [])
    rows = [[term(row.get(column), vocabulary) for column in columns] for row in bindings]
    shown = min(len(rows), max_rows)

    def render(count: int) -> str:
        body: dict[str, Any] = {"columns": columns, "rows": rows[:count], "row_count": len(rows)}
        if count < len(rows):
            body["note"] = (f"{count} of {len(rows)} rows shown: narrow the query (FILTER, LIMIT and OFFSET, "
                            "fewer variables) to read the others")
        return json.dumps(body, ensure_ascii=False, separators=(",", ":"))

    text = render(shown)
    if max_chars and len(text) > max_chars:
        low, high = 0, shown
        while low < high:
            middle = (low + high + 1) // 2
            if len(render(middle)) <= max_chars:
                low = middle
            else:
                high = middle - 1
        shown, text = low, render(low)
    return Results(text, len(rows), shown, shown < len(rows))


def criterion_text(criterion: Any) -> str:
    """One public success criterion in words, a retrieval query: its type, then its fields."""
    if not isinstance(criterion, Mapping):
        return str(criterion)
    kind = str(criterion.get("type") or "criterion").replace("_", " ")
    details = ", ".join(f"{key.replace('_', ' ')} {value}" for key, value in criterion.items()
                        if key != "type" and isinstance(value, (str, int, float, bool)))
    return f"{kind}: {details}" if details else kind


def retrieval_queries(public_task: Mapping[str, Any]) -> list[str]:
    """What the retrieval before the first turn searches with, from the task as the model reads it: the intent
    (sparql-llm's question) and each success criterion (its steps). sparql-llm asks a model for the question and its
    steps; the subject takes them from the task, which costs no model call."""
    queries = [str(public_task.get("intent") or public_task.get("question") or "").strip()]
    criteria = public_task.get("success_criteria")
    if isinstance(criteria, Mapping):
        queries += [criterion_text(item) for item in criteria.get("all_of") or []]
    return list(dict.fromkeys(query for query in queries if query))
