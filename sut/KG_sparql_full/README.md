# KG_sparql_full

[KG_full_context](../KG_full_context/) with its knowledge graph loaded into GraphDB and read in SPARQL, instead of
handed whole as JSON. The SPARQL side comes from [sparql-llm](https://github.com/sib-swiss/sparql-llm) (SIB, MIT
licence): its retrieval of query examples and class schemas, its check of a query against a VoID description, and
its three MCP tools, written here as tools of the agent. `KGSparqlFullAgent` ([agent.py](agent.py)) is a subclass of
`KGFullContextAgent`, so a defect fixed there is fixed here.
[KG_sparql_simple](../KG_sparql_simple/) is this subject with the graph written in KG_simple_context's ontology.

| KG_full_context | here |
|---|---|
| the graph's nodes as JSON in the first message: about 90,000 characters on campus_small | a short header (build, repository, counts, prefix, device names), and the graph in GraphDB |
| no read tool | `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`, before the same 5 tools |
| — | before the first turn, the examples and class schemas closest to the task, in a message of their own |

The rest is KG_full_context's:
- the evidence, the pipeline and its stages (`graph.build_graph`, learned tables primed first);
- the rebuild after each write that applied a change (`GraphMessages`), each rebuild loaded into GraphDB in place of
  the graph before;
- the lines on the nodes the graph does not describe;
- the 5 tools (`update_object`, `execute_validation`, the file tools, `submit_result`), with their argument schemas.

## An episode

1. **Build, then load.** The graph is built as KG_full_context builds it, then loaded
   ([graphdb.py](graphdb.py), `GraphDB.load`): the repository emptied (`DELETE /statements`), each Turtle file of
   the build sent (`POST /statements`, `text/turtle`), and its size checked against the triples of the Turtle
   (2,563 on campus_small's healthy graph). The load counts in the episode's budget, as the build does. Its result is
   in `execution.knowledge_graph_before_first_turn.graphdb`, whose `seconds` count the build and the load
   (`build_seconds` the build alone).
2. **Retrieve.** sparql-llm's `retrieve` node, without its `extract_user_question` step, which would cost one more
   model call. The searches are the task's intent and each success criterion's text, as the model reads them
   (`public_task_for_model`). Each search finds its 10 closest examples (5 past 3 criteria, as sparql-llm halves
   them past 3 steps) and its 5 closest class schemas; what several find is kept once, all sorted by score and
   formatted by sparql-llm's `format_docs`. On a task of 2 criteria, that was 30 documents, 15,219 characters. They are the message `retrieved_docs`, after the graph's. A
   rebuild never replaces it: the examples and the schema do not depend on the network's state. What was searched
   and found is in `execution.retrieval_before_first_turn`.
3. **Query.** `execute_sparql_query` checks the query first, in process, with sparql-llm's `validate_sparql`:
   - a missing prefix is declared, and the query run is given back (`query_run`);
   - a syntax error, an update (`INSERT`, `DELETE`, `LOAD`, `CLEAR`…) and a `SERVICE` are refused before GraphDB;
   - a class or predicate the schema does not hold is a warning (`schema_warnings`), and the query still runs.

   It then runs on GraphDB without inference (`infer=false`, and the repository's ruleset is `empty`), within
   GraphDB's own `timeout` (60 s, `KG_SPARQL_FULL_QUERY_SECONDS`). A SELECT answers at most 200 rows, its IRIs written
   `:local`; an ASK a boolean; a CONSTRUCT or DESCRIBE Turtle. `max_context_chars` cuts the answer.
4. **Change, rebuild, reload.** After a write that applied a change, the graph is rebuilt and loaded again; the
   queries read it from then on. Each row of a query says which graph it read (`sparql.graph_version`: 0 before the
   first change, n after the n-th rebuild). A load that fails is said in the message, and the repository may then
   be empty or partial.

The model is the one to call the tools: the loop is `LangChainAgentV2`'s, as for the other subjects (budget, record,
`submit_result`, judge). sparql-llm's own agent loop, which asks again until its one answer holds a valid query, is
not used; its check is in `execute_sparql_query` instead, and the tool's answer is what its "recall" message was.

## The record

Each SPARQL call is a row of `ani_operations`, `category: "tool"`, without `source`: a call of the model, claimed by
its turn in `model_turns`. The judge counts it in no read or write category; a call that failed counts in
`failed_operations`. The calls do not go through the ANI, so `ani_call_limit` does not count them;
`graph_call_limit` does, and a call past it is refused with `dispatched: false`. Each row holds `sparql`:
- for a query: `query`, `fixed_query`, `form`, `validation_errors`, `graph_version`, `repository`, `rows`,
  `rows_shown`, `truncated`, `graphdb_seconds`, and `refusal` when it was not sent;
- for a search: `queries` and the `documents` found (id, type, score).

`execution.sparql` counts the calls, `execution.sparql_store` names GraphDB, the repository and the index, and
`execution.interaction_limits.graph` is the state of `graph_call_limit`. `scripts/generate_report.py` shows the
queries in clear in the timeline, and three sections: **Retrieved before the first turn**, **SPARQL queries** and
**GraphDB loads**.

## The documents

- [examples/network_examples.ttl](examples/network_examples.ttl): 42 queries in sparql-llm's SHACL form
  (`sh:SPARQLExecutable`, `rdfs:comment`, then `sh:select`, `sh:ask` or `spex:describe`), written by Claude for Hugo
  to review. 36 SELECTs cover the inventory, interfaces and cables, VLANs and port modes, addresses and subnets, VRFs
  and routes, ARP and MAC tables, zones, zone pairs and hooks, rulesets and their rules, NAT, DHCP and DNS, QoS and
  MLAG. 3 ASKs answer yes or no (does an interface hold an address, is an interface down, are two devices cabled),
  and 3 DESCRIBEs give a node, the L3 interfaces of a device and an address with its interface in Turtle; GraphDB's
  DESCRIBE gives the triples where the node is the object as well as those where it is the subject. Each passes the
  check and runs on campus_small's healthy graph; seven SELECTs find nothing there (no interface down, no discard
  route, no blocking rule, no detached ruleset, no hook, no MLAG) and were checked on graphs that have them, and the
  ASK on interfaces down answers false.
- One ShEx shape per class (45 classes), from a VoID description [sparql.py](sparql.py) writes: the `rdfs:domain`
  and `rdfs:range` of [the ontology](../KG_full_context/ontology/ontologyMultiLayers.ttl), `owl:unionOf` unfolded and
  superclasses inherited, merged with what campus_small's healthy graph holds. A query is checked against that, and
  against what the last build holds.

The index ([index.py](index.py)) holds them: 126 documents, since sparql-llm's loader files each shape twice, under
its class's label and under its description (90), and a search keeps one hit per shape. They are embedded with
`BAAI/bge-small-en-v1.5` (fastembed) and searched with sparql-llm's hybrid search (vector and full text, reciprocal
rank fusion). sparql-llm keeps them in LanceDB; since 2026-12-07 this subject does without it
([sparql_llm/vectordb.py](sparql_llm/vectordb.py) does the same search in numpy, with LanceDB's settings), because
LanceDB's binary needs AVX2 and its import killed the server at startup on a CPU without it. The index is built when
the server starts, in `data/index` (git-ignored), and built again only when a document changes: 3 s on a laptop CPU,
16 s on a 8-vCPU VM without AVX, the model downloaded once before (about 65 MB).

## sparql_llm/

The part of sparql-llm used here, copied at commit `42a6f16`: `pip install sparql-llm` asks for `rdflib>=7.6`, and
`morph-kgc`, which the pipeline's `kg` stage runs, for `rdflib<7.3`. [sparql_llm/README.md](sparql_llm/README.md)
lists each file, where it comes from and what changed.

## GraphDB

```bash
docker compose -f deploy/graphdb/compose.yml up -d     # ontotext/graphdb:10.6.3 on 127.0.0.1:7200
.venv/bin/python scripts/graphdb_setup.py              # creates network-kg-sparql (and KG_sparql_simple's
                                                       # network-kg-sparql-simple); running it again changes nothing
```

The repository's configuration is [deploy/graphdb/network-kg-sparql.ttl](../../deploy/graphdb/network-kg-sparql.ttl):
ruleset `empty` (no inference: the model sees the triples of the Turtle, as the other subjects do), a query past its
timeout is an error rather than a partial answer. The server refuses to start when the repository does not answer
(`--dry-run` does not ask), and the web interface asks before an episode or a campaign (`webui/graph_store.py`).

Each load empties the repository: two KG_sparql_full processes need two repositories (`--graphdb-repository`, then
`scripts/graphdb_setup.py --repository <id>`).

## Running it

```bash
.venv/bin/python -m sut.KG_sparql_full.a2a_server \
  --port 8021 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

Its own settings, each a flag or a variable:

| Flag | Variable | Default |
|---|---|---|
| `--graphdb-url` | `KG_SPARQL_FULL_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_FULL_GRAPHDB_REPOSITORY` | `network-kg-sparql` |
| — | `KG_SPARQL_FULL_QUERY_SECONDS` | 60 |
| — | `KG_SPARQL_FULL_INDEX_DIRECTORY` | `sut/KG_sparql_full/data/index` |
| — | `KG_SPARQL_FULL_EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` |

The others are KG_full_context's, under `KG_SPARQL_FULL_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_full
```

They need no lab, no model and no GraphDB: GraphDB is an rdflib graph behind httpx's `MockTransport`, the embedding a
bag of words, the pipeline the healthy Turtle. `tests/test_graphdb.py` also runs every example on a real GraphDB when
one answers with the repository (`KG_SPARQL_FULL_TEST_GRAPHDB_URL`, `KG_SPARQL_FULL_TEST_GRAPHDB_REPOSITORY`), and checks it
finds what rdflib finds.
