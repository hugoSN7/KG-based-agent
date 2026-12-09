"""The verifications KG_sparql_full runs on what it reads and writes.

`syntaxical`: the syntactic verification of a SPARQL query before it runs on the graph (`check`), sparql-llm's
validation against the graph's schema included (`validate_sparql`).

`content`: what the graph's nodes say of a query once it ran: a label several nodes carry, written where the query
does not select the node (`shared_labels`).
"""
