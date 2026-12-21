#!/usr/bin/env python3
"""Expose KG_perfect_tools (KG_sparql_simple_multiagent with its reader always on a Qwen3.8-27B) through the
repository's A2A server.

Before it serves, the server checks that the reader's endpoint serves a Qwen3.8-27B (`reader_endpoint_problem`), then
checks the GraphDB repository and builds the retrieval's index as KG_sparql_simple_multiagent's does
(KG_sparql_full_multiagent's `serving.serve`). `--dry-run` does none of it. The reader's model and endpoint are read
from the environment only (`KG_PERFECT_TOOLS_READER_MODEL`, `_READER_API_BASE`, `_READER_API_KEY`,
`_READER_PROVIDERS`): a key on the command line would show in the run log and in `ps`.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
import sys

from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sut.KG_sparql_full_multiagent import serving  # noqa: E402
from sut.KG_perfect_tools.agent import KGPerfectTools, KGPerfectToolsConfig, reader_endpoint_problem  # noqa: E402
from sut.KG_perfect_tools.graphdb import DEFAULT_REPOSITORY, GraphDB  # noqa: E402

PORT = 8026


def parse_args():
    return serving.parse_args(
        "Run KG_perfect_tools (the knowledge graph in the simple ontology, in GraphDB, read in SPARQL by a reader on a "
        "Qwen3.8-27B and changed by a writer for an orchestrator, both on the run's model) over A2A", PORT,
        KGPerfectTools.identity, KGPerfectToolsConfig.ENV_PREFIX, DEFAULT_REPOSITORY)


def build_config(args) -> KGPerfectToolsConfig:
    """The shared multi-agent configuration (`serving.build_config`), with the reader's settings from the
    environment, which that function does not know of."""
    env = KGPerfectToolsConfig.from_env()
    return dataclasses.replace(serving.build_config(args, KGPerfectToolsConfig), reader_model=env.reader_model,
                               reader_api_base=env.reader_api_base, reader_api_key=env.reader_api_key,
                               reader_providers=env.reader_providers)


def main() -> None:
    args = parse_args()
    serving.load_env()
    config = build_config(args)
    if not config.dry_run:
        problem = reader_endpoint_problem(config)
        if problem:
            raise SystemExit(f"{KGPerfectTools.identity} cannot start: {problem}")
    url = args.card_url or f"http://{args.host}:{args.port}/"
    card = AgentCard(
        name="LangChain KG perfect tools",
        description=("The lab's knowledge graph in the simple ontology, loaded in GraphDB, read in SPARQL by a reader "
                     "agent on a Qwen3.8-27B and changed by a writer agent, each with sparql-llm's retrieval, for an "
                     "orchestrator agent that validates, applies the graph to the network and submits"),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=url)],
        version=KGPerfectTools.version,
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[AgentSkill(id="ani_network_repair", name="ANI Network Repair",
                           description="Inspect, repair and validate a network through ANI",
                           tags=["network", "repair", "langchain", "ani", "multi-agent"])],
    )
    serving.serve(KGPerfectTools, config, args, card, GraphDB)


if __name__ == "__main__":
    main()
