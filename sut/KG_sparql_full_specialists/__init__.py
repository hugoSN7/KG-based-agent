"""KG_sparql_full_specialists: KG_sparql_full_multiagent with its one reader replaced by five specialists, each reading
one domain of baseV2."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["KGSparqlFullSpecialists", "KGSparqlFullSpecialistsConfig"]

if TYPE_CHECKING:
    from .agent import KGSparqlFullSpecialists, KGSparqlFullSpecialistsConfig


def __getattr__(name: str):
    # Lazy, as KG_sparql_full_multiagent's: importing `domains` does not pull the agent and its LLM stack in with it.
    if name in __all__:
        from . import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
