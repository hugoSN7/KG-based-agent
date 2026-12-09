# KG_sparql_full

[KG_full_context](../KG_full_context/) with its knowledge graph loaded into GraphDB and read in SPARQL, instead of
handed whole as JSON, and, since 2.0.0 (2026-12-08), built by its own pipeline in the baseV2 ontology
([ontology/ontologyMultiLayers.ttl](ontology/ontologyMultiLayers.ttl), NetworkManagementOntology 2.0.0). The SPARQL
side comes from [sparql-llm](https://github.com/sib-swiss/sparql-llm) (SIB, MIT
licence): its retrieval of query examples and class schemas, its check of a query against a VoID description, and
its three MCP tools, written here as tools of the agent. `KGSparqlFullAgent` ([agent.py](agent.py)) is a subclass of
`KGFullContextAgent`, so a defect fixed there is fixed here.
[KG_sparql_simple](../KG_sparql_simple/) is this subject with the graph rewritten in the simple ontology (simpleV2).

| KG_full_context | here |
|---|---|
| the graph's nodes as JSON in the first message: about 90,000 characters on campus_small | a short header (build, repository, counts, prefix, device names), and the graph in GraphDB |
| no read tool | `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`, before the same 5 tools |
| — | before the first turn, the examples and class schemas closest to the task, in a message of their own |
| the base ontology, built by KG_full_context's pipeline | baseV2, built by [graph_management/](graph_management/) ([graph.py](graph.py)) |

The rest is KG_full_context's:
- the evidence it reads, and its stages (`graph.build_graph`, learned tables primed first);
- the rebuild after each write that applied a change (`GraphMessages`), each rebuild loaded into GraphDB in place of
  the graph before;
- the lines on the lab's nodes whose configuration the graph does not hold;
- the 5 tools (`update_object`, `execute_validation`, the file tools, `submit_result`), with their argument schemas.

## The graph, in baseV2

[graph.py](graph.py) runs the pipeline's `parse` and `kg` stages on the evidence KG_full_context collects
(`build_graph`), with what the lab's declared topology (`topology_path` of the ANI's configuration) says and the
devices cannot: the cables, and the user endpoints. The parsers and RML generators of
[graph_management/generation](graph_management/generation/) are KG_full_context's, changed for baseV2
(NetworkManagementOntology's `ontology_correction.md`, points 1 to 8):

- a device is a `:Device` (`Device_firewall`, label `firewall`), `:hostedOn` a `:PhysicalChassis` with a label of its
  own (`PhysicalChassis_firewall`) that carries the ports; every IRI starts with its class (`L3Interface_firewall_eth1_100`);
- labels are plain strings, without `@en`; no IRI or label holds a value a change makes stale: a route is named by its
  table and destination (`Route_firewall_default_0_0_0_0_0`), an ECMP branch by its number;
- an L3 interface holds its address (`:interfaceAddress "10.0.0.1/24"`) and its `:Subnet` (`:interfaceInSubnet`,
  `:subnetPrefix`); a next hop, a DHCP gateway, a reserved address, an MLAG peer address are bare address literals;
- a port carries its VLANs (`:accessVlan`, `:trunkAllowedVlan`); an SVI rests on its VLAN only; each interface states
  its admin status once, on the lowest layer of its configuration;
- the cables are the declared topology's, and each user endpoint is a `:Device` with its chassis and ports,
  `:factKind "inventory"`;
- `:ipForwarding` on the device replaces the `ForwardingL3` process; the connected routes are in every routing table
  (`:factKind "observed"`); the ARP and MAC tables are `:ObservedState`s, stamped `:observedAt` (the instant of the
  read, `--observed-at` by hand);
- the 18 named inverses (`:hosts`, `:hasL3Interface`...) are never stored.

campus_small's healthy graph, [examples/campus_small_healthy](examples/campus_small_healthy/), conforms to baseV2's
SHACL shapes (2,598 triples, 363 nodes). It was built by hand from a snapshot of the lab's evidence:

```bash
.venv/bin/python -m sut.KG_sparql_full.graph <devices directory> sut/KG_sparql_full/examples/campus_small_healthy \
  --topology benchmarks/testbeds/containerlab/campus_small/topology.clab.yml --observed-at 2026-12-08T10:00:00Z
```

EOS has no routing-table parser: an Arista switch's routing table is in no graph (no campus_small switch routes).

## An episode

1. **Build, then load.** The graph is built as KG_full_context builds it, then loaded
   ([graphdb.py](graphdb.py), `GraphDB.load`): the repository emptied (`DELETE /statements`), each Turtle file of
   the build sent (`POST /statements`, `text/turtle`), and its size checked against the triples of the Turtle
   (2,598 on campus_small's healthy graph). The load counts in the episode's budget, as the build does. Its result is
   in `execution.knowledge_graph_before_first_turn.graphdb`, whose `seconds` count the build and the load
   (`build_seconds` the build alone).
2. **Retrieve.** sparql-llm's `retrieve` node, without its `extract_user_question` step, which would cost one more
   model call. The searches are the task's intent and each success criterion's text, as the model reads them
   (`public_task_for_model`). Each search finds its 10 closest examples (5 past 3 criteria, as sparql-llm halves
   them past 3 steps) and its 5 closest class schemas; what several find is kept once, all sorted by score and
   formatted by sparql-llm's `format_docs`. On a task of 2 criteria, that was 30 documents, 15,219 characters. They are the message `retrieved_docs`, after the graph's. A
   rebuild never replaces it: the examples and the schema do not depend on the network's state. What was searched
   and found is in `execution.retrieval_before_first_turn`.
3. **Query.** `execute_sparql_query` checks the query first, in process ([verifications/syntaxical](verifications/syntaxical/check.py)),
   with sparql-llm's `validate_sparql`:
   - a name of another prefix written after `:` (`:rdfs:label`, valid SPARQL for a predicate no graph holds) is read
     with that prefix (`rdfs:label`), and the answer says so (`rewritten`);
   - a missing prefix is declared, and the query run is given back (`query_run`);
   - a syntax error, an update (`INSERT`, `DELETE`, `LOAD`, `CLEAR`…) and a `SERVICE` are refused before GraphDB;
   - a named inverse the graph never stores, used as a step (`?t :macTableOf ?d`, `:belongsTo/:hosts`), is read as
     the relation it is the inverse of walked backwards (`?t ^:hasMACTable ?d`, `:belongsTo/^:hostedOn`), and the
     answer says so (`inverted`). Only where `^` can stand: not a term of `VALUES` or `FILTER`, a subject, a
     `CONSTRUCT` template, nor in a negated property set (`!:hosts`), where it would change what the set leaves out;
   - a class or predicate the schema does not hold is a warning (`schema_warnings`), and the query still runs;
   - a variable a SELECT projects and no pattern binds (`?interface` where the pattern binds `?iface`) is a warning
     too (`unbound`): valid SPARQL, and a column empty in every row.

   It then runs on GraphDB without inference (`infer=false`, and the repository's ruleset is `empty`), within
   GraphDB's own `timeout` (60 s, `KG_SPARQL_FULL_QUERY_SECONDS`). A SELECT answers at most 200 rows, its IRIs written
   `:local`; an ASK a boolean; a CONSTRUCT or DESCRIBE Turtle. `max_context_chars` cuts the answer.

   Once a SELECT has answered, its answer says when a label it writes for a node it does not select
   (`?l3 rdfs:label "eth1"`, `?l3` left out) is carried by several of the nodes its WHERE matches, found in the
   build's Turtle ([verifications/content](verifications/content/shared_labels.py)): the nodes, and the relation
   that keeps one, read in the graph (`shared_label`: `"eth1" is the label of 7 nodes this query matches
   (:L3Interface_dns-access-4_eth1, ...), and ?l3 is not selected: ... Select ?l3, or keep one of them
   (?l3 :l3ManagedBy/rdfs:label "dns-access-4").`). An interface's label is unique within its device only; the
   prompt does not say it, the answer does when it matters. A query whose WHERE matches one node only (a device
   named in it) gets no note.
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
- for a query: `query`, `fixed_query`, `rewritten` (each name read with its own prefix, as written and as read),
  `inverted` (each named inverse read backwards, as written and as read), `form`, `validation_errors`, `unbound`
  (the variables selected and bound by no pattern), `shared_labels` (each label written for a node not selected that
  several matched nodes carry: variable, label, how many nodes), `graph_version`, `repository`, `rows`,
  `rows_shown`, `truncated`, `graphdb_seconds`, and `refusal` when it was not sent;
- for a search: `queries` and the `documents` found (id, type, score).

`execution.sparql` counts the calls, `execution.sparql_store` names GraphDB, the repository and the index, and
`execution.interaction_limits.graph` is the state of `graph_call_limit`. `scripts/generate_report.py` shows the
queries in clear in the timeline, and three sections: **Retrieved before the first turn**, **SPARQL queries** and
**GraphDB loads**.

## The documents

- [examples/network_examples.ttl](examples/network_examples.ttl): 44 queries in sparql-llm's SHACL form
  (`sh:SPARQLExecutable`, `rdfs:comment`, then `sh:select`, `sh:ask` or `spex:describe`), written by Claude for Hugo
  to review, in baseV2's terms since 2026-12-08. 38 SELECTs cover the inventory (the devices and the inventory's
  endpoints, and where an endpoint is attached), interfaces and cables, VLANs and port modes, addresses and subnets,
  VRFs and routes, ARP and MAC tables, zones, zone pairs and hooks, rulesets and their rules, NAT, DHCP and DNS, QoS
  and MLAG. 3 ASKs answer yes or no (does an interface hold an address, is an interface down, are two devices
  cabled), and 3 DESCRIBEs give a node, the L3 interfaces of a device and a subnet with its interfaces in Turtle;
  GraphDB's DESCRIBE gives the triples where the node is the object as well as those where it is the subject. Each
  passes the check and runs on campus_small's healthy graph, in rdflib and on GraphDB; seven SELECTs find nothing
  there (no interface down, no discard route, no blocking rule, no detached ruleset, no hook, no MLAG), and the ASK
  on interfaces down answers false. Those on what campus_small has not follow the mappings that write it.
- One ShEx shape per class (44 classes), from a VoID description [sparql.py](sparql.py) writes: the `rdfs:domain`
  and `rdfs:range` of [the ontology](ontology/ontologyMultiLayers.ttl), `owl:unionOf` unfolded and superclasses
  inherited, the named inverses left out, merged with what campus_small's healthy graph holds. A label and a
  `:factKind` are claimed for a class the healthy graph has no node of only: one it has nodes of carries what they
  carry, so `?policy a :ZonePairPolicy ; rdfs:label ?name` is a warning (no ZonePairPolicy, no MACTableEntry has a
  label). A query is checked against that, and against what the last build holds.

The index ([index.py](index.py)) holds them: 132 documents, since sparql-llm's loader files each shape twice, under
its class's label and under its description (88), and a search keeps one hit per shape. They are embedded with
`BAAI/bge-small-en-v1.5` (fastembed) and searched with sparql-llm's hybrid search (vector and full text, reciprocal
rank fusion). sparql-llm keeps them in LanceDB; since 2026-12-07 this subject does without it
([sparql_llm/vectordb.py](sparql_llm/vectordb.py) does the same search in numpy, with LanceDB's settings), because
LanceDB's binary needs AVX2 and its import killed the server at startup on a CPU without it. The index is built when
the server starts, in `data/index` (git-ignored), and built again only when a document changes: 3 s on a laptop CPU,
16 s on a 8-vCPU VM without AVX, the model downloaded once before (about 65 MB).

## The prompt

[prompts/default.txt](prompts/default.txt) is KG_full_context's, with the SPARQL tools in `# Reading the graph`, and
baseV2's habits there: `:Device` and its label, plain labels, the addresses on the interfaces, `:factKind`, the
inverses walked backwards (`^:hostedOn`). Its `# Ontology` section is
[ontology/verbalize.py](ontology/verbalize.py)'s output, word for word (a test checks it): the subclasses, each stored
relation with its domain and range, whether it has one value per object and whether it is `:configurable` (what an
operator writes in a configuration, or what the device reports, the build derives or the inventory states), and the
named inverses, which the graph never stores. After a change to the ontology:

```bash
.venv/bin/python -m sut.KG_sparql_full.ontology.verbalize   # the section, heading included, to paste in the prompt
```

## verifications/

What checks a query of the model before it runs on the graph, one folder per kind of check.
[verifications/syntaxical](verifications/syntaxical/) is the syntactic one, moved from `sparql.py` and `sparql_llm/`
(2026-12-08): [check.py](verifications/syntaxical/check.py) (empty query, update, `:rdfs:label` read as `rdfs:label`,
prefixes, parse, a named inverse read backwards, `SERVICE`, then sparql-llm's validation and the variables selected
and bound by nothing as warnings), which `sparql.check` calls with this subject's vocabulary, and sparql-llm's
[validate_sparql.py](verifications/syntaxical/validate_sparql.py), which since then also checks a step walked
backwards (`^:hostedOn`) as the triple it stands for.
[verifications/content](verifications/content/) checks what the graph's nodes say of a query once it ran:
[shared_labels.py](verifications/content/shared_labels.py), a label several nodes carry written where the query does
not select the node; it runs the query's WHERE again in rdflib, on the Turtle GraphDB was loaded with, with that
node alone selected. The predicates that name a node and a device are the vocabulary's (`names`, `device_name`):
`rdfs:label` here, `:name` and `:id` in KG_sparql_simple's graph.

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
