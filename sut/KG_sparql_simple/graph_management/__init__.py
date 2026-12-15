"""KG_sparql_simple's writes: the rules of a change to the simple graph, and how it becomes device commands.

The graph the model edits is simpleV2's, and is the only one it reads, changes and is told about. The working copy
and its edits are KG_sparql_full's `WorkingGraph`, on that graph. What is here:

- `write_policy`: the rules of a write, in the simple ontology's terms;
- `translate`: the change as the compiler of the network reads it (baseV2), or why it cannot be carried;
- `wording`: what the compiler answers, in the simple ontology's terms.
"""
