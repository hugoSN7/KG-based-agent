"""KG_sparql_simple_specialists: KG_sparql_simple_multiagent with its one reader replaced by five specialists, each
reading one domain of simpleV2."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["KGSparqlSimpleSpecialists", "KGSparqlSimpleSpecialistsConfig"]

if TYPE_CHECKING:
    from .agent import KGSparqlSimpleSpecialists, KGSparqlSimpleSpecialistsConfig


def __getattr__(name: str):
    # Lazy, as KG_sparql_simple_multiagent's: the package is importable without its LLM stack.
    if name in __all__:
        from . import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
