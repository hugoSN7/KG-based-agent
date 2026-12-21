"""KG_sparql_simple: KG_sparql_full with the graph written in the simple ontology (simpleV2).

The graph is built as KG_sparql_full builds it (its own pipeline, in baseV2: the evidence KG_full_context reads, and
the lab's declared topology for the cables and the user endpoints), before the first turn and again after each
application of the graph to the network. Each build is then rewritten in the simple ontology's objects
(`simple.simplify`, KG_simple_context's rewriting moved to baseV2: 109 objects of 8 types instead of 363 nodes of 38
classes on campus_small) and written in RDF in simpleV2 (`rdf.to_graph`, ontology/ontologySimple.ttl), and that graph, not the
pipeline's, is loaded into GraphDB: the model reads and changes it with SPARQL, in the terms of the prompt's
`# Ontology` section, and repairs the network by applying it (3.0.0), again when the validation after an application
shows the fault is still there (4.0.0).

Everything else is KG_sparql_full's (`KGSparqlFullAgent`), so a defect fixed there is fixed here: the tools, the
retrieval before the first turn, the check of each query against the graph's schema, the working copy of the graph and
its applications, the record. What differs is:

- the vocabulary (`vocabulary.SIMPLE`: the prefixes `:`, `d:` and `nm:`, the schema, the query and update examples, the
  class comments), the GraphDB repository and the index, the words of the graph's message and of the descriptions;
- the checks of a write: the simple ontology's rules (`graph_management/write_policy`) and simpleV2's shapes
  (`verifications/structural`);
- the application: the compiler of the network reads baseV2, so what the model changed is written for it when the graph
  is applied (`graph_management/translate`), and its answers are said in the simple ontology's terms
  (`graph_management/wording`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import rdflib
from langchain.agents import create_agent
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments
from sut.KG_sparql_full import agent as _full
from sut.KG_sparql_full import index as _index
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import apply_graph as _apply
from sut.KG_sparql_full.graph_management import working_graph as _working

from . import rdf, simple
from .graph_management import translate as _translate
from .graph_management import write_policy as _policy
from .graph_management.wording import Wording
from .graphdb import DEFAULT_REPOSITORY, GraphDB
from .verifications.structural import shacl as _shacl
from .vocabulary import SIMPLE

KGSparqlFullAgent = _full.KGSparqlFullAgent
KGSparqlFullANIAdapter = _full.KGSparqlFullANIAdapter
KGSparqlFullConfig = _full.KGSparqlFullConfig
BUILT_BEFORE_FIRST_TURN = _full.BUILT_BEFORE_FIRST_TURN
SparqlGraphMessages = _full.SparqlGraphMessages
TOOLS = _full.GRAPH_TOOLS
RETRIEVED_ID = _full.RETRIEVED_ID
RETRIEVED_CLASSES = _full.RETRIEVED_CLASSES
GUIDELINES = _full.GUIDELINES

#: Where the retrieval's index of the simple ontology is kept. The embedding model is KG_sparql_full's, and so is
#: its download (`index.FASTEMBED_CACHE`).
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"
#: The folder of an edit's directory where the graph is written as the compiler reads it, when it is applied.
COMPILED_FOLDER = "compiled"


def graph_header(built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The first line of the message about the graph, saying when it was `built`."""
    return (f"The knowledge graph of the lab, {built} from the configuration and state of its devices read through "
            "the ANI, is loaded in a SPARQL store: read it with execute_sparql_query. It is written in the ontology "
            "of the # Ontology section, one object per Device, Interface, Zone, Ruleset, Route, NATRule, DHCPPool and "
            f"QoSRule: its types and keys in the namespace of the prefix `:` <{rdf.SIMPLE_NS}>, its objects in the "
            f"namespace of the prefix `d:` <{rdf.DATA_NS}>.")


GRAPH_HEADER = graph_header()

#: Said before the device names: the names the tools take, which are the ids of the Devices.
DEVICES_LEAD = ("Devices whose configuration the graph holds, by the name the tools take (the :id of each :Device, "
                "and the :device of each of its objects; an Interface's id, device:interface, is not a device name): ")
#: Said before the lab's nodes whose configuration was not read: the user endpoints, which the graph holds as
#: inventory devices (`simple.devices`).
OUTSIDE_LEAD = ("Nodes of the lab whose configuration the graph does not hold (user endpoints), by the name the tools "
                "take: the graph has each from the lab's declared topology only, as a :Device with :fact_kind "
                "\"inventory\" and its cabled interfaces, and shows its addresses only as entries in the ARP and MAC "
                "tables of the devices that learnt them. Each with the ports it shares a segment with, as the declared "
                "topology gives them (the lab as designed, not its state):")

#: How a node is named where v2 says "as get_topology_simple lists it".
NODE = "One node name: the :id of a :Device of the graph, which every object of that device names as its :device."
#: How a ping's source is named, where v2 says "the node".
SOURCE = ("icmp: the node the pings are sent from, by its name: the :id of a :Device of the graph, or as the public "
          "validation names the ends of its pings. An Interface's id (device:interface) is not a node name.")


class UpdateObjectArguments(V2UpdateObjectArguments):
    node: str = Field(min_length=1, description=NODE)


class ValidationCheck(V2ValidationCheck):
    source: str | None = Field(default=None, description=SOURCE)


class ExecuteValidationArguments(V2ExecuteValidationArguments):
    checks: list[ValidationCheck] = Field(
        min_length=1, description=V2ExecuteValidationArguments.model_fields["checks"].description)


DESCRIPTIONS = {
    **_full.GRAPH_DESCRIPTIONS,
    "search_sparql_classes": (
        "Search the types of the graph and their schema (the keys their objects or parts carry, and the types of "
        "their values). Returns the relevant schemas in ShEx format."),
    "execute_sparql_query": (
        "Execute a SPARQL query on the lab's knowledge graph. The query is checked first: undeclared prefixes of "
        "the graph (:, d, nm, rdf, rdfs, owl, xsd) are declared, a name of one of them written after `:` "
        "(`:rdfs:label`) is read with its own prefix (`rdfs:label`), an update is refused (execute_sparql_update "
        "changes the graph), a federated query (SERVICE) too, and a type the graph does not have, a key a type does not "
        "carry or a selected variable no pattern binds comes back as a warning beside the results. If the query "
        "returns no results, make it less restrictive (e.g. case-insensitive CONTAINS or REGEX instead of exact string "
        "match, no variable overridden with BIND), or break it down in smaller parts and check them one by one. "
        "Returns, for a SELECT, its columns and rows (at most "
        f"{sparql.MAX_ROWS}, with the total number of rows), each IRI of the graph written prefix:local "
        "(d:<device>:<interface>); for an ASK, a boolean; for a CONSTRUCT or DESCRIBE, the graph in Turtle. "
        + GUIDELINES),
    "execute_sparql_update": (
        "Change the lab's knowledge graph with one SPARQL update: the graph alone changes, no device does "
        "(apply_graph_to_network carries the graph's changes to the devices). The update is checked as a "
        "query is (prefixes declared, a name of another prefix read with its own) and refused when it is no update, "
        "works on whole graphs (LOAD, CLEAR, DROP, CREATE, COPY, MOVE, ADD), names a graph (GRAPH, WITH, USING), has "
        "a blank node, a template variable its WHERE does not bind, a type or key the ontology does not have, or a "
        "literal of another datatype than its key's. It then runs on a copy of the graph and is refused when it "
        "changes nothing (with why), changes what is no configuration (a table a device learnt, a user endpoint, a "
        "connected route), an object's type or name, or a key the ontology marks not configurable, leaves a link to "
        "an object or a part it deleted, creates an object without its type, :id, :device and the IRI of its id, or a "
        "part no object points at, changes too many objects at once, breaks a rule of the graph's shapes (SHACL) that "
        "the graph kept before it, or makes a change no device configuration can hold. Returns the triples it added "
        "and removed, the shape violations it removed, your graph's changes not yet applied to the network "
        "(pending) and the update that undoes it."),
}


@dataclass(frozen=True)
class KGSparqlSimpleConfig(KGSparqlFullConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_SIMPLE"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)


class KGSparqlSimpleANIAdapter(KGSparqlFullANIAdapter):
    """KG_sparql_full's adapter, on each build written in the simple ontology."""

    #: The user endpoints are inventory Devices, in the simple ontology's words.
    outside_lead: ClassVar[str] = OUTSIDE_LEAD
    vocabulary: ClassVar[sparql.Vocabulary] = SIMPLE
    descriptions: ClassVar[dict[str, str]] = DESCRIPTIONS
    update_object_arguments: ClassVar[type] = UpdateObjectArguments
    execute_validation_arguments: ClassVar[type] = ExecuteValidationArguments
    artifact_name: ClassVar[str] = "kg_sparql_simple"
    #: simpleV2's shapes, on the simple graph.
    validate_shapes: ClassVar[Any] = staticmethod(_shacl.validate)
    #: Every form, as before KG_sparql_full 3.1.0: here an ASK (`ask_interface_not_up`) is what looks for the
    #: interfaces not up, and no SELECT that does comes in its place when the ASKs are left out.
    first_turn_forms: ClassVar[tuple[str, ...] | None] = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: The graph the episode starts from, with the pipeline's it was written from: what a change is read against
        #: to become device commands. Set with `working`.
        self.source: _translate.Source | None = None
        self.source_seal: dict[str, str] = {}
        self._translated: _translate.Translated | None = None

    def build_graph(self, adapter: Any, directory: Path, source: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
        """KG_sparql_full's build, then the graph in the simple ontology, written in `directory`/simple: the Turtle
        the load reads. The record says how the build was rewritten (`ontology`) and how many triples it became."""
        nodes, report = super().build_graph(adapter, directory, source)
        if nodes is None:
            return nodes, report
        started = time.monotonic()
        try:
            rewritten, graph = rdf.simple_graph(nodes)
            written = rdf.write(graph, Path(directory) / rdf.BUILT_FOLDER)
        except Exception as exc:  # noqa: BLE001 - the episode goes on, and the message says why
            self.built_directory = None
            return None, {**report, "ok": False,
                          "error": f"the graph could not be written in the simple ontology: {type(exc).__name__}: "
                                   f"{exc}"[:400]}
        self.built_directory = written.parent
        seconds = round(time.monotonic() - started, 3)
        report = {**report, "ontology": {**rewritten.summary(), "triples": len(graph), "seconds": seconds}}
        if isinstance(report.get("seconds"), (int, float)):
            report["seconds"] = round(report["seconds"] + seconds, 3)
        return nodes, report

    # --- the graph's writes and their application ----------------------------------------------

    def start_writes(self, turtle: rdflib.Graph, directory: Path) -> None:
        """KG_sparql_full's, on the simple graph (in `directory`, the build's folder `simple`), with the pipeline's it
        was written from (in the build's own)."""
        pipeline = directory.parent
        self.source = _translate.Source(sparql.read_turtle(pipeline), turtle)
        self.source_seal = _working.seal(pipeline)
        self.working = _working.WorkingGraph(turtle, directory, {"": rdf.SIMPLE_NS, **SIMPLE.extra_prefixes})
        self.gate.prime(turtle)

    def translated(self, graph: rdflib.Graph) -> _translate.Translated:
        """What an edited simple graph is for the compiler (`translate`), read once per graph."""
        if self._translated is None or self._translated.simple is not graph:
            self._translated = _translate.translate(self.source, graph)
        return self._translated

    def check_write(self, after: rdflib.Graph, delta: _working.Delta) -> list[Any]:
        """The simple ontology's rules of a write, then whether the devices can be given what it changes: the model
        reads it at the write, not once its repair is done."""
        return _policy.check_delta(
            self.source, self.working.graph, after, set(delta.added), set(delta.removed),
            max_triples=self.max_write_triples, max_subjects=self.max_write_subjects) or self.translated(after).problems

    def graphs_to_compile(self) -> tuple[_apply.SealedGraph, _apply.SealedGraph]:
        """The pipeline's graph of the episode's start, and the model's last edit written as the compiler reads it, in
        its directory's folder `compiled`. Both simple graphs must still be those sealed."""
        work = self.working
        work.check_seals()
        translated = self.translated(work.graph)
        if translated.problems:  # each write was checked: only a defect of the translation leads here
            raise _apply.ApplyError("; ".join(problem.message for problem in translated.problems))
        written = rdf.write(translated.full, work.directory / COMPILED_FOLDER, "graph.ttl").parent
        return (_apply.sealed_graph(work.initial_directory.parent, self.source_seal),
                _apply.sealed_graph(written, _working.seal(written)))

    def _apply(self, dry_run: bool) -> tuple[str, dict[str, Any]]:
        """KG_sparql_full's apply, what the compiler says of the graph it read said of the model's. The commands, and
        what a device answered, are left as they are."""
        outcome, answer = super()._apply(dry_run)
        if outcome == "compiler_refused" and self.working is not None:
            translated = self.translated(self.working.graph)
            wording = Wording({**self.source.sources, **translated.nodes},
                              {**self.source.shown, **translated.shown})
            answer = {**answer, **{key: wording.value(answer[key]) for key in (
                "error", "problems", "unrepresentable", "unrepresented_changed_predicates") if key in answer}}
        return outcome, answer

    def covered_devices(self) -> list[str]:
        """The devices the first graph was read from, as the build's record or the graph names them."""
        collected = (self.knowledge_graph or {}).get("nodes_collected")
        if collected or self.working is None:
            return sorted(collected or [])
        graph, ns = self.working.initial, rdf.SIMPLE
        return sorted(str(name) for device in graph.subjects(rdflib.RDF.type, ns.Device)
                      if graph.value(device, ns.fact_kind) is None for name in graph.objects(device, ns.id))

    # --- the graph's message ---------------------------------------------------------------------

    def graph_header(self, built: str) -> str:
        return graph_header(built)

    def graph_text(self, nodes: list[dict[str, Any]], report: dict[str, Any], load: dict[str, Any] | None,
                   outside: list[str], built: str, rebuilt: bool) -> str:
        """KG_sparql_full's message, with the simple ontology's header, device names and count of objects."""
        objects = simple.simplify(nodes).objects
        return _full.graph_lines(nodes, report, load, outside, built, rebuilt, header=graph_header,
                                 devices_lead=DEVICES_LEAD, names=simple.device_names(objects),
                                 counted=f"{len(objects)} objects", outside_lead=self.outside_lead)


class KGSparqlSimpleAgent(KGSparqlFullAgent):
    identity = "KG_sparql_simple"
    #: 1.0.0 (2026-12-07, Hugo): KG_sparql_full 1.0.0 with the graph in KG_simple_context 1.3.0's ontology.
    #: 2.0.0 (2026-12-09, Hugo): KG_sparql_full 2.0.0's build (baseV2) written in simpleV2 (NetworkManagementOntology
    #: 2.0.0): the user endpoints as inventory Devices, the connected routes, a route's id without its next hop, the
    #: times the ARP and MAC tables were read; and KG_sparql_full's checks (inverses aside: simpleV2 names none),
    #: with the note on a name several matched objects share (`:name`).
    #: 2.1.0 (2026-12-11, Hugo): KG_sparql_full 3.2.0's changes to what the model is sent. The prompt has it validate
    #: before its first query, for the pairs that fail (`lab_connectivity` names none), and every past turn goes back
    #: with its reasoning. Not its 3.1.0 filter on the examples (`first_turn_forms`).
    #: 3.0.0 (2026-12-11, Hugo): graph only, as KG_sparql_full 3.0.0, on the simple graph: the model changes it in
    #: SPARQL (`execute_sparql_update`, with update examples in the simple ontology), each write checked (syntax, the
    #: rules of a write, simpleV2's shapes, and that the devices can be given the change), and applies it to the
    #: network once (`apply_graph_to_network`). update_config, update_object and rollback_config are no longer
    #: offered. A part of an object (a rule, a static mapping) has an IRI of its own, where it was a blank node.
    #: 4.0.0 (2026-12-16, Hugo): KG_sparql_full 4.0.0's applications: after one that changed the network, the simple
    #: graph rebuilt from the devices (with the pipeline's it is written from) becomes the model's copy and the next
    #: application's reference, up to `max_applications` an episode, each after an `execute_validation` of the last.
    #: 4.1.0 (2026-12-18, Hugo): KG_sparql_full 4.1.0's examples, in the simple ontology: made-up names and values,
    #: said to be made up, 9 forms of a change where there were the repairs of the bench's faults, and no query
    #: example that looks for a fault. The prompt's illustration of a part's IRI is made up too (`d:node1:ruleset:`).
    version = "4.1.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlSimpleANIAdapter

    def __init__(
        self,
        config: KGSparqlSimpleConfig | None = None,
        ani: ContainerLabANI | None = None,
        *,
        model: Any | None = None,
        agent_factory: Any = create_agent,
        graphdb: GraphDB | None = None,
        index: _index.Index | None = None,
    ) -> None:
        super().__init__(config or KGSparqlSimpleConfig.from_env(), ani, model=model, agent_factory=agent_factory,
                         graphdb=graphdb, index=index)

