"""KG_sparql_full: the lab's knowledge graph loaded in GraphDB and read in SPARQL, with sparql-llm's retrieval and validation."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["KGSparqlFullAgent", "KGSparqlFullConfig"]

if TYPE_CHECKING:
    from .agent import KGSparqlFullAgent, KGSparqlFullConfig


def __getattr__(name: str):
    # Lazy, so that importing a subpackage (the kg2network compiler, the structural
    # checks) does not pull the agent and its LLM stack in with it.
    if name in __all__:
        from . import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
