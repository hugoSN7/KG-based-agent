"""The objects of the simple ontology (`simple.simplify`) as RDF: the graph KG_sparql_simple loads.

Copied from NetworkManagementOntology, `src/simple_json_to_ttl.py` (commit 7269ea1), which writes the JSON graph
KG_simple_context hands its model as RDF in the simple ontology. The rewriting is driven by the ontology (simpleV2,
`ontology/ontologySimple.ttl`), not by a key table of its own:

- an object becomes a node typed with its class, at an IRI made from its id (`iri`), with its id as `:id`;
- a key whose property is a datatype property is written as literals, one triple per item of a list: an int as
  xsd:integer, a bool as xsd:boolean, a string as is, unless the property's range is xsd:dateTime (the times the ARP
  and MAC tables were read, `:arp_observed_at`, `:mac_observed_at`), where it is typed so;
- a key whose property is an object property whose range is an object class is a reference, written by name in the
  JSON and resolved here as the prompt names things: an interface by its name on the same device, as
  `<device>:<name>` from another; a zone, a pool by their name on the same device; a device by its id;
- a key whose property is an object property whose range is a class with no id holds parts written in place (the
  parthood keys, such as `:rules` and `:vrfs`, and `:applied`): each becomes a node typed with the range class, at an
  IRI made from its object's id (`part_id`), its own keys converted the same way.

Three keys are spelled otherwise in the ontology, as one JSON key would carry two things there: `type` inside a VRF
and an ARP entry (`:vrf_type`, `:arp_type`), and `admin_status` / `mtu` written per layer (`:admin_status_L1`,
`:mtu_L3`). What the ontology does not declare is kept, in the base namespace (`nm:`): an object of a type it does
not know is typed with the graph's name for it (`nm:NetworkGroup`), a key it does not know is written under the
graph's name for it (`nm:addr_prefix`). A reference that names no object is written all the same, to the IRI it
would have.

Changed from the original:
- the namespaces are written here instead of read from its `variants` module, and the ontology is simpleV2's, copied
  in `ontology/`;
- a part has an IRI of its own, `<its object's id>:<what it is>:<what tells it from its siblings>`
  (`d:firewall:ruleset:TRUST-DMZ:rule:10`, `d:firewall:vrf:default`), where the original writes a blank node: an
  update must name the part it changes, deletes or creates, and an answer the update that undoes it (2026-12-11,
  since the model changes this graph). It still has no `:id`, which is what makes an object;
- an id keeps in its IRI only what a SPARQL prefixed name keeps as is (ASCII letters and digits, `_`, `-`, `.`,
  `:`), everything else percent-encoded (`iri`), so that every object is written `d:<local>` in a query and in its
  results: `d:firewall:eth1`, `d:firewall:route:default:0.0.0.0%2F0`;
- no command line of its own: `python -m sut.KG_sparql_simple.rdf` writes the healthy campus_small (`HEALTHY`).
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Iterable, Iterator

from rdflib import OWL, RDF, RDFS, XSD, BNode, Graph, Literal, Namespace, URIRef

from sut.KG_full_context import graph as _graph
from sut.KG_sparql_full import sparql as _full

from . import simple

SUBJECT_DIR = Path(__file__).resolve().parent
#: The simple ontology (simpleV2, NetworkManagementOntology `data/ontology/simpleV2/ontologySimple.ttl`): its
#: classes and keys.
ONTOLOGY = SUBJECT_DIR / "ontology" / "ontologySimple.ttl"
#: The namespace of the simple ontology's terms, the prefix `:` of the queries.
SIMPLE_NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-simple#"
#: The base ontology's (the pipeline's), where a type or a key the simple ontology does not declare is written.
NM_NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
#: Where the objects of a graph are, the prefix `d:` of the queries: an id is unique within a graph.
DATA_NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-simple-data#"
SIMPLE = Namespace(SIMPLE_NS)
NM = Namespace(NM_NS)
DATA = Namespace(DATA_NS)

#: The healthy campus_small in the simple ontology: what the schema adds to the ontology, what the query examples
#: are checked on. Written by `write_healthy` from `PIPELINE_HEALTHY`.
HEALTHY = SUBJECT_DIR / "examples" / "campus_small_healthy"
HEALTHY_FILE = "graph_simple.ttl"
#: What `HEALTHY` is written from: the graph KG_sparql_full's pipeline built from the healthy campus_small, in its
#: ontology (baseV2), which `simple.simplify` rewrites.
PIPELINE_HEALTHY = _full.HEALTHY
#: The folder, beside the pipeline's Turtle, of each build's Turtle in the simple ontology (`HEALTHY_FILE`).
BUILT_FOLDER = "simple"

#: The JSON key -> the ontology's property, for the keys spelled otherwise (see above).
RENAMED = {
    SIMPLE.VRF: {"type": "vrf_type"},
    SIMPLE.ARPEntry: {"type": "arp_type"},
}
PER_LAYER = {"admin_status", "mtu"}
#: What an id keeps as is in its IRI: what a SPARQL prefixed name's local part keeps unescaped.
KEPT = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-.:")


#: What tells a part from its siblings, by its class: the word its IRI says it by (None for the one part of its kind
#: an object has), and the keys whose values follow it. The order of a rule and the zones of an application are the
#: base graph's own ids (`:FirewallRule_firewall_TRUST-DMZ_10`, `:ZonePairPolicy_firewall_TRUST_DMZ`).
PART_NAMES: dict[str, tuple[str, tuple[tuple[str, ...], ...]]] = {
    "Rule": ("rule", (("order",), ("label",))),
    "Application": ("applied", (("from_zone", "to_zone"), ("hook",), ("policy",))),
    "StaticMapping": ("mapping", (("name",), ("ip",))),
    "VRF": ("vrf", (("vrf",),)),
    "Service": ("service", (("service",),)),
    "ARPEntry": ("arp", (("interface", "ip"), ("ip",), ("mac",))),
    "MACEntry": ("mac", (("interface", "vlan", "mac"), ("interface", "mac"), ("mac",))),
    "Match": ("match", (("name",),)),
    "OS": ("os", ()),
    "MLAG": ("mlag", ()),
}


def part_id(owner: Any, cls: str, record: Any) -> str:
    """What names a part of `owner` (its object's id): the first keys of `PART_NAMES` it has all of."""
    word, choices = PART_NAMES.get(cls, (cls.lower(), (("name",),)))
    if not isinstance(record, dict):
        return f"{owner}:{word}:{record}"
    for keys in choices:
        if all(key in record for key in keys):
            return ":".join([str(owner), word, *(str(record[key]) for key in keys)])
    return f"{owner}:{word}"


def _encoded(char: str) -> str:
    return "".join(f"%{byte:02X}" for byte in char.encode("utf-8"))


def local(object_id: Any) -> str:
    """An id as the local part of its IRI: what `KEPT` has not percent-encoded, and a first `-` or `.` and a last
    `.` too, which a prefixed name cannot start or end with."""
    text = "".join(char if char in KEPT else _encoded(char) for char in str(object_id))
    if text[:1] in ("-", "."):
        text = _encoded(text[0]) + text[1:]
    if text.endswith("."):
        text = text[:-1] + _encoded(".")
    return text


def iri(object_id: Any) -> URIRef:
    return DATA[local(object_id)]


class TBox:
    """What the converter reads off the simple ontology."""

    def __init__(self, path: str | Path = ONTOLOGY) -> None:
        g = Graph()
        g.parse(path, format="turtle")
        self.g = g
        self.classes = {c for c in g.subjects(RDF.type, OWL.Class) if str(c).startswith(SIMPLE_NS)}
        # The objects are the classes keyed on :id; the others are parts written in place.
        self.objects = {c for c in self.classes
                        if any(SIMPLE.id in g.items(k) for k in g.objects(c, OWL.hasKey))}
        self.datatype = {p for p in g.subjects(RDF.type, OWL.DatatypeProperty) if str(p).startswith(SIMPLE_NS)}
        self.object = {p for p in g.subjects(RDF.type, OWL.ObjectProperty) if str(p).startswith(SIMPLE_NS)}
        # class -> the properties its domain declares
        self.keys: dict[Any, set[Any]] = {c: set() for c in self.classes}
        for prop in self.datatype | self.object:
            for cls in self._resolve(g.value(prop, RDFS.domain)):
                self.keys.setdefault(cls, set()).add(prop)
        # The keys holding records written in place: an object property whose range is a class with no id -- the
        # parthood keys (:rules, :vrfs, ...) and :applied.
        self.records = {p for p in self.object if self.range_of(p) and not self.range_of(p) & self.objects}

    def _resolve(self, node: Any) -> list[Any]:
        if node is None:
            return []
        union = self.g.value(node, OWL.unionOf)
        return list(self.g.items(union)) if union is not None else [node]

    def range_of(self, prop: Any) -> set[Any]:
        return set(self._resolve(self.g.value(prop, RDFS.range)))


class Converter:
    def __init__(self, objects: list[dict[str, Any]], tbox: TBox) -> None:
        self.objects = objects
        self.t = tbox
        self.g = Graph()
        self.g.bind("", SIMPLE)
        self.g.bind("nm", NM)
        self.g.bind("d", DATA)
        self.ids = {str(o.get("id")) for o in objects}
        self.devices = {str(o["id"]) for o in objects if o.get("type") == "Device"}
        #: The IRI each object and each part is written at, by the identity of its dict.
        self.written_at: dict[int, URIRef] = {}
        self.parts: set[URIRef] = set()
        # (type, device, name) -> ids: a zone or a pool is named by its name, and its id may carry a ' #2' suffix
        # when two share one.
        self.by_name: dict[tuple[Any, Any, str], list[str]] = {}
        for o in objects:
            if "name" in o and isinstance(o.get("type"), str):
                self.by_name.setdefault((o.get("type"), o.get("device"), str(o["name"])), []).append(str(o["id"]))

    # --- references ---------------------------------------------------------------

    def interface(self, name: Any, device: Any) -> URIRef:
        name = str(name)
        local_id = f"{device}:{name}" if device else name
        if local_id in self.ids:  # by its name on the same device
            return iri(local_id)
        if name in self.ids:  # as <device>:<name> from another device
            return iri(name)
        # Naming nothing: written where it would be.
        prefix = name.split(":", 1)[0]
        return iri(name if ":" in name and prefix in self.devices else local_id)

    def named(self, kind: str, name: Any, device: Any, infix: str) -> URIRef:
        if str(name) in self.ids:  # by its id, where its name is shared
            return iri(name)
        found = self.by_name.get((kind, device, str(name)))
        if found:
            return iri(found[0])
        return iri(f"{device}:{infix}:{name}" if device else f"{infix}:{name}")

    def reference(self, prop: Any, value: Any, device: Any) -> URIRef:
        targets = self.t.range_of(prop)
        if targets == {SIMPLE.Device}:
            return iri(value)
        if targets == {SIMPLE.Zone}:
            return self.named("Zone", value, device, "zone")
        if targets == {SIMPLE.DHCPPool}:
            return self.named("DHCPPool", value, device, "dhcp")
        if SIMPLE.Device in targets and str(value) in self.devices:
            return iri(value)  # a hook at the device itself
        return self.interface(value, device)

    # --- values -------------------------------------------------------------------

    @staticmethod
    def literal(value: Any) -> Literal:
        if isinstance(value, bool):
            return Literal(value, datatype=XSD.boolean)
        if isinstance(value, int):
            return Literal(value, datatype=XSD.integer)
        if isinstance(value, float):
            return Literal(value, datatype=XSD.decimal)
        return Literal(str(value))

    @staticmethod
    def items(value: Any) -> Iterator[Any]:
        if isinstance(value, list):
            for item in value:
                yield from Converter.items(item)
        else:
            yield value

    def fallback(self, node: Any, key: str, value: Any) -> None:
        """A key the ontology does not declare, under the graph's own name for it."""
        for item in self.items(value):
            if isinstance(item, dict):
                part = BNode()
                self.g.add((node, NM[key], part))
                for k, v in item.items():
                    self.fallback(part, k, v)
            else:
                self.g.add((node, NM[key], self.literal(item)))

    def part(self, owner: Any, cls: Any, record: Any) -> URIRef:
        """The IRI of a part of the object of id `owner`, ` #2` after a second one of the same name."""
        wanted = part_id(owner, str(cls)[len(SIMPLE_NS):], record)
        node, number = iri(wanted), 2
        while node in self.parts or wanted in self.ids:
            wanted = f"{wanted.removesuffix(f' #{number - 1}')} #{number}"
            node, number = iri(wanted), number + 1
        self.parts.add(node)
        self.written_at[id(record)] = node
        return node

    def keys(self, node: Any, cls: Any, record: dict[str, Any], device: Any, owner: Any,
             skip: Iterable[str] = ()) -> None:
        known = self.t.keys.get(cls, set())
        renamed = RENAMED.get(cls, {})
        for key, value in record.items():
            if key in skip:
                continue
            prop = SIMPLE[renamed.get(key, key)]
            if prop not in known:
                self.fallback(node, key, value)
            elif key in PER_LAYER and isinstance(value, dict):
                for layer, per_layer in value.items():
                    layered = SIMPLE[f"{key}_{layer}"]
                    if layered in known:
                        for item in self.items(per_layer):
                            self.g.add((node, layered, self.literal(item)))
                    else:
                        self.fallback(node, f"{key}_{layer}", per_layer)
            elif prop in self.t.records:
                part_cls = next(iter(self.t.range_of(prop)))
                for item in self.items(value):
                    part = self.part(owner, part_cls, item)
                    self.g.add((node, prop, part))
                    self.g.add((part, RDF.type, part_cls))
                    if isinstance(item, dict):
                        self.keys(part, part_cls, item, device, owner)
                    else:
                        self.g.add((part, SIMPLE.name, self.literal(item)))
            elif prop in self.t.object:
                for item in self.items(value):
                    self.g.add((node, prop, self.reference(prop, item, device)))
            else:
                typed = XSD.dateTime in self.t.range_of(prop)
                for item in self.items(value):
                    self.g.add((node, prop, Literal(str(item), datatype=XSD.dateTime) if typed
                                else self.literal(item)))

    # --- objects ------------------------------------------------------------------

    def convert(self) -> Graph:
        for obj in self.objects:
            node = self.written_at[id(obj)] = iri(obj["id"])
            kinds = obj.get("type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            simple_kinds = [SIMPLE[k] for k in kinds if SIMPLE[str(k)] in self.t.objects]
            for kind in kinds:
                self.g.add((node, RDF.type, SIMPLE[kind] if SIMPLE[str(kind)] in self.t.objects else NM[str(kind)]))
            self.g.add((node, SIMPLE.id, Literal(str(obj["id"]))))
            device = str(obj["id"]) if "Device" in kinds else obj.get("device")
            if simple_kinds:
                self.keys(node, simple_kinds[0], obj, device, obj["id"], skip=("id", "type"))
            else:
                # An object of the graph's own type: the prompt's fallback. `device` and `name` are the rewriting's
                # own keys, the others the graph's.
                for key, value in obj.items():
                    if key in ("id", "type"):
                        continue
                    if key == "device":
                        self.g.add((node, SIMPLE.device, iri(value)))
                    elif key == "name":
                        self.g.add((node, SIMPLE.name, self.literal(value)))
                    else:
                        self.fallback(node, key, value)
        return self.g


_TBOX: TBox | None = None


def tbox() -> TBox:
    """The simple ontology, read once."""
    global _TBOX
    if _TBOX is None:
        _TBOX = TBox(ONTOLOGY)
    return _TBOX


def to_graph(objects: list[dict[str, Any]]) -> Graph:
    """The objects of the simple ontology (`simple.Simplified.objects`) as RDF."""
    return Converter(list(objects), tbox()).convert()


def simple_graph(nodes: list[dict[str, Any]]) -> tuple[simple.Simplified, Graph]:
    """The pipeline's nodes (`graph.graph_nodes`) in the simple ontology: the objects, and their RDF."""
    rewritten = simple.simplify(nodes)
    return rewritten, to_graph(rewritten.objects)


def named_graph(nodes: list[dict[str, Any]]) -> tuple[simple._Rewriter, Graph, dict[URIRef, list[str]]]:
    """`simple_graph` with what was written from what: the rewriter, the RDF, and the node_ids of the pipeline each
    object and part of it is written from (the three layers of an Interface, the chassis of a Device)."""
    rewritten, rewriter = simple.rewrite(nodes)
    converter = Converter(list(rewritten.objects), tbox())
    graph = converter.convert()
    sources: dict[URIRef, list[str]] = {}
    for node_id, record in rewriter.written:
        node = converter.written_at.get(id(record))
        if node is not None and node_id not in sources.setdefault(node, []):
            sources[node].append(node_id)
    return rewriter, graph, sources


def write(graph: Graph, directory: str | Path, name: str = HEALTHY_FILE) -> Path:
    """`graph` as the only Turtle file of `directory`, which a load reads whole."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for stale in directory.glob("*.ttl"):
        stale.unlink()
    path = directory / name
    path.write_text(graph.serialize(format="turtle"), encoding="utf-8")
    return path


def healthy_graph(source: str | Path | None = None) -> Graph:
    """The healthy campus_small in the simple ontology, written from KG_sparql_full's pipeline's Turtle
    (`PIPELINE_HEALTHY`, baseV2)."""
    nodes, _triples = _graph.graph_nodes(Path(source or PIPELINE_HEALTHY))
    return simple_graph(nodes)[1]


def write_healthy(destination: str | Path = HEALTHY) -> Path:
    return write(healthy_graph(), destination)


if __name__ == "__main__":
    written = write_healthy()
    print(f"[+] {written}")
    sys.exit(0)
