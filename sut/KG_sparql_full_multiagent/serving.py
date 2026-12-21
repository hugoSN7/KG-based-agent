"""What the two multi-agent SPARQL subjects' A2A servers share: their flags, the configuration they build from the
flags and the environment, and the start (the GraphDB repository checked, the retrieval's index built, then served).

The flags and the configuration are KG_sparql_full's server's (`sut/KG_sparql_full/a2a_server.py`), with
`--delegate-max-turns`. Each server writes its own agent card (`sut/common/tests/test_subject_identity.py` reads it).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import uvicorn

from sut.common import build_a2a_application, build_ani, optional_bool, resolve_endpoint
from sut.common.agent_config import parse_max_tokens
from sut.KG_sparql_full.index import Index

REPO_ROOT = Path(__file__).resolve().parents[2]


def parse_args(description: str, port: int, subject: str, prefix: str, repository: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=port)
    parser.add_argument("--card-url")
    parser.add_argument("--model")
    parser.add_argument("--api-base")
    parser.add_argument("--api-key")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=parse_max_tokens,
                        help="Maximum output tokens of a model call, for each of the three agents. 0, none or "
                             "unlimited sends no limit.")
    parser.add_argument("--max-context-chars", type=int)
    parser.add_argument("--artifact-directory")
    parser.add_argument("--max-execution-seconds", type=float)
    parser.add_argument("--recursion-limit", type=int)
    parser.add_argument(
        "--ani-call-limit", type=int, default=None,
        help="How many ANI calls this subject may make in one episode, the graph's reads before the "
             "first turn and after each application included; a call past the cap is refused, never dispatched.",
    )
    parser.add_argument(
        "--graph-call-limit", type=int, default=None,
        help="How many knowledge-graph tool calls the reader and the writer may make together in one episode.",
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
        "--prompt-variant", default=None,
        help="The orchestrator's system prompt: 'default' is the one this subject ships, any other name is a file "
             "under its prompts/ directory. The reader's and the writer's are prompts/agents/.",
    )
    parser.add_argument(
        "--enable-thinking", choices=["true", "false"], default=None,
        help="Ask the model family to think or not, for each of the three agents; omit to send nothing and run the "
             "model in the mode it serves by default.",
    )
    parser.add_argument(
        "--debug-trace", choices=["off", "summary", "full"], default=None,
        help="SUT-side audit trace level; omit to keep the environment's setting.",
    )
    parser.add_argument(
        "--delegate-max-turns", type=int, default=None,
        help=f"How many model calls one request of the reader or the writer may make; {prefix}_DELEGATE_MAX_TURNS "
             "is the fallback, then 20.",
    )
    # The GraphDB the graph is loaded into and queried in. {prefix}_GRAPHDB_URL and {prefix}_GRAPHDB_REPOSITORY are the
    # fallback, then http://localhost:7200 and the subject's own repository.
    parser.add_argument("--graphdb-url", default=None,
                        help="GraphDB the knowledge graph is loaded into and queried in.")
    parser.add_argument("--graphdb-repository", default=None,
                        help=f"GraphDB repository the knowledge graph is loaded into ({repository} by default); one "
                             f"per running {subject}.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--scenario-topology")
    parser.add_argument("--healthy-state")
    args = parser.parse_args()
    if bool(args.scenario_topology) != bool(args.healthy_state):
        parser.error("--scenario-topology and --healthy-state must be supplied together")
    return args


def load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
    except ImportError:
        pass


def build_config(args: argparse.Namespace, config_class: type) -> Any:
    """The command line first, then `{prefix}_*` in the environment (`config_class.from_env`), as KG_sparql_full's
    server builds its configuration."""
    env = config_class.from_env()
    api_base, api_key = resolve_endpoint(args.api_base, args.api_key, env)

    def flag(name: str) -> Any:
        value = getattr(args, name)
        return value if value is not None else getattr(env, name)

    return config_class(
        model=args.model or env.model,
        api_base=api_base,
        api_key=api_key,
        temperature=flag("temperature"),
        max_tokens=flag("max_tokens"),
        dry_run=args.dry_run or env.dry_run,
        self_execute=env.self_execute,
        enable_thinking=(optional_bool(args.enable_thinking) if args.enable_thinking is not None
                         else env.enable_thinking),
        # From the environment the launcher exports: without these three the reasoning condition a run file states is
        # dropped on the way to the model.
        thinking_style=env.thinking_style,
        thinking_directive=env.thinking_directive,
        thinking_effort=env.thinking_effort,
        debug_trace=flag("debug_trace"),
        trace_directory=env.trace_directory,
        provider_routing=env.provider_routing,
        prompt_variant=args.prompt_variant or env.prompt_variant,
        ani_call_limit=flag("ani_call_limit"),
        graph_call_limit=flag("graph_call_limit"),
        min_retry_tokens=flag("min_retry_tokens"),
        tool_result_chars=flag("tool_result_chars"),
        context_budget_chars=flag("context_budget_chars"),
        max_consecutive_rejections=flag("max_consecutive_rejections"),
        keep_recent_reads=env.keep_recent_reads,
        keep_recent_read_chars=env.keep_recent_read_chars,
        max_execution_seconds=flag("max_execution_seconds"),
        max_context_chars=flag("max_context_chars"),
        artifact_directory=args.artifact_directory or env.artifact_directory,
        recursion_limit=flag("recursion_limit"),
        tool_choice=env.tool_choice,
        graphdb_url=args.graphdb_url or env.graphdb_url,
        graphdb_repository=args.graphdb_repository or env.graphdb_repository,
        query_seconds=env.query_seconds,
        index_directory=env.index_directory,
        embedding_model=env.embedding_model,
        shacl=env.shacl,
        max_write_triples=env.max_write_triples,
        max_write_subjects=env.max_write_subjects,
        max_applications=env.max_applications,
        delegate_max_turns=max(1, flag("delegate_max_turns")),
    )


def serve(agent_class: type, config: Any, args: argparse.Namespace, card: Any, graphdb_class: type) -> None:
    """Check the repository and build the index (not in a dry run), then serve the subject over A2A."""
    prefix = config.ENV_PREFIX
    if not config.dry_run and not config.api_key:
        raise SystemExit(f"An API key is required. Set LLM_API_KEY (or {prefix}_API_KEY) in .env, pass --api-key, "
                         "or start with --dry-run.")
    try:
        ani = build_ani(args.scenario_topology, args.healthy_state, allow_unconfigured=config.dry_run)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    graphdb = graphdb_class(config.graphdb_url, config.graphdb_repository)
    index = Index(config.index_directory, config.embedding_model, vocabulary=agent_class.adapter_class.vocabulary)
    if not config.dry_run:
        problem = graphdb.repository_problem()
        if problem:
            raise SystemExit(f"{agent_class.identity} cannot start: {problem}")
        print(f"{agent_class.identity}: retrieval index {index.warm()}", flush=True)
    app = build_a2a_application(
        agent_class(config, ani, graphdb=graphdb, index=index),
        agent_card=card,
        source=agent_class.identity,
        runtime_metadata={"sut_version": agent_class.version, "configured_model": config.model},
    )
    uvicorn.run(app, host=args.host, port=args.port)
