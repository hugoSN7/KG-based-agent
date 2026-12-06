"""The lab's knowledge graph as JSON, built the way `kg_constraint_agentic_ai` builds it.

The evidence is the one `build_knowledge_graph` reads: one `get_running_config` in JSON
format for every node the graph describes (`collect.graphable_nodes`), filed as the
subject's own read. The pipeline is the same copy and the same stages up to the Turtle
(`parse`, `kg`), under the same staging lock as the graph subjects' builds. `populate` is
not run: this subject reads the Turtle itself and needs no GraphDB.

`graph_nodes` turns the Turtle into one JSON object per node: its `node_id`, its `type` (the
ontology's class, a list when it has several), its `label`, its `values` (literals) and its
`relations` (the node_id of each node it points at), each named by its local name. The header
each Turtle file carries (an `owl:Ontology` importing the schema) is no node and is left out.
The nodes come in the order the model reads them (`reading_order`).
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

import rdflib
from rdflib.namespace import OWL, RDF, RDFS

from sut.KG_full_context.graph_management.generation import build, collect

from sut.common.langchain.own_reads import read_on_own_behalf

#: The pipeline's stages this subject runs: up to the Turtle, no GraphDB.
GRAPH_STAGES = ("parse", "kg")


class _RecordedANI:
    """The ANI as `collect.collect_evidence` calls it: each call filed as the subject's own read,
    and every other attribute the ANI's own (its lab's nodes, kinds, containers and roles)."""

    def __init__(self, adapter: Any, source: str) -> None:
        self.adapter, self.source = adapter, source

    def dispatch(self, operation: str, arguments: dict[str, Any], *, task: Any = None) -> dict[str, Any]:
        # The priming before the read is traffic, not a read: filed under its own category.
        category = "priming" if operation == collect.PRIME_OPERATION else "read"
        return read_on_own_behalf(self.adapter, operation, arguments, self.source, category=category)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.adapter.ani, name)


def _local(term: Any) -> str:
    text = str(term)
    return text.rsplit("#", 1)[-1] if "#" in text else text


def graph_nodes(directory: Path) -> tuple[list[dict[str, Any]], int]:
    """Every node of the Turtle the `kg` stage wrote in `directory`, in reading order
    (`reading_order`: by node_id, each ruleset followed by its rules in fw_order), and how
    many triples they come from."""
    graph = rdflib.Graph()
    for path in sorted(Path(directory).glob("*.ttl")):
        graph.parse(path, format="turtle")
    return rdf_nodes(graph), len(graph)


def rdf_nodes(graph: rdflib.Graph) -> list[dict[str, Any]]:
    """Every node of an rdflib graph, as `graph_nodes` writes them, in reading order. The graph
    subjects that edited the Turtle in memory (kg_simple_constraint_v2, removed 2026-11-30) read it here."""
    nodes = []
    # Each Turtle file declares itself an owl:Ontology importing the schema: a file's header,
    # not a node of the network.
    headers = set(graph.subjects(RDF.type, OWL.Ontology))
    for subject in sorted({s for s in graph.subjects() if isinstance(s, rdflib.URIRef)} - headers, key=_local):
        node: dict[str, Any] = {"node_id": _local(subject)}
        types = sorted(_local(o) for o in graph.objects(subject, RDF.type) if o != OWL.NamedIndividual)
        if types:
            node["type"] = types[0] if len(types) == 1 else types
        label = graph.value(subject, RDFS.label)
        if label is not None:
            node["label"] = str(label)
        values: dict[str, list[str]] = {}
        relations: dict[str, list[str]] = {}
        for predicate, obj in sorted(graph.predicate_objects(subject), key=lambda po: (_local(po[0]), str(po[1]))):
            if predicate in (RDF.type, RDFS.label):
                continue
            target = values if isinstance(obj, rdflib.Literal) else relations
            target.setdefault(_local(predicate), []).append(str(obj) if isinstance(obj, rdflib.Literal) else _local(obj))
        if values:
            node["values"] = values
        if relations:
            node["relations"] = relations
        nodes.append(node)
    return reading_order(nodes)


def _rule_position(node: dict[str, Any]) -> tuple[int, float, str]:
    """A firewall rule's place in its ruleset: its fw_order as a number, the rules whose
    order is not a number after the others, by node_id."""
    try:
        return 0, float((node.get("values") or {}).get("fw_order", [""])[0]), node["node_id"]
    except (ValueError, IndexError):
        return 1, 0.0, node["node_id"]


def reading_order(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The nodes in the order the model reads them: by node_id, except that each firewall rule
    comes right after its ruleset, the rules of a ruleset in fw_order.

    A device's configuration lists a ruleset's rules under it, in the order it applies them.
    Sorted by node_id alone, every rule of the lab came before every ruleset (on campus_small,
    the rules at positions 48 to 85 and their rulesets from 86 on), and in the order of their
    names, which is fw_order only while the numbers have as many digits (`_100` before `_20`).
    In campaign-20261119T190941Z, KG_full_context missed a deny rule placed at fw_order 1 ahead
    of a ruleset's accept rules in both episodes that had one (TRUST-SITE, TRUST-UNTRUST), as in
    campaign-test-3's C4, where dumb_baseline, which reads the configuration text, found it
    (2026-11-19, Hugo). A rule whose ruleset is not in the graph, or that names more than one,
    keeps its place by node_id.
    """
    present = {node["node_id"] for node in nodes}
    rules_of: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        rulesets = (node.get("relations") or {}).get("ruleInRuleset") or []
        if "FirewallRule" in node_types(node) and len(rulesets) == 1 and rulesets[0] in present:
            rules_of[rulesets[0]].append(node)
    placed = {rule["node_id"] for rules in rules_of.values() for rule in rules}
    ordered: list[dict[str, Any]] = []
    for node in sorted(nodes, key=lambda item: item["node_id"]):
        if node["node_id"] in placed:
            continue
        ordered.append(node)
        ordered.extend(sorted(rules_of.get(node["node_id"], []), key=_rule_position))
    return ordered


#: Classes whose nodes several devices point at: kept where a device points at one, never walked
#: through, so one device's walk does not reach another's nodes. On campus_small's healthy graph
#: every other node is reached from exactly one device, and three from none (two subnets and an
#: address object nothing points at).
#:
#: An MLAG domain and its ids join the two switches of a pair, as a VLAN joins the switches it spans
#: (since 1.6.0, 2026-11-20, Hugo). Walked through, they led each switch's walk to the other's
#: port channels and the nodes under them: on a campus_large graph (reports/manual, 2026-11-19), 50
#: interface nodes of switch-aggregate-1 and switch-aggregate-2 (18 L1, 16 L2, 16 L3) were reached
#: from both, so they named no device, and each switch's nodes (`nodes_of`, which KG_subgraph_context
#: cuts by) held 25 of the other's.
SHARED_TYPES = frozenset({
    "Subnet", "L3Address", "MACAddress", "AddressObject", "AddressGroup", "NetworkGroup", "PortObject",
    "VLANid", "NetworkOS", "Discriminant", "Priority", "TransmitRate", "ShapingRate", "DNSService",
    "MLAGDomain", "MlagId",
})
#: Relations between two devices: a cable joins two devices' L1 interfaces.
CROSSING = frozenset({"isWiredTo"})


def node_types(node: dict[str, Any]) -> set[str]:
    kind = node.get("type")
    return set(kind) if isinstance(kind, list) else {kind} if kind else set()


class DeviceGraph:
    """The graph's nodes grouped by the device they describe.

    A device's nodes are reached from its PhysicalChassis and the VirtualMachine hosted on it
    through any relation, in either direction. A value devices share (`SHARED_TYPES`) is reached
    but not walked through, nor is a cable (`CROSSING`), nor another device's chassis or virtual
    machine.

    A node no device reaches is the device's when its name names that device alone (`adopted`),
    with what is reached from it: the ontology ties a ruleset to its firewall only through the
    zone pair or hook that applies it, so a detached one and its rules reached no device. In
    complete_simple_kg (2026-11-21) KG_simple_context read `ruleset:TRUST-SITE` with no device,
    and KG_subgraph_context left it out of the firewall's nodes. The rule kg_constraint's and
    kg_layer's device entry already follow (`device_entry._segments`): the name the build gave
    the node, segment by segment.
    """

    def __init__(self, nodes: list[dict[str, Any]]) -> None:
        self.nodes = nodes
        self.by_id = {node["node_id"]: node for node in nodes}
        #: The chassis and the virtual machine of each device, by the chassis's label.
        self.roots: dict[str, set[str]] = defaultdict(set)
        for node in nodes:
            if "PhysicalChassis" in node_types(node) and node.get("label"):
                self.roots[str(node["label"])].add(node["node_id"])
        chassis = {node_id: device for device, ids in self.roots.items() for node_id in ids}
        for node in nodes:
            if "VirtualMachine" in node_types(node):
                for host in (node.get("relations") or {}).get("hostedOn", []):
                    if host in chassis:
                        self.roots[chassis[host]].add(node["node_id"])
        self.every_root = set().union(*self.roots.values()) if self.roots else set()
        self.linked: dict[str, set[str]] = defaultdict(set)
        for node in nodes:
            for predicate, targets in (node.get("relations") or {}).items():
                if predicate in CROSSING:
                    continue
                for target in targets:
                    if target in self.by_id:
                        self.linked[node["node_id"]].add(target)
                        self.linked[target].add(node["node_id"])
        #: The nodes no device reaches, each under the one device its name names.
        self.adopted: dict[str, set[str]] = self._adopted()

    @property
    def devices(self) -> list[str]:
        return sorted(self.roots)

    def _adopted(self) -> dict[str, set[str]]:
        """Every node of no shared class that no walk from a device reaches, under the device whose
        name is one of its name's '_'-separated segments (`FWRuleset_firewall_TRUST-SITE` names
        firewall; exact segments, so `leaf1` is never found in `leaf10`), when only one is."""
        reached = set().union(*(self._walk(ids) for ids in self.roots.values())) if self.roots else set()
        adopted: dict[str, set[str]] = defaultdict(set)
        for node in self.nodes:
            node_id = node["node_id"]
            if node_id in reached or node_types(node) & SHARED_TYPES:
                continue
            segments = set(str(node_id).split("_"))
            named = [device for device in self.roots if device in segments]
            if len(named) == 1:
                adopted[named[0]].add(node_id)
        return adopted

    def nodes_of(self, device: str) -> set[str]:
        """Every node of this device, and the shared values it points at."""
        return self._walk(self.roots.get(device, set()) | self.adopted.get(device, set()))

    def _walk(self, own: set[str]) -> set[str]:
        """The nodes reached from `own`, not through a shared value, a cable or another device's
        chassis or virtual machine."""
        seen, queue = set(own), deque(own)
        while queue:
            node_id = queue.popleft()
            if node_id not in own and node_types(self.by_id[node_id]) & SHARED_TYPES:
                continue
            for other in self.linked[node_id]:
                if other not in seen and not (other in self.every_root and other not in own):
                    seen.add(other)
                    queue.append(other)
        return seen

    def owners(self) -> dict[str, str]:
        """The device each node belongs to, by node_id: a node of no shared class (a value such
        as an address, a subnet or a VLAN id has none), reached from one device alone."""
        reached: dict[str, list[str]] = defaultdict(list)
        for device in self.devices:
            for node_id in self.nodes_of(device):
                if not node_types(self.by_id[node_id]) & SHARED_TYPES:
                    reached[node_id].append(device)
        return {node_id: devices[0] for node_id, devices in reached.items() if len(devices) == 1}


def presented(nodes: list[dict[str, Any]], owners: dict[str, str]) -> list[dict[str, Any]]:
    """The nodes as the model reads them: `id` where the graph says node_id, and `device`, the
    name of the device a node belongs to, which is the name the tools take.

    In three episodes of 2026-11-17 (reports/manual seed822799516, seed113755981, seed897331404)
    gpt-4o-mini put a node_id in a tool's `node` argument (`OS_VyOS_firewall`,
    `L3_firewall_eth2_140`, `L3_firewall_eth2`), which the ANI refuses as an unknown lab node.
    """
    shown = []
    for node in nodes:
        item: dict[str, Any] = {"id": node["node_id"]}
        if node["node_id"] in owners:
            item["device"] = owners[node["node_id"]]
        item.update({key: node[key] for key in ("type", "label", "values", "relations") if key in node})
        shown.append(item)
    return shown


def cable_count(nodes: list[dict[str, Any]]) -> int:
    """How many cables the graph holds: pairs of L1 interfaces joined by `isWiredTo`, either way.

    Recorded with each build: a cable to a Linux node comes from its neighbour's ARP or MAC
    entry, which ages out after a minute without traffic on a busy host, so a graph rebuilt
    later in the episode can hold fewer than the one the judge's priming made complete."""
    return len({frozenset((node["node_id"], target)) for node in nodes
                for target in (node.get("relations") or {}).get("isWiredTo", []) if target != node["node_id"]})


def nodes_outside_graph(ani: Any) -> list[str]:
    """The lab's nodes the graph does not describe, sorted: every node the ANI knows (those
    `get_topology` lists, the names a subject with a topology tool reads) that
    `collect.graphable_nodes` leaves out -- the user endpoints. Empty when the ANI names no node."""
    nodes = getattr(getattr(getattr(ani, "env", None), "config", None), "nodes", None)
    if not nodes:
        return []
    graphable = set(collect.graphable_nodes(ani))
    return sorted(str(name) for name in nodes if name not in graphable)


def build_graph(adapter: Any, destination: Path, source: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    """Prime the learned tables, read every graphable node through the ANI, build its Turtle
    into `destination` and return the graph's nodes, or None, with what happened. A build that
    left no node is a failure: the model of this subject has nothing else to read.

    The priming is the graph subjects' (`collect.prime_learned_tables`, since 1.5.0): every
    build, the first included, reads the tables as the judge leaves them before the subject.
    Both calls are filed as the subject's own, under `source`."""
    started = time.monotonic()
    destination = Path(destination).resolve()
    recorded = _RecordedANI(adapter, source)
    priming = collect.prime_learned_tables(recorded)
    expected = collect.graphable_nodes(adapter.ani)
    evidence, failures = collect.collect_evidence(recorded, expected)
    report: dict[str, Any] = {"priming": priming, "nodes_expected": expected,
                              "nodes_collected": sorted(evidence), "directory": str(destination)}
    if not expected or failures or sorted(evidence) != sorted(expected):
        reason = failures[0].get("error") if failures else "no node the pipeline can parse answered"
        return None, {**report, "ok": False, "error": f"the device collection failed: {reason}",
                      "seconds": round(time.monotonic() - started, 3)}
    try:
        with build.staging_lock():
            written = build.write_evidence(evidence)
            build.snapshot_evidence(destination, written)
            stages = build.run_pipeline(destination, stages_to_run=GRAPH_STAGES)
        nodes, triples = graph_nodes(destination)
    except Exception as exc:  # noqa: BLE001 - the episode goes on, and the message says why
        return None, {**report, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:400],
                      "seconds": round(time.monotonic() - started, 3)}
    if not nodes:
        return None, {**report, "ok": False, "stages_seconds": stages, "triples": triples,
                      "error": f"the pipeline wrote no Turtle node in {destination}",
                      "seconds": round(time.monotonic() - started, 3)}
    return nodes, {**report, "ok": True, "graph_nodes": len(nodes), "triples": triples, "cables": cable_count(nodes),
                   "stages_seconds": stages, "seconds": round(time.monotonic() - started, 3)}
