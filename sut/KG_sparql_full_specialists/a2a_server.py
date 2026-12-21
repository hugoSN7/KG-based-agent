#!/usr/bin/env python3
"""Expose KG_sparql_full_specialists (KG_sparql_full's graph in GraphDB, read by five domain specialists and changed by a
writer agent for an orchestrator agent) through the repository's A2A server.

Before it serves, the server checks the GraphDB repository the subject loads every graph into and builds the
retrieval's index if it is not built (KG_sparql_full_multiagent's `serving.serve`). `--dry-run` does neither.
"""
from __future__ import annotations

from pathlib import Path
import sys

from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sut.KG_sparql_full_multiagent import serving  # noqa: E402
from sut.KG_sparql_full_specialists.agent import (KGSparqlFullSpecialists,  # noqa: E402
                                                  KGSparqlFullSpecialistsConfig)
from sut.KG_sparql_full_specialists.graphdb import DEFAULT_REPOSITORY, GraphDB  # noqa: E402

DEFAULT_PORT = 8027


def parse_args():
    return serving.parse_args(
        "Run KG_sparql_full_specialists (the knowledge graph in GraphDB, read in SPARQL by five domain specialists "
        "and changed by a writer, for an orchestrator) over A2A", DEFAULT_PORT, KGSparqlFullSpecialists.identity,
        KGSparqlFullSpecialistsConfig.ENV_PREFIX, DEFAULT_REPOSITORY)


def main() -> None:
    args = parse_args()
    serving.load_env()
    config = serving.build_config(args, KGSparqlFullSpecialistsConfig)
    url = args.card_url or f"http://{args.host}:{args.port}/"
    card = AgentCard(
        name="LangChain KG SPARQL full specialists",
        description=("The lab's knowledge graph loaded in GraphDB, read in SPARQL by five specialists, one per domain "
                     "of the ontology (interfaces, routing, filtering, services, QoS), and changed by a writer agent, "
                     "each with sparql-llm's retrieval, for an orchestrator agent that chooses the specialist to ask, "
                     "validates, applies the graph to the network and submits"),
        supported_interfaces=[AgentInterface(protocol_binding="JSONRPC", protocol_version="1.0", url=url)],
        version=KGSparqlFullSpecialists.version,
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[AgentSkill(id="ani_network_repair", name="ANI Network Repair",
                           description="Inspect, repair and validate a network through ANI",
                           tags=["network", "repair", "langchain", "ani", "multi-agent", "specialists"])],
    )
    serving.serve(KGSparqlFullSpecialists, config, args, card, GraphDB)


if __name__ == "__main__":
    main()
