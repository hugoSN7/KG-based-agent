#!/usr/bin/env python3
"""Expose KG_sparql_simple_specialists_qwen27b (KG_sparql_simple_specialists with its five specialists always on a
Qwen3.8-27B) through the repository's A2A server.

Before it serves, the server checks that the specialists' endpoint serves a Qwen3.8-27B (KG_perfect_tools'
`reader_endpoint_problem`), then checks the GraphDB repository and builds the retrieval's index as
KG_sparql_simple_specialists' does (KG_sparql_full_multiagent's `serving.serve`). `--dry-run` does none of it. The
specialists' model and endpoint are read from the environment only
(`KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_MODEL`, `_READER_API_BASE`, `_READER_API_KEY`, `_READER_PROVIDERS`): a key
on the command line would show in the run log and in `ps`.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
import sys

from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sut.KG_perfect_tools.agent import reader_endpoint_problem  # noqa: E402
from sut.KG_sparql_full_multiagent import serving  # noqa: E402
from sut.KG_sparql_simple_specialists_qwen27b.agent import (KGSparqlSimpleSpecialistsQwen27b,  # noqa: E402
                                                            KGSparqlSimpleSpecialistsQwen27bConfig)
from sut.KG_sparql_simple_specialists_qwen27b.graphdb import DEFAULT_REPOSITORY, GraphDB  # noqa: E402

DEFAULT_PORT = 8036


def parse_args():
    return serving.parse_args(
        "Run KG_sparql_simple_specialists_qwen27b (the knowledge graph in the simple ontology, in GraphDB, read in "
        "SPARQL by five domain specialists on a Qwen3.8-27B and changed by a writer, for an orchestrator, both on the "
        "run's model) over A2A", DEFAULT_PORT, KGSparqlSimpleSpecialistsQwen27b.identity,
        KGSparqlSimpleSpecialistsQwen27bConfig.ENV_PREFIX, DEFAULT_REPOSITORY)


def build_config(args) -> KGSparqlSimpleSpecialistsQwen27bConfig:
    """The shared multi-agent configuration (`serving.build_config`), with the specialists' model settings from the
    environment, which that function does not know of."""
    env = KGSparqlSimpleSpecialistsQwen27bConfig.from_env()
    return dataclasses.replace(serving.build_config(args, KGSparqlSimpleSpecialistsQwen27bConfig),
                               reader_model=env.reader_model, reader_api_base=env.reader_api_base,
                               reader_api_key=env.reader_api_key, reader_providers=env.reader_providers)


def main() -> None:
    args = parse_args()
    serving.load_env()
    config = build_config(args)
    if not config.dry_run:
        problem = reader_endpoint_problem(config)
        if problem:
            raise SystemExit(f"{KGSparqlSimpleSpecialistsQwen27b.identity} cannot start: {problem}")
    url = args.card_url or f"http://{args.host}:{args.port}/"
    card = AgentCard(
        name="LangChain KG SPARQL simple specialists on Qwen3.8-27B",
        description=("The lab's knowledge graph in the simple ontology, loaded in GraphDB, read in SPARQL by five "
                     "specialists on a Qwen3.8-27B, one per domain of the ontology (interfaces, routing, filtering, "
                     "services, QoS), and changed by a writer agent, each with sparql-llm's retrieval, for an "
                     "orchestrator agent that chooses the specialist to ask, validates, applies the graph to the "
                     "network and submits"),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=url)],
        version=KGSparqlSimpleSpecialistsQwen27b.version,
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[AgentSkill(id="ani_network_repair", name="ANI Network Repair",
                           description="Inspect, repair and validate a network through ANI",
                           tags=["network", "repair", "langchain", "ani", "multi-agent", "specialists"])],
    )
    serving.serve(KGSparqlSimpleSpecialistsQwen27b, config, args, card, GraphDB)


if __name__ == "__main__":
    main()
