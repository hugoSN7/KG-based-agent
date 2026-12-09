"""KG_sparql_full: the lab's graph in the baseV2 ontology, loaded in GraphDB and read in SPARQL, with sparql-llm's
retrieval and validation.

The graph is built by this subject's own pipeline (`graph.build_graph`, graph_management/generation), in baseV2
(ontology/ontologyMultiLayers.ttl): the evidence KG_full_context reads, and the lab's declared topology for the cables
and the user endpoints, which the graph holds as inventory devices. It is built before the first turn and again after
each change the model makes to the network (KG_full_context's `GraphMessages`). The model is not handed it: each
build is loaded into a GraphDB repository (`graphdb.GraphDB.load`), and the model reads it with SPARQL.

Before the first turn, after the graph's message (what was loaded, the device names, the nodes the graph leaves
out), the subject joins what sparql-llm's agent retrieves before it answers (its `retrieve` node): the query examples
and the class schemas closest to the task, searched with the intent and each public success criterion
(`sparql.retrieval_queries`), in a message of their own that no rebuild replaces (`SparqlGraphMessages`).

The model has the three tools of sparql-llm's MCP server, written here: `search_sparql_examples`,
`search_sparql_classes`, `execute_sparql_query`; and KG_full_context's five, which read no device. A query is checked
before it runs (`sparql.check`, verifications/syntaxical: prefixes declared, updates and federated queries
refused, sparql-llm's validation against the graph's schema as warnings), runs without inference within `query_seconds`, and comes back at most
`sparql.MAX_ROWS` rows, cut to `max_context_chars`. A SELECT's answer says when a label it writes for a node it does
not select is carried by several of the nodes it matches (verifications/content, `shared_label`). Each SPARQL call is a row of `ani_operations` (category `tool`, no
`source`: the model's call) with a `sparql` object for the record and the report.

KG_sparql_simple subclasses the adapter and the agent: the adapter's `vocabulary` (prefixes, schema, examples,
documents), `descriptions`, `graph_header` and `graph_text` are what a subject that loads the graph in other terms
changes, with the lead of the lab's nodes outside the graph (`outside_lead`, in the simple ontology's words), and the
rest stays this subject's.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.ani_report import operation_summary, public_task_for_model
from sut.common.langchain.baseline_tools import ANIArguments, ExecutionBudgetExceeded
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.own_reads import read_on_own_behalf
from sut.common.langchain.v2_agent import LangChainAgentV2
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments

from sut.KG_full_context import agent as _full

from . import graph as _graph
from . import index as _index
from . import sparql
from .graphdb import DEFAULT_REPOSITORY, DEFAULT_URL, GraphDB
from .sparql_llm.formatting import format_docs
from .verifications.content import shared_labels as _shared

KGFullContextAgent = _full.KGFullContextAgent
KGFullContextANIAdapter = _full.KGFullContextANIAdapter
KGFullContextConfig = _full.KGFullContextConfig
BUILT_BEFORE_FIRST_TURN = _full.BUILT_BEFORE_FIRST_TURN
GRAPH_SOURCE = _full.GRAPH_SOURCE
GraphMessages = _full.GraphMessages
outside_attachments = _full.outside_attachments

#: The tools of sparql-llm's MCP server, offered before KG_full_context's.
SPARQL_TOOLS = ("search_sparql_examples", "search_sparql_classes", "execute_sparql_query")
#: Every tool the model is handed, in order.
TOOLS = (*SPARQL_TOOLS, *_full.TOOLS)
#: The id of the message with what the retrieval found before the first turn: no rebuild touches it.
RETRIEVED_ID = "retrieved_docs"
#: How many documents the retrieval keeps, as sparql-llm's `default_number_of_retrieved_docs`; half of them for each
#: search when there are more than three queries, as sparql-llm halves them past three steps.
RETRIEVED_EXAMPLES = 10
#: How many class schemas the retrieval before the first turn keeps: sparql-llm searches the classes a model
#: extracted from the question; here they are searched with the same queries as the examples, and fewer are kept.
RETRIEVED_CLASSES = 5
#: How many documents a search tool returns.
SEARCHED = 10


def graph_header(built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The first line of the message about the graph, saying when it was `built`."""
    return (f"The knowledge graph of the lab, {built} from the configuration and state of its devices read through "
            "the ANI, is loaded in a SPARQL store: read it with execute_sparql_query. Its classes and predicates are "
            f"those of the # Ontology section, in the namespace of the prefix `:` <{sparql.NS}>.")


GRAPH_HEADER = graph_header()

#: Said before the device names: the names the tools take, and that a node's id is none of them.
DEVICES_LEAD = ("Devices whose configuration the graph holds, by the name the tools take (the rdfs:label of each "
                ":Device; a node's id, such as :Device_firewall, is not a device name): ")
#: Said before the lab's nodes whose configuration was not read: the user endpoints, which the graph holds as
#: inventory devices (`graph.inventory_facts`).
OUTSIDE_LEAD = ("Nodes of the lab whose configuration the graph does not hold (user endpoints), by the name the tools "
                "take: the graph has each from the lab's declared topology only, as a :Device with :factKind "
                "\"inventory\", its chassis and its cabled ports, and shows its addresses only as entries in the ARP "
                "and MAC tables of the devices that learnt them. Each with the ports it shares a segment with, as the "
                "declared topology gives them (the lab as designed, not its state):")
#: The fact kind of what only the lab's declared topology states (`fact_kind.INVENTORY`).
INVENTORY = "inventory"

#: How a node is named where v2 says "as get_topology_simple lists it".
NODE = "One node name: a device's name, the rdfs:label of its :Device in the graph."
#: How a ping's source is named, where v2 says "the node".
SOURCE = ("icmp: the node the pings are sent from, by its name: a device's name (the rdfs:label of its :Device), "
          "or as the public validation names the ends of its pings. A node's id is not a node name.")


def _types(node: dict[str, Any]) -> list[str]:
    return node["type"] if isinstance(node.get("type"), list) else [node.get("type")]


def device_names(nodes: list[dict[str, Any]]) -> list[str]:
    """The label of every :Device of these nodes whose configuration was read (not the inventory's alone), sorted."""
    return sorted({str(node["label"]) for node in nodes
                   if node.get("label") and "Device" in _types(node)
                   and INVENTORY not in (node.get("values") or {}).get("factKind", [])})


def outside_block(attachments: list[str], lead: str = OUTSIDE_LEAD) -> str:
    """The lines on the lab's nodes whose configuration the graph does not hold, or nothing when there are none."""
    return "\n".join([lead, *(f"- {line}" for line in attachments)]) if attachments else ""


class UpdateObjectArguments(V2UpdateObjectArguments):
    node: str = Field(min_length=1, description=NODE)


class ValidationCheck(V2ValidationCheck):
    source: str | None = Field(default=None, description=SOURCE)


class ExecuteValidationArguments(V2ExecuteValidationArguments):
    checks: list[ValidationCheck] = Field(
        min_length=1, description=V2ExecuteValidationArguments.model_fields["checks"].description)


class SearchExamplesArguments(ANIArguments):
    question: str = Field(min_length=1, description="The question to be answered with a SPARQL query.")
    steps: list[str] | None = Field(default=None, description=(
        "The question split in standalone smaller parts, each searched too; leave empty if the question is one step."))


class SearchClassesArguments(ANIArguments):
    classes: list[str] = Field(min_length=1, description=(
        "High level concepts and potential classes of the graph, such as 'firewall rule' or 'VLAN'."))


class ExecuteSparqlArguments(ANIArguments):
    sparql_query: str = Field(min_length=1, description="One SPARQL query: SELECT, ASK, CONSTRUCT or DESCRIBE.")


#: The guidelines of sparql-llm's tools and prompts (`SPARQL_QUERY_GUIDELINES`, `RESOLUTION_INSTRUCTIONS`,
#: `FIX_QUERY_PROMPT`), for one graph and no endpoint.
GUIDELINES = ("Base the query on the query examples and the classes schemas, with their prefixes, classes and "
              "predicates. Use DISTINCT as much as possible, and LIMIT when you do not need every row.")

DESCRIPTIONS = {
    "search_sparql_examples": (
        "Search SPARQL query examples relevant to a question about the lab's network. Use the examples as a base to "
        "write a SPARQL query answering the question, then use search_sparql_classes to check the details of the "
        "classes and predicates used in the query. Returns each example's question and query. " + GUIDELINES),
    "search_sparql_classes": (
        "Search classes and their schema (predicates and the types of their values) in the graph. Returns the "
        "relevant classes schemas in ShEx format."),
    "execute_sparql_query": (
        "Execute a SPARQL query on the lab's knowledge graph. The query is checked first: undeclared prefixes of "
        "the graph (:, rdf, rdfs, owl, xsd) are declared, a name of one of them written after `:` (`:rdfs:label`) "
        "is read with its own prefix (`rdfs:label`), a named inverse the graph never stores (`:hosts`) is read as "
        "the relation it is the inverse of, walked backwards (`^:hostedOn`), an update or a federated query "
        "(SERVICE) is refused, and a class the graph does not have, a predicate a class does not carry or a "
        "selected variable no pattern binds comes back as a warning beside the results. If the query returns no results, make it less restrictive (e.g. case-insensitive CONTAINS or "
        "REGEX instead of exact string match, no variable overridden with BIND), or break it down in smaller parts "
        "and check them one by one. Returns, for a SELECT, its columns and rows (at most "
        f"{sparql.MAX_ROWS}, with the total number of rows), each IRI of the graph written :local; for an ASK, a "
        "boolean; for a CONSTRUCT or DESCRIBE, the graph in Turtle. " + GUIDELINES),
}


def graph_lines(nodes: list[dict[str, Any]], report: dict[str, Any], load: dict[str, Any] | None,
                outside: list[str], built: str, rebuilt: bool, *, header: Any = graph_header,
                devices_lead: str = DEVICES_LEAD, names: list[str] | None = None, counted: str | None = None,
                outside_lead: str = OUTSIDE_LEAD) -> str:
    """The message about one build: what was loaded and when, or why it was not; the device names; the lab's nodes
    whose configuration the graph does not hold. A subject that writes the graph otherwise (KG_sparql_simple) gives
    its own `header`, `devices_lead`, device `names`, what it `counted` (`363 nodes` here) and `outside_lead`."""
    lines = [header(built)]
    stamp = time.strftime("%H:%M:%S UTC", time.gmtime())
    if load is not None and load.get("ok"):
        count = counted if counted is not None else f"{report.get('graph_nodes', len(nodes))} nodes"
        lines.append(f"Loaded at {stamp}: {count}, {load.get('triples')} "
                     "triples." + (" Every query reads this graph from now on." if rebuilt else ""))
    elif load is not None:
        lines.append(f"The graph could not be loaded into the SPARQL store: {load.get('error')}. "
                     + ("The store may now be empty or hold part of the graph: a query may miss facts."
                        if rebuilt else "execute_sparql_query answers that the graph is not loaded."))
    names = device_names(nodes) if names is None else names
    if names:
        lines.append(f"{devices_lead}{', '.join(names)}.")
    block = outside_block(list(outside), outside_lead)
    if block:
        lines.append(block)
    return "\n\n".join(lines)


def rewritten_note(rewritten: list[tuple[str, str]]) -> str:
    """What the answer says of the names `check` rewrote (`:rdfs:label` read as `rdfs:label`)."""
    pairs = ", ".join(f"{written} as {read}" for written, read in rewritten)
    return (f"read {pairs}: a name of another prefix is written with that prefix alone, without `:` before it "
            "(`:rdfs:label` would name a predicate of the graph's namespace that no node carries).")


def inverted_note(inverted: list[tuple[str, str]]) -> str:
    """What the answer says of the named inverses `check` read backwards (`:macTableOf` read as `^:hasMACTable`)."""
    pairs = ", ".join(f"{written} as {read}" for written, read in inverted)
    return (f"read {pairs}: the graph never stores a named inverse, and reads it as the relation it is the inverse "
            "of, walked backwards with `^`.")


def unbound_note(unbound: list[str], bound: list[str]) -> str:
    """What the answer says of the variables a SELECT projects and no pattern of its WHERE binds."""
    names = ", ".join(f"?{name}" for name in unbound)
    one = len(unbound) == 1
    binds = ", ".join(f"?{name}" for name in bound) or "no variable"
    return (f"{names} {'is' if one else 'are'} selected but no pattern of the query binds {'it' if one else 'them'}: "
            f"{'its column is' if one else 'their columns are'} empty in every row. The query binds {binds}.")


#: How many of the nodes a shared label matches its note names.
SHARED_SHOWN = 6


def shared_label_note(shared: _shared.SharedLabel, vocabulary: sparql.Vocabulary = sparql.FULL) -> str:
    """What the answer says of a label the query writes for a node it does not select, which several nodes it
    matches carry (`verifications/content/shared_labels.py`): the nodes, and how to keep one."""
    ids = [sparql.compact(node, vocabulary) for node in shared.nodes]
    listed = ", ".join(ids[:SHARED_SHOWN]) + (", ..." if len(ids) > SHARED_SHOWN else "")
    variable = f"?{shared.variable}"
    word = sparql.local_name(shared.predicate)
    note = (f'"{shared.label}" is the {word} of {len(ids)} nodes this query matches ({listed}), and {variable} is not '
            f"selected: a row does not say which of them it comes from, unless another column does. Select {variable}")
    if shared.path and shared.device is not None:
        steps = "/".join(("^" if backwards else "") + sparql.compact(predicate, vocabulary)
                         for predicate, backwards in shared.path)
        name = sparql.compact(vocabulary.device_name, vocabulary)
        note += f', or keep one of them ({variable} {steps}/{name} "{shared.device}")'
    return note + "."


def retrieved_text(examples: list[dict[str, Any]], classes: list[dict[str, Any]]) -> str:
    """The retrieval's message, sorted by score as sparql-llm sorts it and written by its `format_docs`."""
    docs = sorted([*examples, *classes], key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True)
    return ("Documents retrieved for this task before your first turn (query examples, with the question each answers "
            "and its query, and classes schemas in ShEx) that will help you query the graph:\n"
            + format_docs(docs))


def documents_record(docs: list[dict[str, Any]],
                     vocabulary: sparql.Vocabulary = sparql.FULL) -> list[dict[str, Any]]:
    return [{"id": _index.document_id(doc, vocabulary),
             "type": "example" if doc.get("doc_type") == _index.EXAMPLES else "class",
             "score": round(float(doc.get("_relevance_score") or 0.0), 6)} for doc in docs]


@dataclass(frozen=True)
class KGSparqlFullConfig(KGFullContextConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_FULL"
    #: The GraphDB the graph is loaded into and queried in, and its repository (`deploy/graphdb`).
    graphdb_url: str = DEFAULT_URL
    graphdb_repository: str = DEFAULT_REPOSITORY
    #: GraphDB's timeout for one query, in seconds.
    query_seconds: float = 60.0
    #: Where the retrieval's index is kept, and the model it is embedded with.
    index_directory: str = str(_index.DEFAULT_DIRECTORY)
    embedding_model: str = _index.DEFAULT_MODEL

    @classmethod
    def from_env(cls) -> "KGSparqlFullConfig":
        config = super().from_env()
        prefix = cls.ENV_PREFIX
        return dataclasses.replace(
            config,
            graphdb_url=os.getenv(f"{prefix}_GRAPHDB_URL") or cls.graphdb_url,
            graphdb_repository=os.getenv(f"{prefix}_GRAPHDB_REPOSITORY") or cls.graphdb_repository,
            query_seconds=float(os.getenv(f"{prefix}_QUERY_SECONDS") or cls.query_seconds),
            index_directory=os.getenv(f"{prefix}_INDEX_DIRECTORY") or cls.index_directory,
            embedding_model=os.getenv(f"{prefix}_EMBEDDING_MODEL") or cls.embedding_model,
        )


class KGSparqlFullANIAdapter(KGFullContextANIAdapter):
    """KG_full_context's adapter, which loads each graph it builds into GraphDB and offers the SPARQL tools."""

    #: How the graph is built: this subject's pipeline, in baseV2 (`graph.build_graph`); a test stands in for it.
    build_turtle = staticmethod(_graph.build_graph)
    #: The graph's terms: its queries' prefixes, its schema, its documents (KG_sparql_simple has its own).
    vocabulary: ClassVar[sparql.Vocabulary] = sparql.FULL
    #: The SPARQL tools' descriptions, and the arguments of the two v2 tools that name a node.
    descriptions: ClassVar[dict[str, str]] = DESCRIPTIONS
    update_object_arguments: ClassVar[type] = UpdateObjectArguments
    execute_validation_arguments: ClassVar[type] = ExecuteValidationArguments
    #: Said before the lab's nodes whose configuration the graph does not hold.
    outside_lead: ClassVar[str] = OUTSIDE_LEAD
    #: Where the builds are written, under the artifact directory.
    artifact_name: ClassVar[str] = "kg_sparql_full"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.graphdb: GraphDB | None = None
        self.index: _index.Index | None = None
        self.query_seconds = 60.0
        self.graph_call_limit: int | None = None
        #: The directory of the last build, which the load reads.
        self.built_directory: Path | None = None
        #: The build the repository holds: 0 for the one before the first turn, n after the n-th rebuild; None while
        #: it holds none whole (no load yet, or the last one failed).
        self.graph_version: int | None = None
        #: The schema a query is checked against: the base schema and what the last build loaded holds.
        self.schema = sparql.schema_for_validation(vocabulary=self.vocabulary)
        #: The last build's Turtle, in rdflib: what GraphDB holds once it is loaded, where a shared label's nodes
        #: are found (`verifications/content`).
        self.graph: Any = None
        #: What the retrieval before the first turn did, for the record.
        self.retrieval: dict[str, Any] | None = None
        #: The SPARQL calls made, and those refused past `graph_call_limit`.
        self.graph_calls = 0
        self.graph_refused = 0

    def configure(self, *, graphdb: GraphDB, index: _index.Index, query_seconds: float,
                  graph_call_limit: int | None) -> None:
        self.graphdb, self.index = graphdb, index
        self.query_seconds, self.graph_call_limit = query_seconds, graph_call_limit

    # --- the graph -------------------------------------------------------------------------

    def build_graph(self, adapter: Any, directory: Path, source: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
        """The build (called as KG_full_context calls its static one, the adapter first), and where it wrote the
        Turtle the load reads."""
        self.built_directory = Path(directory)
        return self.build_turtle(adapter, directory, source)

    def graph_directory(self) -> Path:
        episode = re.sub(r"[^A-Za-z0-9._-]+", "_", str(self.task.get("scenario_id") or "episode"))
        return self.artifact_directory / self.artifact_name / f"{episode}-{time.strftime('%Y%m%dT%H%M%S')}"

    def load_graph(self, version: int) -> dict[str, Any]:
        """Load the last build into GraphDB: the repository emptied, each Turtle file sent, its size checked against
        the build's triples. The schema queries are checked against becomes the build's."""
        directory = Path(self.built_directory or self.graph_directory())
        try:
            turtle = sparql.read_turtle(directory)
        except Exception as exc:  # noqa: BLE001 - the episode goes on, and the message says why
            return {**(self.graphdb.describe() if self.graphdb else {}), "ok": False,
                    "error": f"the Turtle could not be read: {type(exc).__name__}: {exc}"[:400]}
        self.schema = sparql.schema_for_validation(turtle, self.vocabulary)
        self.graph = turtle
        if self.graphdb is None:
            return {"ok": False, "error": "no GraphDB is configured"}
        load = self.graphdb.load(directory, expected=len(turtle))
        self.graph_version = version if load.get("ok") else None
        return {**load, "graph_version": self.graph_version}

    def graph_header(self, built: str) -> str:
        """The first line of the message about the graph, saying when it was `built`."""
        return graph_header(built)

    def graph_text(self, nodes: list[dict[str, Any]], report: dict[str, Any], load: dict[str, Any] | None,
                   outside: list[str], built: str, rebuilt: bool) -> str:
        """The message about one build (`graph_lines`)."""
        return graph_lines(nodes, report, load, outside, built, rebuilt)

    def graph_message(self) -> str:
        """The message about the graph built before the first turn and loaded into GraphDB, or why it is not."""
        self.first_directory = self.graph_directory()
        nodes, report = self.build_graph(self, self.first_directory, GRAPH_SOURCE)
        outside = _graph.nodes_outside_graph(self.ani)
        topology = read_on_own_behalf(self, "get_topology", {}, GRAPH_SOURCE) if outside else None
        self.outside = attachments = outside_attachments(topology, outside)
        if nodes is None:
            message = (f"{self.graph_header(BUILT_BEFORE_FIRST_TURN)}\n\nThe knowledge graph could not be built: "
                       f"{report.get('error')}")
            if attachments:
                message += "\n\n" + outside_block(attachments, self.outside_lead)
            extra: dict[str, Any] = {}
        else:
            load = self.load_graph(0)
            message = self.graph_text(nodes, report, load, attachments, BUILT_BEFORE_FIRST_TURN, False)
            extra = {"graphdb": load}
        self.knowledge_graph = {**report, **extra, "nodes_outside_graph": attachments, "chars": len(message)}
        load_seconds = (extra.get("graphdb") or {}).get("seconds")
        if isinstance(report.get("seconds"), (int, float)) and isinstance(load_seconds, (int, float)):
            # The preparation before the first turn is the build, then the load: `seconds` counts both, as a
            # rebuild's do (`graph_after_change` times its whole message).
            self.knowledge_graph.update(build_seconds=report["seconds"],
                                        seconds=round(report["seconds"] + load_seconds, 3))
        return message

    def rebuilt_message(self, nodes: list[dict[str, Any]], built: str) -> tuple[str, dict[str, Any]]:
        """A graph rebuilt after a change, loaded in place of the one before."""
        load = self.load_graph(len(self.graph_rebuilds) + 1)
        return self.graph_text(nodes, {"graph_nodes": len(nodes)}, load, self.outside, built, True), {"graphdb": load}

    # --- the retrieval before the first turn -------------------------------------------------

    def retrieved_message(self) -> str | None:
        """sparql-llm's `retrieve`: the examples and class schemas closest to the task, searched with its intent and
        each success criterion as the model reads them, or why there are none."""
        started = time.monotonic()
        queries = sparql.retrieval_queries(public_task_for_model(self.task))
        # sparql-llm halves k past 3 steps, its question not counted: here the criteria, the intent not counted.
        limit = max(1, RETRIEVED_EXAMPLES // 2) if len(queries) - 1 > 3 else RETRIEVED_EXAMPLES
        record: dict[str, Any] = {"queries": queries, "model": self.index.model_name if self.index else None}
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            if not queries:
                raise RuntimeError("the task has no intent nor success criterion to search with")
            examples = self.index.search(queries, _index.EXAMPLES, limit)
            classes = self.index.search(queries, _index.CLASSES, RETRIEVED_CLASSES)
            message = retrieved_text(examples, classes)
            record.update(ok=True, documents=documents_record(sorted(
                [*examples, *classes], key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True),
                self.vocabulary))
        except Exception as exc:  # noqa: BLE001 - the episode goes on without them, and the message says why
            message = ("No query examples or classes schemas could be retrieved for this task before your first "
                       f"turn: {type(exc).__name__}: {exc}"[:600] + ". search_sparql_examples and "
                       "search_sparql_classes may still answer.")
            record.update(ok=False, documents=[], error=f"{type(exc).__name__}: {exc}"[:400])
        self.retrieval = {**record, "chars": len(message), "seconds": round(time.monotonic() - started, 3)}
        return message

    # --- the SPARQL tools --------------------------------------------------------------------

    def _sparql_call(self, operation: str, arguments: dict[str, Any], run: Any) -> str:
        """One SPARQL tool call: refused past the deadline, after the submission or past `graph_call_limit`, then
        run, answered to the model as JSON and filed in `ani_operations` with its `sparql` object."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded("execution budget exhausted before a SPARQL tool call")
        started = time.monotonic()
        if self.trace.submission is not None:
            answer, details = {"ok": False, "error": "the episode ended with submit_result; this call was not sent",
                               "dispatched": False}, {}
        elif self.graph_call_limit is not None and self.graph_calls >= self.graph_call_limit:
            self.graph_refused += 1
            answer, details = {"ok": False, "dispatched": False,
                               "error": f"the graph call limit ({self.graph_call_limit} calls) is reached: "
                                        "this call was not sent"}, {}
        else:
            self.graph_calls += 1
            answer, details = run()
        result = {"operation": operation, **answer}
        event = operation_summary(operation, result, time.monotonic() - started, arguments)
        event["artifact_ref"] = None
        event["sparql"] = details
        if answer.get("ok") and "text" in answer:
            # The documents a search found, as sparql-llm writes them: their queries and shapes stay readable.
            reply = str(answer["text"])
        else:
            reply = json.dumps(answer, ensure_ascii=False)
        # Printed with the call, shortened: a query's rows reach the run's page as they come.
        self.trace.record(event, answer=reply)
        if not answer.get("ok"):
            self.trace.failed_operations += 1
        return reply

    def _search(self, queries: list[str], doc_type: str) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            docs = self.index.search(queries, doc_type, SEARCHED)
        except Exception as exc:  # noqa: BLE001 - answered to the model
            error = f"the search failed: {type(exc).__name__}: {exc}"[:400]
            return {"ok": False, "error": error}, {"queries": queries, "doc_type": doc_type, "documents": []}
        text = format_docs(docs) or "No document found."
        if len(text) > self.max_context_chars:
            text = text[: self.max_context_chars] + "\n[cut: search with fewer or narrower terms to read the rest]"
        return {"ok": True, "text": text}, {"queries": queries, "doc_type": doc_type,
                                                 "documents": documents_record(docs, self.vocabulary)}

    def _execute(self, query: str) -> tuple[dict[str, Any], dict[str, Any]]:
        checked = sparql.check(query, self.schema, self.vocabulary)
        details: dict[str, Any] = {
            "query": query, "fixed_query": checked.fixed_query, "form": checked.form,
            "rewritten": [list(pair) for pair in checked.rewritten],
            "inverted": [list(pair) for pair in checked.inverted],
            "validation_errors": checked.errors, "unbound": checked.unbound, "shared_labels": [], "graph_version": self.graph_version,
            "repository": self.graphdb.repository if self.graphdb else None,
            "rows": None, "rows_shown": None, "truncated": False, "graphdb_seconds": None}
        if checked.refusal is not None:
            details["refusal"] = checked.refusal
            return {"ok": False, "dispatched": False, "error": f"refused: {checked.refusal}"}, details
        if self.graphdb is None or self.graph_version is None:
            reason = ((self.knowledge_graph or {}).get("graphdb") or {}).get("error") or (
                self.knowledge_graph or {}).get("error") or "no graph was loaded"
            return {"ok": False, "dispatched": False, "error": f"the graph is not loaded in the SPARQL store: "
                                                               f"{reason}"[:600]}, details
        remaining = (self.deadline - time.monotonic()) if self.deadline is not None else self.query_seconds
        answer = self.graphdb.query(checked.sent, checked.form, max(1.0, min(self.query_seconds, remaining)))
        details["graphdb_seconds"] = answer.seconds
        head: dict[str, Any] = {"ok": answer.ok, "form": checked.form}
        if checked.fixed_query:
            head["query_run"] = checked.sent
        if checked.rewritten:
            head["rewritten"] = rewritten_note(checked.rewritten)
        if checked.inverted:
            head["inverted"] = inverted_note(checked.inverted)
        if checked.errors:
            head["schema_warnings"] = checked.errors
        if checked.unbound:
            head["unbound"] = unbound_note(checked.unbound, checked.bound)
        if not answer.ok:
            return {**head, "error": answer.error}, details
        if checked.form == "SELECT":
            try:
                shared = _shared.shared_labels(checked.sent, self.graph, self.vocabulary.device_class,
                                               self.vocabulary.names, self.vocabulary.device_name)
            except Exception as exc:  # noqa: BLE001 - the answer goes without the note, and the record says why
                shared, details["shared_labels_error"] = [], f"{type(exc).__name__}: {exc}"[:300]
            details["shared_labels"] = [{"variable": item.variable, "label": item.label, "nodes": len(item.nodes)}
                                        for item in shared]
            if shared:
                head["shared_label"] = " ".join(shared_label_note(item, self.vocabulary) for item in shared)
        overhead = len(json.dumps(head, ensure_ascii=False)) + 32
        results = sparql.format_results(checked.form, answer.payload, max(256, self.max_context_chars - overhead),
                                         vocabulary=self.vocabulary)
        details.update(rows=results.rows, rows_shown=results.shown, truncated=results.truncated)
        body = results.text if checked.form in ("CONSTRUCT", "DESCRIBE") else json.loads(results.text)
        return {**head, "results": body}, details

    def sparql_tools(self) -> list[BaseTool]:
        adapter = self

        @tool("search_sparql_examples", args_schema=SearchExamplesArguments,
              description=adapter.descriptions["search_sparql_examples"])
        def search_sparql_examples(question: str, steps: list[str] | None = None) -> str:
            arguments = {"question": question, **({"steps": steps} if steps else {})}
            return adapter._sparql_call("search_sparql_examples", arguments,
                                        lambda: adapter._search([question, *(steps or [])], _index.EXAMPLES))

        @tool("search_sparql_classes", args_schema=SearchClassesArguments,
              description=adapter.descriptions["search_sparql_classes"])
        def search_sparql_classes(classes: list[str]) -> str:
            return adapter._sparql_call("search_sparql_classes", {"classes": classes},
                                        lambda: adapter._search(list(classes), _index.CLASSES))

        @tool("execute_sparql_query", args_schema=ExecuteSparqlArguments,
              description=adapter.descriptions["execute_sparql_query"])
        def execute_sparql_query(sparql_query: str) -> str:
            return adapter._sparql_call("execute_sparql_query", {"sparql_query": sparql_query},
                                        lambda: adapter._execute(sparql_query))

        return [search_sparql_examples, search_sparql_classes, execute_sparql_query]

    def tools(self) -> list[BaseTool]:
        surface = super().tools()
        for item in surface:
            if item.name == "update_object":
                item.args_schema = self.update_object_arguments
            if item.name == "execute_validation":
                item.args_schema = self.execute_validation_arguments
        return [*self.sparql_tools(), *surface]

    # --- the record --------------------------------------------------------------------------

    def sparql_record(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """The SPARQL calls of the episode, counted, and the graph limit's state."""
        rows = [row for row in operations if row.get("operation") in SPARQL_TOOLS and not row.get("source")]
        queries = [row for row in rows if row["operation"] == "execute_sparql_query"]
        return {
            "calls": len(rows),
            "queries": len(queries),
            "queries_ok": sum(row.get("ok") is True for row in queries),
            "queries_refused": sum(bool((row.get("sparql") or {}).get("refusal")) for row in queries),
            "queries_with_warnings": sum(bool((row.get("sparql") or {}).get("validation_errors")) for row in queries),
            "queries_rewritten": sum(bool((row.get("sparql") or {}).get("rewritten")) for row in queries),
            "queries_inverted": sum(bool((row.get("sparql") or {}).get("inverted")) for row in queries),
            "queries_with_unbound": sum(bool((row.get("sparql") or {}).get("unbound")) for row in queries),
            "queries_with_shared_label": sum(bool((row.get("sparql") or {}).get("shared_labels")) for row in queries),
            "searches": len(rows) - len(queries),
            "graph_limit": {"limit": self.graph_call_limit, "used": self.graph_calls, "refused": self.graph_refused,
                            "reached": self.graph_call_limit is not None and self.graph_calls >= self.graph_call_limit},
        }


class SparqlGraphMessages(GraphMessages):
    """KG_full_context's graph messages, with the retrieval's message after the graph's before the first turn: a
    message of its own (`RETRIEVED_ID`), which a rebuild never replaces, since the examples and the schema do not
    depend on the network's state."""

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any]:
        update = super().before_agent(state, runtime)
        retrieved = self.adapter.retrieved_message()
        if retrieved:
            update["messages"].append(HumanMessage(id=RETRIEVED_ID, content=retrieved))
        return update


class KGSparqlFullAgent(KGFullContextAgent):
    identity = "KG_sparql_full"
    #: 1.0.0 (2026-12-06, Hugo): KG_full_context 1.9.0's graph loaded in GraphDB and read in SPARQL, with
    #: sparql-llm's retrieval before the first turn, its three tools and its validation.
    #: 2.0.0 (2026-12-08, Hugo): the graph built by its own pipeline in baseV2 (NetworkManagementOntology 2.0.0):
    #: :Device for a device, plain labels, addresses on the interfaces, cables and user endpoints from the declared
    #: topology, observed tables stamped; the examples and the # Ontology section rewritten for it, and the syntactic
    #: verification moved to verifications/syntaxical.
    version = "2.0.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlFullANIAdapter

    def __init__(
        self,
        config: KGSparqlFullConfig | None = None,
        ani: ContainerLabANI | None = None,
        *,
        model: Any | None = None,
        agent_factory: Any = create_agent,
        graphdb: GraphDB | None = None,
        index: _index.Index | None = None,
    ) -> None:
        config = config or KGSparqlFullConfig.from_env()
        super().__init__(config, ani, model=model, agent_factory=agent_factory)
        self.graphdb = graphdb or GraphDB(config.graphdb_url, config.graphdb_repository)
        self.index = index or _index.Index(config.index_directory, config.embedding_model,
                                           vocabulary=self.adapter_class.vocabulary)

    def _tools(self, adapter: KGSparqlFullANIAdapter) -> list[Any]:
        adapter.configure(graphdb=self.graphdb, index=self.index, query_seconds=self.config.query_seconds,
                          graph_call_limit=self.config.graph_call_limit)
        return super()._tools(adapter)

    def _middleware(self, adapter: KGSparqlFullANIAdapter) -> list[Any]:
        return [SparqlGraphMessages(adapter), *LangChainAgentV2._middleware(self, adapter)]

    def _report(self, adapter: KGSparqlFullANIAdapter | None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """KG_full_context's record, with the retrieval before the first turn, the SPARQL calls and the store."""
        report = super()._report(adapter, *args, **kwargs)
        execution = report["execution"]
        execution["retrieval_before_first_turn"] = adapter.retrieval if adapter is not None else None
        execution["sparql"] = adapter.sparql_record(report["ani_operations"]) if adapter is not None else None
        execution["sparql_store"] = {**self.graphdb.describe(), "query_seconds": self.config.query_seconds,
                                     "index": self.index.state}
        if adapter is not None:
            execution["interaction_limits"]["graph"] = execution["sparql"]["graph_limit"]
        return report
