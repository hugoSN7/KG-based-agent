"""KG_sparql_simple: KG_sparql_full with the graph written in the simple ontology (KG_simple_context's).

The graph is built as KG_sparql_full builds it (KG_full_context's evidence, pipeline and stages), before the first
turn and again after each change the model makes to the network. Each build is then rewritten as KG_simple_context
rewrites it for its model (`simple.simplify`: 92 objects of 8 types instead of 367 nodes of 37 classes on
campus_small) and written in RDF in the simple ontology (`rdf.to_graph`), and that graph, not the pipeline's, is
loaded into GraphDB: the model reads it with SPARQL, in the terms of KG_simple_context's `# Ontology` section.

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
from sut.KG_simple_context import simple
from sut.KG_sparql_full import agent as _full
from sut.KG_sparql_full import index as _index
from sut.KG_sparql_full import sparql

from . import rdf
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
DEVICES_LEAD = ("Devices, by the name the tools take (the :id of each :Device, and the :device of each of its objects; "
                "an Interface's id, device:interface, is not a device name): ")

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
        "the graph (:, d, nm, rdf, rdfs, owl, xsd) are declared, an update or a federated query (SERVICE) is "
        "refused, and a type the graph does not have or a key a type does not carry comes back as a warning beside "
        "the results. If the query returns no results, make it less restrictive (e.g. case-insensitive CONTAINS or "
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

    vocabulary: ClassVar[sparql.Vocabulary] = SIMPLE
    descriptions: ClassVar[dict[str, str]] = DESCRIPTIONS
    update_object_arguments: ClassVar[type] = UpdateObjectArguments
    execute_validation_arguments: ClassVar[type] = ExecuteValidationArguments
    artifact_name: ClassVar[str] = "kg_sparql_simple"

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
                                 counted=f"{len(objects)} objects")


class KGSparqlSimpleAgent(KGSparqlFullAgent):
    identity = "KG_sparql_simple"
    #: 1.0.0 (2026-12-07, Hugo): KG_sparql_full 1.0.0 with the graph in KG_simple_context 1.3.0's ontology.
    version = "1.0.0"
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

