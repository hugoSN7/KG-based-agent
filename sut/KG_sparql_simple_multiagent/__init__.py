"""KG_sparql_simple_multiagent: KG_sparql_simple with the repair's orchestration, the graph's reading and its writing
handed to three agents."""

from .agent import KGSparqlSimpleMultiAgent, KGSparqlSimpleMultiAgentConfig

__all__ = ["KGSparqlSimpleMultiAgent", "KGSparqlSimpleMultiAgentConfig"]
