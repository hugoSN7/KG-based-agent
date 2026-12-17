"""KG_sparql_full_multiagent: KG_sparql_full with the repair's orchestration, the graph's reading and its writing
handed to three agents."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["KGSparqlFullMultiAgent", "KGSparqlFullMultiAgentConfig"]

if TYPE_CHECKING:
    from .agent import KGSparqlFullMultiAgent, KGSparqlFullMultiAgentConfig


def __getattr__(name: str):
    # Lazy, as KG_sparql_full's: importing `delegation` does not pull the agent and its LLM stack in with it.
    if name in __all__:
        from . import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
