"""KG_sparql_simple: KG_sparql_full with the graph written in the simple ontology (simpleV2).

The graph is built as KG_sparql_full builds it (its own pipeline, in baseV2: the evidence KG_full_context reads, and
the lab's declared topology for the cables and the user endpoints), before the first turn and again after each change
the model makes to the network. Each build is then rewritten in the simple ontology's objects (`simple.simplify`,
KG_simple_context's rewriting moved to baseV2: 109 objects of 8 types instead of 363 nodes of 38 classes on
campus_small) and written in RDF in simpleV2 (`rdf.to_graph`, ontology/ontologySimple.ttl), and that graph, not the
pipeline's, is loaded into GraphDB: the model reads it with SPARQL, in the terms of the prompt's `# Ontology` section.

Everything else is KG_sparql_full's (`KGSparqlFullAgent`), so a defect fixed there is fixed here: the three tools of
sparql-llm's MCP server and KG_full_context's five, the retrieval before the first turn, the check of each query
against the graph's schema, the record. What differs is the vocabulary (`vocabulary.SIMPLE`: the prefixes `:`, `d:`
and `nm:`, the schema, the query examples, the class comments), the GraphDB repository and the index, and the words
of the graph's message and of the tools' descriptions.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments
from sut.common.messages import REASONING_TURNS_SENT_BACK
from sut.KG_sparql_full import agent as _full
from sut.KG_sparql_full import index as _index
from sut.KG_sparql_full import sparql

from . import rdf, simple
from .graphdb import DEFAULT_REPOSITORY, GraphDB
from .vocabulary import SIMPLE

KGSparqlFullAgent = _full.KGSparqlFullAgent
KGSparqlFullANIAdapter = _full.KGSparqlFullANIAdapter
KGSparqlFullConfig = _full.KGSparqlFullConfig
BUILT_BEFORE_FIRST_TURN = _full.BUILT_BEFORE_FIRST_TURN
SparqlGraphMessages = _full.SparqlGraphMessages
TOOLS = _full.TOOLS
RETRIEVED_ID = _full.RETRIEVED_ID
RETRIEVED_CLASSES = _full.RETRIEVED_CLASSES
GUIDELINES = _full.GUIDELINES

#: Where the retrieval's index of the simple ontology is kept. The embedding model is KG_sparql_full's, and so is
#: its download (`index.FASTEMBED_CACHE`).
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"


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
    **_full.DESCRIPTIONS,
    "search_sparql_classes": (
        "Search the types of the graph and their schema (the keys their objects or parts carry, and the types of "
        "their values). Returns the relevant schemas in ShEx format."),
    "execute_sparql_query": (
        "Execute a SPARQL query on the lab's knowledge graph. The query is checked first: undeclared prefixes of "
        "the graph (:, d, nm, rdf, rdfs, owl, xsd) are declared, a name of one of them written after `:` "
        "(`:rdfs:label`) is read with its own prefix (`rdfs:label`), an update or a federated query (SERVICE) is "
        "refused, and a type the graph does not have, a key a type does not carry or a selected variable no "
        "pattern binds comes back as a warning beside the results. If the query returns no results, make it less restrictive (e.g. case-insensitive CONTAINS or "
        "REGEX instead of exact string match, no variable overridden with BIND), or break it down in smaller parts "
        "and check them one by one. Returns, for a SELECT, its columns and rows (at most "
        f"{sparql.MAX_ROWS}, with the total number of rows), each IRI of the graph written prefix:local "
        "(d:<device>:<interface>) and each part written in place as a blank node (_:id); for an ASK, a boolean; for a "
        "CONSTRUCT or DESCRIBE, the graph in Turtle. " + GUIDELINES),
}


@dataclass(frozen=True)
class KGSparqlSimpleConfig(KGSparqlFullConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_SIMPLE"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)


class KGSparqlSimpleANIAdapter(KGSparqlFullANIAdapter):
    """KG_sparql_full's adapter, which loads each build written in the simple ontology."""

    #: The user endpoints are inventory Devices, in the simple ontology's words.
    outside_lead: ClassVar[str] = OUTSIDE_LEAD
    vocabulary: ClassVar[sparql.Vocabulary] = SIMPLE
    descriptions: ClassVar[dict[str, str]] = DESCRIPTIONS
    update_object_arguments: ClassVar[type] = UpdateObjectArguments
    execute_validation_arguments: ClassVar[type] = ExecuteValidationArguments
    artifact_name: ClassVar[str] = "kg_sparql_simple"
    #: The graph is read, never changed: the model changes the devices (KG_sparql_full's tools before its 3.0.0).
    graph_writes: ClassVar[bool] = False
    #: Every form, as before KG_sparql_full 3.1.0: here an ASK (`ask_interface_not_up`) is what names the status.
    first_turn_forms: ClassVar[tuple[str, ...] | None] = None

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
    version = "2.0.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlSimpleANIAdapter
    #: The last turns' alone, as before KG_sparql_full 3.2.0 and as the other subjects.
    reasoning_turns_sent_back: ClassVar[int | None] = REASONING_TURNS_SENT_BACK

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

