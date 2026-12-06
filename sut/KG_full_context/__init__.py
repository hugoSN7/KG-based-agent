"""KG_full_context: `langchain_agent_v2` handed the lab's whole knowledge graph as JSON, with no read tool."""

from .agent import KGFullContextAgent, KGFullContextConfig

__all__ = ["KGFullContextAgent", "KGFullContextConfig"]
