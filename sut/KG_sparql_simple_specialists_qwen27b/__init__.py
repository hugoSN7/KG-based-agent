"""KG_sparql_simple_specialists_qwen27b: KG_sparql_simple_specialists with its five specialists always on a
Qwen3.8-27B, the orchestrator and the writer on the run's model."""

from __future__ import annotations

from typing import TYPE_CHECKING

__all__ = ["KGSparqlSimpleSpecialistsQwen27b", "KGSparqlSimpleSpecialistsQwen27bConfig"]

if TYPE_CHECKING:
    from .agent import KGSparqlSimpleSpecialistsQwen27b, KGSparqlSimpleSpecialistsQwen27bConfig


def __getattr__(name: str):
    # Lazy, as KG_sparql_simple_specialists': the package is importable without its LLM stack.
    if name in __all__:
        from . import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
