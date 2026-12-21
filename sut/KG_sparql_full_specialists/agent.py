"""KG_sparql_full_specialists: KG_sparql_full_multiagent with its one reader replaced by five specialists, each reading
one domain of baseV2 (`domains.py`): interfaces and switching (L1, L2), IP and routing (L3), filtering and NAT (L4),
network services, QoS.

- The **orchestrator** chooses which specialist to ask: its tools are `read_interfaces`, `read_routing`,
  `read_filtering`, `read_services` and `read_qos`, each the request of one specialist, then KG_sparql_full_multiagent's
  `write_knowledge_graph`, `apply_graph_to_network`, `execute_validation` and `submit_result`. Its prompt is
  KG_sparql_full_multiagent's, its section on the reader written for the five specialists (`{DOMAIN_SPECIALISTS}`).
- Each **specialist** answers one request at a time with the reader's three read tools (`search_sparql_examples`,
  `search_sparql_classes`, `execute_sparql_query`), over the whole graph. What sets it apart is what it is told and
  handed: its domain (`prompts/agents/domains/<domain>.txt`), the part of the ontology its domain reads in place of the
  whole `# Ontology` section (`domains.full_section`), the other specialists and their domains, and, before each
  request, the query examples and class schemas of its domain only (`domains.Partition.keep`). Its answer lists every
  configuration value its domain gives each object the request is about, not only those the request names. All five
  share one prompt, `prompts/agents/specialist.txt`.
- The **writer** is KG_sparql_full_multiagent's: its prompt, tools, messages and the system's note under its answer.

The graph's build, its load in GraphDB, the checks of each query and each write, the working copy, the applications and
the record are KG_sparql_full_multiagent's (`MultiAgentAdapterMixin`, `MultiAgentMixin`), and through it
KG_sparql_full's. What five specialists change lives in two mixins (`SpecialistsAdapterMixin`, `SpecialistsMixin`),
which KG_sparql_simple_specialists applies to KG_sparql_simple_multiagent with simpleV2's split.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import BaseTool, tool

from sut.common.langchain.delegation import (ORCHESTRATOR, REQUEST_LEAD, WRITER, DelegateSpec, load_agent_prompt,
                                             with_delegate_settings)
from sut.KG_sparql_full import agent as _full
from sut.KG_sparql_full import index as _index
from sut.KG_sparql_full.sparql_llm.formatting import format_docs
from sut.KG_sparql_full_multiagent import agent as _multi

from . import domains as _domains
from .graphdb import DEFAULT_REPOSITORY

DOMAINS = _domains.DOMAINS
READ_TOOLS = _domains.READ_TOOLS
WRITE_TOOL, APPLY_TOOL = _multi.WRITE_TOOL, _multi.APPLY_TOOL
#: The orchestrator's tool for each agent it hands a request to.
DELEGATION_TOOLS = {**READ_TOOLS, WRITER: WRITE_TOOL}
#: Each agent's tools, in the order it is handed them: the orchestrator's, each specialist's (the reader's three), the
#: writer's. The record lists the agents in this order.
ORCHESTRATOR_TOOLS = (*READ_TOOLS.values(), WRITE_TOOL, APPLY_TOOL, "execute_validation", "submit_result")
SPECIALIST_TOOLS = _multi.READER_TOOLS
TOOL_SETS = {ORCHESTRATOR: ORCHESTRATOR_TOOLS, **{domain: SPECIALIST_TOOLS for domain in DOMAINS},
             WRITER: _multi.WRITER_TOOLS}
#: What a specialist's request retrieves: as many as the reader's (KG_sparql_full_multiagent), among its domain's.
SPECIALIST_EXAMPLES, SPECIALIST_CLASSES = _multi.READER_EXAMPLES, _multi.READER_CLASSES
#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_full's documents.
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"
#: The specialists' one prompt, and each domain's paragraph, under `prompts/agents/`.
SPECIALIST_PROMPT = "specialist"
DOMAINS_DIRECTORY = "domains"
#: The tokens of the prompts this subject fills: the orchestrator's list of its specialists; a specialist's domain,
#: its tool, the other specialists and the part of the ontology it reads.
SPECIALISTS_TOKEN = "{DOMAIN_SPECIALISTS}"
DOMAIN_TOKEN, TOOL_TOKEN, OTHERS_TOKEN, ONTOLOGY_TOKEN = (
    "{DOMAIN_SCOPE}", "{DOMAIN_TOOL}", "{OTHER_SPECIALISTS}", "{DOMAIN_ONTOLOGY}")
SPECIALIST_LAST_TURN = _multi.READER_LAST_TURN
SPECIALIST_DOCUMENTS = ("Documents retrieved for this request among those of your domain (query examples, with the "
                        "question each answers and its query, their names and values are made up, none of them this "
                        "network's, and classes schemas in ShEx) that will help you query the graph:")
SPECIALIST_NO_DOCUMENTS = ("No query examples or classes schemas of your domain could be retrieved for this request "
                           "(search_sparql_examples and search_sparql_classes may still answer, over every domain)")

#: What the orchestrator reads of the graph's messages and of an apply's answer, where KG_sparql_full_multiagent's has
#: it read the graph through its one reader (`_multi.ORCHESTRATOR_WORDS`).
ORCHESTRATOR_WORDS = (
    ("read it with execute_sparql_query", "have it read by your specialists (" + ", ".join(READ_TOOLS.values()) + ")"),
    ("Every query reads this graph from now on.", "Your specialists read this graph from now on."),
    ("a query may miss facts", "a specialist may miss facts"),
    ("execute_sparql_update", WRITE_TOOL),
    ("execute_sparql_query", "your specialists"),
)
ORCHESTRATOR_HEADER = ("The knowledge graph of the lab, {built} from the configuration and state of its devices read "
                       "through the ANI, is loaded in a store you do not read yourself: your specialists read it for "
                       "you, each within its domain (" + ", ".join(READ_TOOLS.values()) + "), and the writer changes "
                       "it (" + WRITE_TOOL + ").")
#: The writer's refusals, where KG_sparql_full_multiagent's send it back for the node's IRI "as the reader read it".
WRITER_WORDS = (("as the reader read it", "as a specialist read it"),
                ("have the reader check", "have a specialist check"))


def specialist_description(domain: str, scope: str) -> str:
    """The orchestrator's tool that asks the specialist of `domain`, whose paragraph is `scope`."""
    return (f"Ask the {domain} specialist a question about the lab's knowledge graph, in natural language. It reads "
            f"one domain of the graph. {scope} It queries the graph in SPARQL (the graph built before your first turn, "
            "or rebuilt after your last application, with the changes the writer kept on it since) and answers in "
            "natural language: the objects of its domain it found, by their device, their name and their id in the "
            "graph, with every value its domain gives them, and what it looked for and did not find. A question "
            "outside its domain is answered with the specialist to ask. It never changes the graph. It does not "
            "remember your earlier requests: make each one whole, naming the devices, interfaces, addresses or other "
            "objects it is about.")


def specialists_descriptions(base: dict[str, str], scopes: dict[str, str]) -> dict[str, str]:
    """KG_sparql_full_multiagent's descriptions (`base`, from `_multi.delegated_descriptions`) as the five specialists
    and the orchestrator read them: one read tool per domain in place of `read_knowledge_graph`, and the writer's and
    the apply's descriptions naming the specialists where they named the reader."""
    descriptions = {name: text for name, text in base.items() if name != _multi.READ_TOOL}
    descriptions[WRITE_TOOL] = _multi._replaced(
        _multi._replaced(base[WRITE_TOOL], "as the reader gave it", "as a specialist gave it"),
        "the ids and the current values the reader found", "the ids and the current values your specialists found")
    descriptions[APPLY_TOOL] = _multi._replaced(
        base[APPLY_TOOL], f"find why in the rebuilt graph ({_multi.READ_TOOL})",
        "find why in the rebuilt graph (your specialists)")
    for domain in DOMAINS:
        descriptions[READ_TOOLS[domain]] = specialist_description(domain, scopes[domain])
    return descriptions


def load_scope(subject_dir: Path, domain: str) -> str:
    """The paragraph that says what `domain` holds: `prompts/agents/domains/<domain>.txt`."""
    path = Path(subject_dir) / "prompts" / "agents" / DOMAINS_DIRECTORY / f"{domain}.txt"
    text = " ".join(path.read_text(encoding="utf-8").split()) if path.is_file() else ""
    if not text:
        raise ValueError(f"this subject ships no paragraph for its {domain} specialist: {path}")
    return text


def specialists_list(scopes: dict[str, str], but: str | None = None) -> str:
    """One line per specialist (but `but`): its tool and what its domain holds."""
    return "\n".join(f"- `{READ_TOOLS[domain]}(request)`: {scopes[domain]}" for domain in DOMAINS if domain != but)


def specialist_prompt(template: str, domain: str, scopes: dict[str, str], ontology: str) -> str:
    """The specialists' one prompt, filled for `domain`."""
    filled = (template.replace(DOMAIN_TOKEN, scopes[domain]).replace(TOOL_TOKEN, READ_TOOLS[domain])
              .replace(OTHERS_TOKEN, specialists_list(scopes, but=domain)).replace(ONTOLOGY_TOKEN, ontology))
    for token in (DOMAIN_TOKEN, TOOL_TOKEN, OTHERS_TOKEN, ONTOLOGY_TOKEN):
        if token in template and token in filled:
            raise ValueError(f"the specialist's prompt still holds {token}")
    return filled


# --- the configuration --------------------------------------------------------------------------

@dataclass(frozen=True)
class KGSparqlFullSpecialistsConfig(_full.KGSparqlFullConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_FULL_SPECIALISTS"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)
    #: How many model calls one request of a specialist or the writer may make.
    delegate_max_turns: int = _multi.DELEGATE_MAX_TURNS

    @classmethod
    def from_env(cls) -> "KGSparqlFullSpecialistsConfig":
        return with_delegate_settings(super().from_env(), cls)


# --- the adapter --------------------------------------------------------------------------------

class SpecialistsAdapterMixin(_multi.MultiAgentAdapterMixin):
    """What five specialists change in a multi-agent SPARQL subject's adapter: one read tool per domain for the
    orchestrator, each specialist's messages and retrieval, the words the orchestrator and the writer read. Put before
    the adapter of the multi-agent subject built on, with `partition`."""

    delegation_operations: ClassVar[dict[str, str]] = DELEGATION_TOOLS
    #: The ontology's split into the five domains.
    partition: ClassVar[_domains.Partition]

    def specialist_context(self, domain: str) -> Any:
        """The messages a request of the specialist of `domain` starts from: the graph the store holds, the query
        examples and class schemas of its domain closest to the request, the request (the reader's, `reader_context`,
        its retrieval kept to the domain)."""

        def context(request: str) -> tuple[list[BaseMessage], dict[str, Any]]:
            documents, record = self._retrieve_kept(request, domain)
            return [HumanMessage(content=self.graph_state_message()), HumanMessage(content=documents),
                    HumanMessage(content=f"{REQUEST_LEAD}\n\n{request}")], record

        return context

    def _retrieve_kept(self, request: str, domain: str) -> tuple[str, dict[str, Any]]:
        """The query examples and class schemas of `domain` closest to the request, as `_retrieve` writes and records
        them, with the domain the record keeps."""
        started = time.monotonic()
        keep = self.partition.keep(domain)
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            docs = [*self.index.search([request], _index.EXAMPLES, SPECIALIST_EXAMPLES, self.first_turn_forms, keep),
                    *self.index.search([request], _index.CLASSES, SPECIALIST_CLASSES, None, keep)]
            docs.sort(key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True)
            text = f"{SPECIALIST_DOCUMENTS}\n{format_docs(docs)}"
            record: dict[str, Any] = {"ok": True, "documents": _full.documents_record(docs, self.vocabulary)}
        except Exception as exc:  # noqa: BLE001 - the request goes on without them, and the specialist reads why
            text = f"{SPECIALIST_NO_DOCUMENTS}: {type(exc).__name__}: {exc}"[:600]
            record = {"ok": False, "documents": [], "error": f"{type(exc).__name__}: {exc}"[:400]}
        record["domain"] = domain
        record["seconds"] = round(time.monotonic() - started, 3)
        return text, record

    # --- what the orchestrator and the writer read

    def agent_name(self, role: str) -> str:
        return f"{role} specialist" if role in DOMAINS else super().agent_name(role)

    def orchestrator_text(self, text: Any) -> Any:
        """KG_sparql_full_multiagent's, the graph read by the specialists: the header of the graph's message
        (`ORCHESTRATOR_HEADER`) and the tools named as the orchestrator has them (`ORCHESTRATOR_WORDS`)."""
        if not isinstance(text, str):
            return text
        prefix, _, suffix = self.graph_header(_multi._BUILT_SLOT).partition(_multi._BUILT_SLOT)
        header = re.compile(re.escape(prefix) + r"(.*?)" + re.escape(suffix))
        text = header.sub(lambda match: ORCHESTRATOR_HEADER.format(built=match.group(1)), text)
        return _multi.worded(text, ORCHESTRATOR_WORDS)

    def _write_graph(self, update: str) -> tuple[dict[str, Any], dict[str, Any]]:
        answer, details = super()._write_graph(update)
        if not answer.get("ok") and "error" in answer:
            answer["error"] = _multi.worded(answer["error"], WRITER_WORDS)
        return answer, details

    # --- the tools

    def specialist_tools(self) -> list[BaseTool]:
        return self.reader_tools()

    def delegation_tools(self) -> list[BaseTool]:
        adapter = self

        def read_tool(domain: str) -> BaseTool:
            name = READ_TOOLS[domain]

            @tool(name, args_schema=_multi.ReadRequestArguments, description=adapter.descriptions[name])
            def read_domain(request: str) -> str:
                return adapter._delegate(domain, request)

            return read_domain

        @tool(WRITE_TOOL, args_schema=_multi.WriteRequestArguments, description=adapter.descriptions[WRITE_TOOL])
        def write_knowledge_graph(request: str) -> str:
            return adapter._delegate(WRITER, request)

        return [*(read_tool(domain) for domain in DOMAINS), write_knowledge_graph]

    def tools(self) -> list[BaseTool]:
        """The orchestrator's: the five specialists' requests and the writer's, then the apply, the validation and the
        submission."""
        offered = {item.name: item for item in [*self.delegation_tools(), *super(_multi.MultiAgentAdapterMixin,
                                                                                self).tools()]}
        return [offered[name] for name in ORCHESTRATOR_TOOLS]

    # --- the record

    def graph_tool_access(self) -> dict[str, Any]:
        return {**super().graph_tool_access(), "agents": {role: list(tools) for role, tools in TOOL_SETS.items()},
                "delegation_tools": list(DELEGATION_TOOLS.values()),
                "domains": {domain: {"tool": READ_TOOLS[domain], "partition": self.partition.name,
                                     "classes": sorted(self.partition.domain_classes[domain])}
                            for domain in DOMAINS}}


def _scopes(subject_dir: Path) -> dict[str, str]:
    return {domain: load_scope(subject_dir, domain) for domain in DOMAINS}


SUBJECT_DIR = Path(__file__).resolve().parent


class KGSparqlFullSpecialistsANIAdapter(SpecialistsAdapterMixin, _multi.KGSparqlFullMultiAgentANIAdapter):
    """KG_sparql_full_multiagent's adapter, its graph read by five specialists of the orchestrator's."""

    descriptions: ClassVar[dict[str, str]] = specialists_descriptions(
        _multi.KGSparqlFullMultiAgentANIAdapter.descriptions, _scopes(SUBJECT_DIR))
    artifact_name: ClassVar[str] = "kg_sparql_full_specialists"
    partition: ClassVar[_domains.Partition] = _domains.full_partition()


# --- the agent ----------------------------------------------------------------------------------

class SpecialistsMixin(_multi.MultiAgentMixin):
    """What five specialists change in a multi-agent SPARQL subject's agent: the orchestrator's list of them, each
    specialist's prompt (the one template, filled for its domain), and a delegate per domain. Put before the agent of
    the multi-agent subject built on, with `adapter_class` (whose `partition` writes each domain's ontology)."""

    agent_tool_sets: ClassVar[dict[str, tuple[str, ...]]] = TOOL_SETS

    def setup_agents(self, role_models: dict[str, Any] | None) -> None:
        self.scopes = _scopes(self.subject_dir)
        super().setup_agents(role_models)
        if SPECIALISTS_TOKEN not in self.system_prompt:
            raise ValueError(f"the orchestrator's prompt has no {SPECIALISTS_TOKEN}: it would not know its specialists")
        self.system_prompt = self.system_prompt.replace(SPECIALISTS_TOKEN, specialists_list(self.scopes))

    def agent_prompt_text(self, role: str) -> str:
        if role not in DOMAINS:
            return super().agent_prompt_text(role)
        return specialist_prompt(load_agent_prompt(self.subject_dir, SPECIALIST_PROMPT), role, self.scopes,
                                 self.adapter_class.partition.ontology_section(role))

    def _tools(self, adapter: Any) -> list[Any]:
        # The specialists and the writer first: the multi-agent subject's `make_delegates` then finds them made.
        self.make_delegates(adapter, {
            **{domain: DelegateSpec(tools=adapter.specialist_tools, context=adapter.specialist_context(domain),
                                    last_turn=SPECIALIST_LAST_TURN) for domain in DOMAINS},
            WRITER: DelegateSpec(tools=adapter.writer_tools, context=adapter.writer_context,
                                 last_turn=_multi.WRITER_LAST_TURN),
        })
        return super()._tools(adapter)


class KGSparqlFullSpecialists(SpecialistsMixin, _multi.KGSparqlFullMultiAgent):
    identity = "KG_sparql_full_specialists"
    #: 1.0.0 (2026-12-21, Hugo): KG_sparql_full_multiagent 1.2.0 with its one reader replaced by five specialists, each
    #: reading one domain of baseV2 (interfaces, routing, filtering, services, qos): the orchestrator chooses which to
    #: ask (one read tool per domain); each specialist has the reader's tools, its domain's part of the ontology, the
    #: query examples and class schemas of its domain, and answers every value its domain gives the objects asked
    #: about. The writer is KG_sparql_full_multiagent's.
    version = "1.0.0"
    subject_dir = SUBJECT_DIR
    adapter_class = KGSparqlFullSpecialistsANIAdapter
    config_class = KGSparqlFullSpecialistsConfig
