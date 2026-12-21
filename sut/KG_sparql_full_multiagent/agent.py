"""KG_sparql_full_multiagent: KG_sparql_full with the repair's orchestration, the graph's reading and its writing
handed to three agents.

- The **orchestrator** is the agent the judge's task reaches. It reads the task, the message of the graph's build (when
  it was built, the device names, the lab's nodes it leaves out) and nothing of the graph itself: no ontology, no query
  example. Its tools are `read_knowledge_graph(request)`, `write_knowledge_graph(request)`, which hand a request in
  natural language to the reader or the writer and answer in natural language (`delegation.Delegate`), and
  KG_sparql_full's `apply_graph_to_network`, `execute_validation` and `submit_result`. Its prompt is
  `prompts/default.txt`: the task, how to ask the two agents, the repair's steps, the configuration compliance rules.
- The **reader** answers one request at a time, each a conversation of its own, with KG_sparql_full's three read tools
  (`search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`). Its prompt (`prompts/agents/reader.txt`)
  says how to read the graph and holds the ontology; its first messages say which graph the store holds and the changes
  not yet applied to the network, then give the query examples and class schemas retrieved for its request
  (`reader_context`). It never changes the graph.
- The **writer** carries out one request at a time, each a conversation of its own, with `search_sparql_update_examples`,
  `search_sparql_classes` and `execute_sparql_update`, each write checked as KG_sparql_full checks it. Its prompt
  (`prompts/agents/writer.txt`) holds the graph's terms, the rules of an update and the ontology; its first messages
  say which graph it changes, the changes not yet applied, each write kept with the update that undoes it, then the
  update examples and class schemas retrieved for its request and the list of every update example
  (`writer_context`). It reads no data of the graph: what it knows of it is what the request says.

The two agents' prompts take the ontology section (and the orchestrator's the configuration compliance section) from
the prompt of the subject they are built on (`{BASE_SECTION:<heading>}`, `compose_prompt`), so that a change there
reaches them. Every model call of the three agents is counted: the report's `execution.token_usage` and `llm_calls` are
their sums, and `execution.agents` gives each agent's own (`AgentUsage`). Every row of `ani_operations` names the agent
that made it (`agent`), and each request the orchestrator made is a row of its own (`read_knowledge_graph`,
`write_knowledge_graph`) with its `delegation`, the rows its agent made before it, and the report's `delegations`.

The graph's build, its load in GraphDB, the checks of each query and each write, the working copy, the applications and
their rebuilds are KG_sparql_full's (`KGSparqlFullAgent`). The mixins (`MultiAgentAdapterMixin`, `MultiAgentMixin`)
hold what three agents change, so that KG_sparql_simple_multiagent applies them to KG_sparql_simple.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.langchain.baseline_tools import ANIArguments
# EMPTY_ANSWER and prompt_sections are read here by the tests of both multi-agent SPARQL subjects.
from sut.common.langchain.delegation import (EMPTY_ANSWER, ORCHESTRATOR, READER, REQUEST_LEAD, WRITER,
                                             DelegateSpec, DelegatingAdapterMixin, DelegatingAgentMixin,
                                             prompt_sections, with_delegate_settings)
from sut.common.langchain.v2_agent import LangChainAgentV2
from sut.KG_sparql_full import agent as _full
from sut.KG_sparql_full import index as _index
from sut.KG_sparql_full.sparql_llm.formatting import format_docs

from .graphdb import DEFAULT_REPOSITORY, GraphDB

APPLY_TOOL = _full.APPLY_TOOL
#: The orchestrator's two tools that hand the graph to an agent.
READ_TOOL, WRITE_TOOL = "read_knowledge_graph", "write_knowledge_graph"
DELEGATION_TOOLS = {READER: READ_TOOL, WRITER: WRITE_TOOL}
#: Each agent's tools, in the order it is handed them.
ORCHESTRATOR_TOOLS = (READ_TOOL, WRITE_TOOL, APPLY_TOOL, "execute_validation", "submit_result")
READER_TOOLS = _full.SPARQL_TOOLS
WRITER_TOOLS = ("search_sparql_update_examples", "search_sparql_classes", "execute_sparql_update")
TOOL_SETS = {ORCHESTRATOR: ORCHESTRATOR_TOOLS, READER: READER_TOOLS, WRITER: WRITER_TOOLS}
#: How many model calls one request of the reader or the writer may make: the last one is told to answer.
DELEGATE_MAX_TURNS = 20
#: What is retrieved for each request: query examples and class schemas for the reader, update examples and class
#: schemas for the writer. Fewer than KG_sparql_full's retrieval before the first turn (10 and 5): a request is
#: narrower than the task.
READER_EXAMPLES, READER_CLASSES = 6, 4
WRITER_UPDATES, WRITER_CLASSES = 3, 3
#: How many changes not yet applied the agents' first message lists.
PENDING_SHOWN = 20
#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_full's documents.
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"
READER_LAST_TURN = ("This is your last turn for this request: answer it now, in words, with what your queries showed "
                    "and what they did not find. Call no tool.")
WRITER_LAST_TURN = ("This is your last turn for this request: answer it now, in words, with each change kept or "
                    "refused and why. Call no tool.")
#: An accepted write's `next`, where KG_sparql_full's (`WRITE_NEXT`) has the model preview and apply.
WRITER_NEXT = ("Only the graph changed: no device did. The orchestrator applies the graph to the network once it holds "
               "the whole repair: make the other changes the request asks for, then answer what you changed.")
READER_DOCUMENTS = ("Documents retrieved for this request (query examples, with the question each answers and its "
                    "query, their names and values are made up, none of them this network's, and classes schemas in ShEx) that will help you query the graph:")
READER_NO_DOCUMENTS = ("No query examples or classes schemas could be retrieved for this request "
                       "(search_sparql_examples and search_sparql_classes may still answer)")
WRITER_DOCUMENTS = ("Documents retrieved for this request (update examples, with the change each makes and its update, "
                    "written with made-up IRIs and values, none of them this network's, and classes schemas in "
                    "ShEx) that will help you write it:")
WRITER_NO_DOCUMENTS = ("No update examples or classes schemas could be retrieved for this request "
                       "(search_sparql_update_examples and search_sparql_classes may still answer)")

DELEGATION_DESCRIPTIONS = {
    READ_TOOL: (
        "Ask the reader agent a question about the lab's knowledge graph, in natural language. The reader queries the "
        "graph in SPARQL (the graph built before your first turn, or rebuilt after your last application, with the "
        "changes the writer kept on it since) and answers in natural language: the objects it found, by their device, "
        "their name and their id in the graph, with their exact values, and what it looked for and did not find. It "
        "never changes the graph. It does not remember your earlier requests: make each one whole, naming the "
        "devices, interfaces, addresses or other objects it is about."),
    WRITE_TOOL: (
        "Ask the writer agent to change the lab's knowledge graph, in natural language: what to change, on which "
        "objects (by their id in the graph, as the reader gave it), from which value to which. The writer writes "
        "SPARQL updates on your copy of the graph, each checked before it is kept (its syntax, the rules of a write, "
        "the graph's shapes, and whether the devices can be given it), and answers in natural language: each change "
        "kept, with the triples it added and removed and the update that undoes it, or refused, with why. A note of "
        "the system ends the answer: the writes kept and refused, and your graph's changes not yet applied to the "
        "network. Only the graph changes: apply_graph_to_network carries it to the network. The writer does not read "
        "the graph and does not remember your earlier requests: give it the ids and the current values the reader "
        "found."),
}


class ReadRequestArguments(ANIArguments):
    request: str = Field(min_length=1, description=(
        "Your question to the reader, whole: what to find in the graph, about which objects, and what to say of "
        "them."))


class WriteRequestArguments(ANIArguments):
    request: str = Field(min_length=1, description=(
        "The change to make, whole: the objects by their id in the graph, each value to change from what to what, or "
        "the object to create or delete with its values."))


# --- the prompts --------------------------------------------------------------------------------
# Composed by the shared module (`compose_prompt`, `load_agent_prompt`): `prompts/default.txt` is the orchestrator's,
# `prompts/agents/reader.txt` and `writer.txt` the two agents', each `{BASE_SECTION:<heading>}` taken from
# KG_sparql_full's prompt.


# --- what each agent reads ----------------------------------------------------------------------

def _replaced(text: str, old: str, new: str) -> str:
    """`text` with `old` replaced by `new`; `old` must be there, so that a wording changed in the subject built on fails
    here, at import, rather than leave a tool's description naming a tool its agent has not."""
    if old not in text:
        raise ValueError(f"the description to rewrite no longer says {old!r}")
    return text.replace(old, new)


def delegated_descriptions(base: dict[str, str]) -> dict[str, str]:
    """The tools' descriptions of the subject built on (`base`), as each of the three agents reads them: the reader's
    query refuses an update the writer makes, the writer writes from the request and does not apply, the orchestrator
    has the graph read and changed by the two agents."""
    descriptions = dict(base)
    descriptions["execute_sparql_query"] = _replaced(
        base["execute_sparql_query"], "an update is refused (execute_sparql_update changes the graph)",
        "an update is refused (the writer agent changes the graph, not you)")
    descriptions["search_sparql_update_examples"] = _replaced(
        base["search_sparql_update_examples"],
        "with the IRIs and values of the nodes you found with execute_sparql_query",
        "with the IRIs and values the request gives")
    descriptions["execute_sparql_update"] = _replaced(
        base["execute_sparql_update"], "(apply_graph_to_network carries the graph's changes to the devices)",
        "(the orchestrator carries the graph's changes to the devices with apply_graph_to_network)")
    apply = _replaced(base[APPLY_TOOL], "The graph you edited is compared",
                      "Your graph, as the writer edited it for you, is compared")
    descriptions[APPLY_TOOL] = _replaced(apply, "find why in the rebuilt graph, change it and apply again",
                                         f"find why in the rebuilt graph ({READ_TOOL}), have it changed "
                                         f"({WRITE_TOOL}) and apply again")
    return {**descriptions, **DELEGATION_DESCRIPTIONS}


#: The tool names in what the orchestrator reads of the graph's messages and of an apply's answer: it reads and changes
#: the graph through its agents.
ORCHESTRATOR_WORDS = (
    ("read it with execute_sparql_query", f"read it through {READ_TOOL}"),
    ("Every query reads this graph from now on.", "The reader reads this graph from now on."),
    ("a query may miss facts", "the reader may miss facts"),
    ("execute_sparql_update", WRITE_TOOL),
    ("execute_sparql_query", READ_TOOL),
)
#: The first line of the graph's message as the orchestrator reads it, in place of the subject's (`graph_header`),
#: which names the store's prefixes and the `# Ontology` section of a prompt the orchestrator has not.
ORCHESTRATOR_HEADER = ("The knowledge graph of the lab, {built} from the configuration and state of its devices read "
                       "through the ANI, is loaded in a store you do not read yourself: the reader reads it for you ("
                       + READ_TOOL + ") and the writer changes it (" + WRITE_TOOL + ").")
#: What stands for when the graph was built, to find the subject's header in a message whatever its time.
_BUILT_SLOT = "\x00built\x00"
#: The same in what the writer reads of a refusal: it has no query tool. The node an update names is the
#: orchestrator's to give, as the reader read it: a refusal of a node the graph does not hold (`unknown_node`,
#: KG_sparql_full's and KG_sparql_simple's) sends the writer back to it, and not to one of the closest names, which
#: are the orchestrator's to check (campaign_multi_agent-20261216T140445Z, dhcp: the three closest were the MAC
#: addresses of other hosts).
WRITER_WORDS = (
    ("check each pattern with execute_sparql_query", "the orchestrator can have the reader check each pattern"),
    ("Query the node's IRI first", "Write no other node in its place: answer that the orchestrator must give the "
                                   "node's IRI, as the reader read it"),
    ("Query its IRI first", "Write no other object in its place: answer that the orchestrator must give its IRI, as "
                            "the reader read it"),
    ("execute_sparql_query", "the reader's queries"),
)


def worded(text: Any, words: tuple[tuple[str, str], ...]) -> Any:
    if not isinstance(text, str):
        return text
    for old, new in words:
        text = text.replace(old, new)
    return text


def for_orchestrator(text: Any) -> Any:
    return worded(text, ORCHESTRATOR_WORDS)


def for_writer(text: Any) -> Any:
    return worded(text, WRITER_WORDS)


def pending_lines(pending: list[dict[str, Any]]) -> list[str]:
    lines = [f"- {item['node']} {item['change']}: {', '.join(item['predicates'])}" for item in pending[:PENDING_SHOWN]]
    if len(pending) > PENDING_SHOWN:
        lines.append(f"- ... and {len(pending) - PENDING_SHOWN} more")
    return lines


def writer_note(kept: int, refused: int, pending: list[dict[str, Any]]) -> str:
    """What the system adds to the writer's answer: the writes kept and refused for the request, and the graph's changes
    not yet applied to the network, as the working copy holds them."""
    held = (f"Your graph holds {len(pending)} change(s) not yet applied to the network:\n" + "\n".join(
        pending_lines(pending)) if pending else "Your graph holds no change not yet applied to the network.")
    return (f"[Recorded by the system, not written by the writer: {kept} write(s) kept and {refused} refused for this "
            f"request. {held}]")


class OrchestratorGraphMessages(_full.GraphMessages):
    """KG_full_context's graph messages (the build before the first turn, the rebuild after an application), as the
    orchestrator reads them (`MultiAgentAdapterMixin.orchestrator_text`). No retrieval follows: the documents are
    retrieved for each request of the reader and the writer."""

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any]:
        return self._for_orchestrator(super().before_agent(state, runtime))

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self._for_orchestrator(super().before_model(state, runtime))

    def _for_orchestrator(self, update: dict[str, Any] | None) -> dict[str, Any] | None:
        if not update:
            return update
        return {**update, "messages": [
            message.model_copy(update={"content": self.adapter.orchestrator_text(message.content)})
            if isinstance(message.content, str) else message for message in update.get("messages") or []]}


# --- the configuration --------------------------------------------------------------------------

@dataclass(frozen=True)
class KGSparqlFullMultiAgentConfig(_full.KGSparqlFullConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_FULL_MULTIAGENT"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)
    #: How many model calls one request of the reader or the writer may make.
    delegate_max_turns: int = DELEGATE_MAX_TURNS

    @classmethod
    def from_env(cls) -> "KGSparqlFullMultiAgentConfig":
        return with_delegate_settings(super().from_env(), cls)


# --- the adapter --------------------------------------------------------------------------------

class MultiAgentAdapterMixin(DelegatingAdapterMixin):
    """What three agents change in a SPARQL subject's adapter: the orchestrator's tools, each agent's tools and the
    messages a request starts from, what the system notes of the writer's requests. Put before the adapter of the
    subject built on."""

    delegation_operations: ClassVar[dict[str, str]] = DELEGATION_TOOLS

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: The message of the last build of the graph, as its two agents read it.
        self.graph_state: str | None = None
        #: The update that undoes each kept write, by (round, edit): the writer reads them with its edits.
        self.edit_undo: dict[tuple[int, int], str] = {}

    # --- the graph the two agents read about

    def graph_message(self) -> str:
        message = super().graph_message()
        self.graph_state = message
        return message

    def rebuilt_message(self, nodes: list[dict[str, Any]], built: str) -> tuple[str, dict[str, Any]]:
        text, extra = super().rebuilt_message(nodes, built)
        self.graph_state = text
        return text, extra

    def graph_after_change(self, changes: list[dict[str, Any]]) -> tuple[str, bool]:
        message, rebuilt = super().graph_after_change(changes)
        if not rebuilt:
            self.graph_state = "\n\n".join(part for part in (self.graph_state, message) if part)
        elif self.rebuild_error is not None:
            self.graph_state = "\n\n".join(part for part in (self.graph_state, _full.NOT_RESTARTED) if part)
        return message, rebuilt

    def graph_state_message(self) -> str:
        """The first message of a request: the graph the store holds, and its changes not yet applied."""
        parts = [self.graph_state or "No knowledge graph was built for this episode: the store holds none."]
        work = self.working
        if work is not None and not work.sealed:
            if work.version:
                parts.append(f"The store holds this graph with the {work.version} write(s) the writer kept on it since "
                             "it was built.")
            pending = work.pending()
            parts.append("Its changes not yet applied to the network (pending), object by object:\n"
                         + "\n".join(pending_lines(pending)) if pending
                         else "It holds no change not yet applied to the network.")
        return "\n\n".join(parts)

    def writer_state_message(self) -> str:
        """The writer's first message: the graph's state, each write kept on it with the update that undoes it, and
        why no write is taken, when none is."""
        parts = [self.graph_state_message()]
        work = self.working
        if work is not None and work.history and not work.sealed:
            round_ = len(self.earlier_graphs)
            parts.append("The writes kept on this graph since it was built, in order, each with the update that undoes "
                         "it:\n" + "\n".join(
                             f"- edit {item['edit']}: {str(item.get('update') or '').strip()}\n"
                             f"  undone by: {self.edit_undo.get((round_, item['edit']), 'not recorded')}"
                             for item in work.history))
        refusal = self.write_refusal()
        if refusal:
            parts.append(f"No write is taken now: {refusal}")
        return "\n\n".join(parts)

    def write_refusal(self) -> str | None:
        """Why a write would be refused whatever it is, or None."""
        if self.working is not None and self.working.sealed:
            return self.sealed_refusal()[1]
        if self.applications and not self.applications_left():
            return (f"every application of this episode was made ({len(self.applications)}): a write would never "
                    "reach the network.")
        return None

    def _retrieve(self, request: str, searches: tuple[tuple[str, int, Any], ...], lead: str,
                  failed: str) -> tuple[str, dict[str, Any]]:
        """The documents of each search `(type, limit, forms)` closest to the request, sorted by score as sparql-llm
        sorts them and written by its `format_docs`, and what the record keeps of them."""
        started = time.monotonic()
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            docs = [doc for doc_type, limit, forms in searches
                    for doc in self.index.search([request], doc_type, limit, forms)]
            docs.sort(key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True)
            text = f"{lead}\n{format_docs(docs)}"
            record: dict[str, Any] = {"ok": True, "documents": _full.documents_record(docs, self.vocabulary)}
        except Exception as exc:  # noqa: BLE001 - the request goes on without them, and the agent reads why
            text = f"{failed}: {type(exc).__name__}: {exc}"[:600]
            record = {"ok": False, "documents": [], "error": f"{type(exc).__name__}: {exc}"[:400]}
        record["seconds"] = round(time.monotonic() - started, 3)
        return text, record

    def reader_context(self, request: str) -> tuple[list[BaseMessage], dict[str, Any]]:
        """The reader's messages: the graph the store holds, the query examples and class schemas closest to the
        request, the request."""
        documents, record = self._retrieve(request, ((_index.EXAMPLES, READER_EXAMPLES, self.first_turn_forms),
                                                     (_index.CLASSES, READER_CLASSES, None)),
                                           READER_DOCUMENTS, READER_NO_DOCUMENTS)
        return [HumanMessage(content=self.graph_state_message()), HumanMessage(content=documents),
                HumanMessage(content=f"{REQUEST_LEAD}\n\n{request}")], record

    def writer_context(self, request: str) -> tuple[list[BaseMessage], dict[str, Any]]:
        """The writer's messages: the graph it changes and its writes, the update examples and class schemas closest to
        the request with the list of every update example, the request. Here the update examples are given whole: the
        request names the change, where KG_sparql_full's intent did not (`updates_text`)."""
        documents, record = self._retrieve(request, ((_index.UPDATES, WRITER_UPDATES, None),
                                                     (_index.CLASSES, WRITER_CLASSES, None)),
                                           WRITER_DOCUMENTS, WRITER_NO_DOCUMENTS)
        documents += "\n\n" + _full.updates_text(self.update_catalog())
        return [HumanMessage(content=self.writer_state_message()), HumanMessage(content=documents),
                HumanMessage(content=f"{REQUEST_LEAD}\n\n{request}")], record

    # --- what the agents' tools answer

    def _write_graph(self, update: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The subject's write, answered for the writer: what to do next is to answer the orchestrator, and a refusal
        names no query tool. The update that undoes a kept write is kept for its next requests."""
        answer, details = super()._write_graph(update)
        if answer.get("ok"):
            self.edit_undo[(len(self.earlier_graphs), answer["edit"])] = str(answer.get("undo") or "")
            answer["next"] = WRITER_NEXT
        elif "error" in answer:
            answer["error"] = for_writer(answer["error"])
        return answer, details

    def _apply_call(self, dry_run: bool) -> str:
        return self.orchestrator_text(super()._apply_call(dry_run))

    def orchestrator_text(self, text: Any) -> Any:
        """What the orchestrator reads of a text written for a model that reads the graph itself: the first line of the
        graph's message (`graph_header`, whatever the time it says) said for it (`ORCHESTRATOR_HEADER`), and the tools
        named as it has them (`for_orchestrator`). The reader and the writer read that line as the subject wrote it:
        their prompts hold the `# Ontology` section it names."""
        if not isinstance(text, str):
            return text
        prefix, _, suffix = self.graph_header(_BUILT_SLOT).partition(_BUILT_SLOT)
        header = re.compile(re.escape(prefix) + r"(.*?)" + re.escape(suffix))
        return for_orchestrator(header.sub(lambda match: ORCHESTRATOR_HEADER.format(built=match.group(1)), text))

    # --- the tools

    def reader_tools(self) -> list[BaseTool]:
        offered = {item.name: item for item in self.sparql_tools()}
        return [offered[name] for name in READER_TOOLS]

    def writer_tools(self) -> list[BaseTool]:
        offered = {item.name: item for item in [*self.sparql_tools(), *self.graph_write_tools()]}
        return [offered[name] for name in WRITER_TOOLS]

    def delegation_tools(self) -> list[BaseTool]:
        adapter = self

        @tool(READ_TOOL, args_schema=ReadRequestArguments, description=adapter.descriptions[READ_TOOL])
        def read_knowledge_graph(request: str) -> str:
            return adapter._delegate(READER, request)

        @tool(WRITE_TOOL, args_schema=WriteRequestArguments, description=adapter.descriptions[WRITE_TOOL])
        def write_knowledge_graph(request: str) -> str:
            return adapter._delegate(WRITER, request)

        return [read_knowledge_graph, write_knowledge_graph]

    def tools(self) -> list[BaseTool]:
        """The orchestrator's: the two requests, then the subject's apply, validation and submission."""
        offered = {item.name: item for item in [*self.delegation_tools(), *super().tools()]}
        return [offered[name] for name in ORCHESTRATOR_TOOLS]

    def delegation_note(self, role: str, rows: list[int], details: dict[str, Any]) -> str | None:
        """Under the writer's answer, what the system records of its writes (`writer_note`): the writes kept and
        refused for the request, and the graph's changes not yet applied."""
        if role != WRITER:
            return None
        writes = [self.trace.operations[index] for index in rows
                  if self.trace.operations[index].get("operation") == "execute_sparql_update"]
        kept = sum(row.get("ok") is True for row in writes)
        pending = self.working.pending() if self.working is not None else []
        details["writes"] = {"kept": kept, "refused": len(writes) - kept, "pending": len(pending)}
        return writer_note(kept, len(writes) - kept, pending)

    # --- the record

    def graph_tool_access(self) -> dict[str, Any]:
        """The subject's, with each agent's tools: only the orchestrator applies, only the writer writes."""
        return {**super().graph_tool_access(), "agents": {role: list(tools) for role, tools in TOOL_SETS.items()},
                "delegation_tools": list(DELEGATION_TOOLS.values())}


class KGSparqlFullMultiAgentANIAdapter(MultiAgentAdapterMixin, _full.KGSparqlFullANIAdapter):
    """KG_sparql_full's adapter, its graph read and changed by two agents of the orchestrator's."""

    descriptions: ClassVar[dict[str, str]] = delegated_descriptions(_full.KGSparqlFullANIAdapter.descriptions)
    artifact_name: ClassVar[str] = "kg_sparql_full_multiagent"


# --- the agent ----------------------------------------------------------------------------------

class MultiAgentMixin(DelegatingAgentMixin):
    """What three agents change in a SPARQL subject's agent: the orchestrator's prompt and messages, the reader and
    the writer (`Delegate`), and a record that counts every agent's model calls (`DelegatingAgentMixin`). Put before
    the agent of the subject built on, with `config_class` and `base_subject_dir`."""

    #: The configuration read from the environment when none is given.
    config_class: ClassVar[type]
    agent_tool_sets: ClassVar[dict[str, tuple[str, ...]]] = TOOL_SETS

    def __init__(self, config: Any = None, ani: ContainerLabANI | None = None, *, model: Any | None = None,
                 agent_factory: Any = create_agent, graphdb: GraphDB | None = None, index: _index.Index | None = None,
                 role_models: dict[str, Any] | None = None) -> None:
        super().__init__(config or self.config_class.from_env(), ani, model=model, agent_factory=agent_factory,
                         graphdb=graphdb, index=index)
        self.setup_agents(role_models)

    def _tools(self, adapter: Any) -> list[Any]:
        self.make_delegates(adapter, {
            READER: DelegateSpec(tools=adapter.reader_tools, context=adapter.reader_context,
                                 last_turn=READER_LAST_TURN),
            WRITER: DelegateSpec(tools=adapter.writer_tools, context=adapter.writer_context,
                                 last_turn=WRITER_LAST_TURN),
        })
        return super()._tools(adapter)

    def _middleware(self, adapter: Any) -> list[Any]:
        return [OrchestratorGraphMessages(adapter), *LangChainAgentV2._middleware(self, adapter)]


class KGSparqlFullMultiAgent(MultiAgentMixin, _full.KGSparqlFullAgent):
    identity = "KG_sparql_full_multiagent"
    #: 1.0.0 (2026-12-16, Hugo): KG_sparql_full 4.0.0 with the repair's orchestration, the graph's reading and its
    #: writing handed to three agents: the orchestrator (the task, the requests, the applications, the validations,
    #: the submission), the reader (the three read tools) and the writer (the update examples, the schemas, the
    #: update), each with a prompt and messages of its own; every agent's model calls counted in the record.
    #: 1.1.0 (2026-12-17, Hugo): a write refused for a node the graph does not hold sends the writer back to the
    #: orchestrator, which gives the node's IRI as the reader read it (`WRITER_WORDS`), where it told the writer, which
    #: has no query tool, to query it; as full_baseline_multiagent 1.1.0's refusal of a target no node of the lab is
    #: named.
    #: 1.2.0 (2026-12-18, Hugo): KG_sparql_full 4.1.0's examples, made up and said to be: the reader's and the writer's
    #: retrieved documents (`READER_DOCUMENTS`, `WRITER_DOCUMENTS`), the writer's prompt, the reader's rule on them.
    version = "1.2.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlFullMultiAgentANIAdapter
    config_class = KGSparqlFullMultiAgentConfig
    base_subject_dir = Path(_full.__file__).resolve().parent
