"""KG_perfect_tools: KG_sparql_simple_multiagent with its reader always on a Qwen3.8-27B, the orchestrator and the
writer on the run's model."""

from .agent import KGPerfectTools, KGPerfectToolsConfig

__all__ = ["KGPerfectTools", "KGPerfectToolsConfig"]
