#!/usr/bin/env python3
"""Expose KG_sparql_simple (the knowledge graph in the simple ontology, loaded in GraphDB, read and changed in SPARQL, with sparql-llm's retrieval) through the repository's A2A server.

Before it serves, the server checks the GraphDB repository the subject loads every graph into
(`graphdb.GraphDB.repository_problem`) and builds the retrieval's index if it is not built (`index.Index.warm`): a
missing repository stops it with the reason, rather than every episode failing on it. `--dry-run` does neither.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import uvicorn
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sut.common import build_a2a_application, build_ani, optional_bool, resolve_endpoint  # noqa: E402
from sut.common.agent_config import parse_max_tokens  # noqa: E402

import sut.KG_sparql_simple as _SUBJECT  # noqa: E402
KGSparqlSimpleAgent = _SUBJECT.KGSparqlSimpleAgent
KGSparqlSimpleConfig = _SUBJECT.KGSparqlSimpleConfig
from sut.KG_sparql_simple.graphdb import GraphDB  # noqa: E402
from sut.KG_sparql_full.index import Index  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run KG_sparql_simple (the knowledge graph in the simple ontology, loaded in GraphDB, read and changed in SPARQL) over A2A")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8022)
    parser.add_argument("--card-url")
    parser.add_argument("--model")
    parser.add_argument("--api-base")
    parser.add_argument("--api-key")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=parse_max_tokens,
                        help="Maximum output tokens of a model call. 0, none or unlimited sends no limit.")
    parser.add_argument("--max-context-chars", type=int)
    parser.add_argument("--artifact-directory")
    parser.add_argument("--max-execution-seconds", type=float)
    parser.add_argument("--recursion-limit", type=int)
    parser.add_argument(
        "--ani-call-limit", type=int, default=None,
        help="How many ANI calls this subject may make in one episode, the graph's reads before the "
             "first turn and after each write included; a call past the cap is refused, never dispatched.",
    )
    parser.add_argument(
        "--graph-call-limit", type=int, default=None,
        help="How many knowledge-graph tool calls this subject may make in one episode.",
    )
    parser.add_argument(
        "--min-retry-tokens", type=int, default=None,
        help="Smallest output reservation a provider context rejection may be retried "
             "with; omit to keep halving down to one token, which is the default.",
    )
    parser.add_argument(
        "--tool-result-chars", type=int, default=None,
        help="Cut one tool result to this many characters before the model sees it, "
             "spilling the whole result to --artifact-directory; omit to send results whole.",
    )
    parser.add_argument(
        "--context-budget-chars", type=int, default=None,
        help="Most the serialized transcript may be when the model is called; superseded "
             "reads are elided first and the episode ends by name if that is not enough. "
             "Omit for no bound, which is the default.",
    )
    parser.add_argument(
        "--max-consecutive-rejections", type=int, default=None,
        help="End the episode after this many completion claims in a row the gate refused; "
             "omit to keep refusing until the budget runs out, which is the default.",
    )
    parser.add_argument(
        "--prompt-variant",
        default=None,
        help="System prompt to run with: 'default' is the one this subject ships, "
             "any other name is a file under its prompts/ directory.",
    )
    parser.add_argument(
        "--enable-thinking", choices=["true", "false"], default=None,
        help="Ask the model family to think or not; omit to send nothing and run the "
             "model in the mode it serves by default.",
    )
    parser.add_argument(
        "--debug-trace", choices=["off", "summary", "full"], default=None,
        help="SUT-side audit trace level; omit to keep the environment's setting.",
    )
    # Used here, where the other subjects accept and ignore them: the GraphDB the graph is
    # loaded into and queried in. KG_SPARQL_SIMPLE_GRAPHDB_URL and KG_SPARQL_SIMPLE_GRAPHDB_REPOSITORY
    # are the fallback, then http://localhost:7200 and network-kg-sparql-simple.
    parser.add_argument("--graphdb-url", default=None,
                        help="GraphDB the knowledge graph is loaded into and queried in.")
    parser.add_argument("--graphdb-repository", default=None,
                        help="GraphDB repository the knowledge graph is loaded into; one per running KG_sparql_simple.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--scenario-topology")
    parser.add_argument("--healthy-state")
    args = parser.parse_args()
    if bool(args.scenario_topology) != bool(args.healthy_state):
        parser.error("--scenario-topology and --healthy-state must be supplied together")
    return args


def main() -> None:
    args = parse_args()
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
    except ImportError:
        pass

    env_config = KGSparqlSimpleConfig.from_env()
    api_base, api_key = resolve_endpoint(args.api_base, args.api_key, env_config)
    config = KGSparqlSimpleConfig(
        model=args.model or env_config.model,
        api_base=api_base,
        api_key=api_key,
        temperature=args.temperature if args.temperature is not None else env_config.temperature,
        max_tokens=args.max_tokens if args.max_tokens is not None else env_config.max_tokens,
        dry_run=args.dry_run or env_config.dry_run,
        self_execute=env_config.self_execute,
        # The command line wins and KG_SPARQL_SIMPLE_ENABLE_THINKING is the fallback, as in
        # langchain_agent_v2's server.
        enable_thinking=(optional_bool(args.enable_thinking) if args.enable_thinking is not None
                         else env_config.enable_thinking),
        # Read from the environment the launcher exports: without these three the
        # reasoning condition a run file states is dropped on the way to the model.
        thinking_style=env_config.thinking_style,
        thinking_directive=env_config.thinking_directive,
        thinking_effort=env_config.thinking_effort,
        debug_trace=args.debug_trace if args.debug_trace is not None else env_config.debug_trace,
        # From the environment only (the launcher exports IBN_SUT_TRACE_DIRECTORY).
        trace_directory=env_config.trace_directory,
        provider_routing=env_config.provider_routing,
        prompt_variant=args.prompt_variant or env_config.prompt_variant,
        ani_call_limit=(args.ani_call_limit if args.ani_call_limit is not None
                        else env_config.ani_call_limit),
        graph_call_limit=(args.graph_call_limit if args.graph_call_limit is not None
                          else env_config.graph_call_limit),
        min_retry_tokens=(args.min_retry_tokens if args.min_retry_tokens is not None
                          else env_config.min_retry_tokens),
        tool_result_chars=(args.tool_result_chars if args.tool_result_chars is not None
                           else env_config.tool_result_chars),
        context_budget_chars=(args.context_budget_chars if args.context_budget_chars is not None
                              else env_config.context_budget_chars),
        max_consecutive_rejections=(args.max_consecutive_rejections
                                    if args.max_consecutive_rejections is not None
                                    else env_config.max_consecutive_rejections),
        # From the environment only (IBN_SUT_KEEP_RECENT_READS, IBN_SUT_KEEP_RECENT_READ_CHARS
        # or KG_SPARQL_SIMPLE_*); the subject's config gives the default.
        keep_recent_reads=env_config.keep_recent_reads,
        keep_recent_read_chars=env_config.keep_recent_read_chars,
        max_execution_seconds=args.max_execution_seconds if args.max_execution_seconds is not None else env_config.max_execution_seconds,
        max_context_chars=args.max_context_chars if args.max_context_chars is not None else env_config.max_context_chars,
        artifact_directory=args.artifact_directory or env_config.artifact_directory,
        recursion_limit=args.recursion_limit if args.recursion_limit is not None else env_config.recursion_limit,
        # From the environment only (KG_SPARQL_SIMPLE_TOOL_CHOICE): there is no flag.
        tool_choice=env_config.tool_choice,
        graphdb_url=args.graphdb_url or env_config.graphdb_url,
        graphdb_repository=args.graphdb_repository or env_config.graphdb_repository,
        # From the environment only (KG_SPARQL_SIMPLE_QUERY_SECONDS, _INDEX_DIRECTORY, _EMBEDDING_MODEL).
        query_seconds=env_config.query_seconds,
        index_directory=env_config.index_directory,
        embedding_model=env_config.embedding_model,
        # From the environment only (KG_SPARQL_SIMPLE_SHACL, _MAX_WRITE_TRIPLES, _MAX_WRITE_SUBJECTS,
        # _MAX_APPLICATIONS): the checks of the graph's writes, and how many transactions its applications send.
        shacl=env_config.shacl,
        max_write_triples=env_config.max_write_triples,
        max_write_subjects=env_config.max_write_subjects,
        max_applications=env_config.max_applications,
    )
    url = args.card_url or f"http://{args.host}:{args.port}/"
    if not config.dry_run and not config.api_key:
        raise SystemExit(
            "An API key is required. Set LLM_API_KEY (or KG_SPARQL_SIMPLE_API_KEY) "
            "in .env, pass --api-key, or start with --dry-run."
        )

    card = AgentCard(
        name="LangChain KG SPARQL simple",
        description="The lab's knowledge graph in the simple ontology, loaded in GraphDB, read and changed in SPARQL, with sparql-llm's retrieval of query examples and class schemas",
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=url)],
        version=KGSparqlSimpleAgent.version,
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[AgentSkill(id="ani_network_repair", name="ANI Network Repair", description="Inspect, repair and validate a network through ANI", tags=["network", "repair", "langchain", "ani"])],
    )
    try:
        ani = build_ani(args.scenario_topology, args.healthy_state,
                        allow_unconfigured=config.dry_run)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    graphdb = GraphDB(config.graphdb_url, config.graphdb_repository)
    index = Index(config.index_directory, config.embedding_model,
                  vocabulary=KGSparqlSimpleAgent.adapter_class.vocabulary)
    if not config.dry_run:
        problem = graphdb.repository_problem()
        if problem:
            raise SystemExit(f"KG_sparql_simple cannot start: {problem}")
        print(f"KG_sparql_simple: retrieval index {index.warm()}", flush=True)
    app = build_a2a_application(
        KGSparqlSimpleAgent(config, ani, graphdb=graphdb, index=index),
        agent_card=card,
        source=KGSparqlSimpleAgent.identity,
        runtime_metadata={
            "sut_version": KGSparqlSimpleAgent.version,
            "configured_model": config.model,
        },
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
