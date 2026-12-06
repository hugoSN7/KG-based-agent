# KGs in the simple ontology

Inputs of `tests/test_simple_lift.py`, written in the simple ontology of
NetworkManagementOntology (`data/ontology/simple/ontologySimple.ttl`, namespace
`…/network-management-simple#`).

| File | What it is |
|---|---|
| `campus-small.simple.ttl`, `campus-medium.simple.ttl`, `campus-large.simple.ttl` | The base KGs of `reports/campus-*-formal-verification/knowledge_graph/`, rewritten into the simple ontology. Lifting each must give its base KG back. |
| `example_valid.simple.ttl` | NetworkManagementOntology's `data/network/simple/example_valid.ttl` (commit ae0c12c), written by hand. It holds what the campus labs do not: a hook, per-layer admin status and MTU, a discard route, a destination NAT rule and an MLAG member. |

The campus files were produced in two steps:

1. ibn-agentic-ai-eval, `sut/step-back/KG_simple_context/simple.py` (commit fe4f215c41), base KG → the agent's JSON;
2. NetworkManagementOntology, `src/simple_json_to_ttl.py` (commit ae0c12c), JSON → Turtle.

To regenerate them, from the repository root (`EVAL` and `ONTO` are the two
checkouts, each with its own `.venv`; `OUT` is where the files go):

```bash
REPO=$PWD EVAL=$PWD/../ibn-agentic-ai-eval-main ONTO=$PWD/../NetworkManagementOntology
OUT=$REPO/formal-verification/tests/fixtures/simple
for lab in campus-small campus-medium campus-large; do
  (cd "$EVAL" && .venv/bin/python -c '
import importlib, json, sys
from pathlib import Path
graph = importlib.import_module("sut.step-back.KG_full_context.graph")
simple = importlib.import_module("sut.step-back.KG_simple_context.simple")
nodes, _ = graph.graph_nodes(Path(sys.argv[1]))
json.dump(simple.simplify(nodes).objects, open(sys.argv[2], "w"), indent=1)
' "$REPO/reports/$lab-formal-verification/knowledge_graph" "$OUT/$lab.json")
  (cd "$ONTO/src" && ../.venv/bin/python simple_json_to_ttl.py "$OUT/$lab.json" "$OUT/$lab.simple.ttl")
  rm "${OUT:?}/${lab:?}.json"
done
```

A regenerated file differs from the committed one in its blank-node labels only;
the two graphs are isomorphic (`rdflib.compare.isomorphic`).
