"""full_baseline_multiagent: full_baseline with the repair's orchestration, the network's reading and the writing of
its changes handed to three agents."""

from .agent import FullBaselineMultiAgent, FullBaselineMultiAgentConfig

__all__ = ["FullBaselineMultiAgent", "FullBaselineMultiAgentConfig"]
