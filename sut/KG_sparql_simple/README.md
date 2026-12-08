# KG_sparql_simple

[KG_sparql_full](../KG_sparql_full/) with its knowledge graph written in the simple ontology of
[KG_simple_context](../KG_simple_context/) before it is loaded into GraphDB. The model reads it in SPARQL, in the terms
of KG_simple_context's `# Ontology` section: 8 types of object instead of the pipeline's 37 classes.
`KGSparqlSimpleAgent` ([agent.py](agent.py)) is a subclass of `KGSparqlFullAgent`, so a defect fixed there is fixed
here.

| KG_sparql_full | here |
|---|---|
| the pipeline's Turtle loaded as written: 367 nodes, 2,563 triples on campus_small | the same build rewritten (`simple.simplify`), then written in RDF (`rdf.to_graph`): 92 objects, 1,331 triples |
| prefix `:` the pipeline's ontology, nodes and classes in it (`:L3_firewall_eth1_100`) | `:` the simple ontology's types and keys, `d:` the objects (`d:firewall:eth1.100`), `nm:` what the simple ontology does not declare |
| the prompt's `# Ontology`: the pipeline's ontology in sentences | KG_simple_context's `# Ontology`, and a `# Reading the graph` for this RDF |
| 42 query examples, a ShEx shape per class of the pipeline's ontology | 44 query examples, a ShEx shape per type of the simple ontology |
| repository `network-kg-sparql`, index in `sut/KG_sparql_full/data/index` | repository `network-kg-sparql-simple`, index in `sut/KG_sparql_simple/data/index` |
| port 8021, variables `KG_SPARQL_FULL_*` | port 8022, variables `KG_SPARQL_SIMPLE_*` |

The rest is KG_sparql_full's:
- the build, before the first turn and after each change;
- the load into GraphDB;
- the retrieval before the first turn;
- the three SPARQL tools and the five of KG_full_context;
- the check of each query;
- the record and the report.

KG_sparql_full's adapter has the hooks for this: its `vocabulary`, `descriptions`, `graph_header`, `graph_text`.

## The graph

Each build is KG_full_context's (the pipeline's Turtle, in the build's directory). `KGSparqlSimpleANIAdapter.build_graph`
then rewrites its nodes as KG_simple_context rewrites them for its model, and writes the objects in RDF in
`<build>/simple/graph_simple.ttl`. That file is what GraphDB loads.

[rdf.py](rdf.py) is NetworkManagementOntology's `src/simple_json_to_ttl.py` (commit `7269ea1`). It is driven by the
ontology ([ontologySimple.ttl](../KG_simple_context/ontology/ontologySimple.ttl)):

- **Objects.** An object is a node typed with its type, at the IRI of its id, with its id as `:id`.
- **Values.** A key is one triple per value: an int is `xsd:integer`, a bool `xsd:boolean`, the rest plain strings.
- **References.** A reference (an interface's `zone`, `cabled_to`, `bound_to`, a route's `interface`…) is the IRI of
  the object it names.
- **Parts.** A part written in place (a device's `os`, `vrfs`, `arp_table`…, a ruleset's `rules` and `applied`, a
  pool's `static_mappings`, a QoS rule's `match`) is a blank node of its own type (`:Rule`, `:Application`, `:VRF`…).
- **Undeclared terms.** A type or a key the ontology does not declare is written in `nm:` under the graph's own name
  (`nm:AddressObject`, `nm:addr_prefix`).

What changed from the original is in the file's docstring:

- The namespaces are written in the file.
- The ontology is KG_simple_context's.
- An id keeps in its IRI only what a SPARQL prefixed name keeps as it is: ASCII letters and digits, `_`, `-`, `.` and
  `:`. Everything else is percent-encoded, so that every object is `d:<local>` in a query and in a result:
  `d:firewall:eth1`, `d:firewall:route:0.0.0.0%2F0%20via%2010.0.3.1`.

The healthy campus_small, written once in [examples/campus_small_healthy/](examples/campus_small_healthy/), comes from
KG_sparql_full's healthy Turtle. The schema adds it to the ontology, and the examples are checked on it. Write it again
after a change to the rewriting or the converter with:

```bash
.venv/bin/python -m sut.KG_sparql_simple.rdf
```

A test fails when it differs.

## The vocabulary

[vocabulary.py](vocabulary.py) is the `sparql.Vocabulary` every SPARQL step of KG_sparql_full takes:

- the prefixes a query may use undeclared: `:`, `d:`, `nm:`, `rdf:`, `rdfs:`, `owl:`, `xsd:`;
- the schema each query is checked against: the ontology's `rdfs:domain` and `rdfs:range`, merged with what the
  healthy graph and the last build hold;
- the one-line comment of each ShEx shape: the ontology's `rdfs:comment`, except for Device and Interface, whose
  comments speak of the JSON;
- what `compact` writes as `prefix:local` in a result, a SPARQL `PN_LOCAL`.

A part has no IRI, so a result writes it `_:id`.

## The documents

[examples/network_examples.ttl](examples/network_examples.ttl) holds 44 queries in sparql-llm's SHACL form, written by
Claude for Hugo to review:

- **38 SELECTs:**
  - the inventory, object counts and an object's keys;
  - interfaces, cables, uncabled ports, VLANs and port modes;
  - addresses and subnets;
  - routes, default and discard routes, VRFs;
  - ARP and MAC tables, and locating an endpoint;
  - zones, zone pairs, rules, blocking rules, rules for a port, hooks and detached rulesets;
  - NAT, DHCP pools and reservations, services, QoS, MLAG;
  - the objects of a type of the graph's own.
- **3 ASKs:** whether an interface holds an address, whether an interface is not up, whether two devices are cabled.
- **3 DESCRIBEs:** an object by its IRI, the interfaces of a device, an object found by its `:id`.

Each example passes the check with no warning and runs on the healthy graph. Eight find nothing there: interfaces not
up (SELECT and ASK), discard routes, blocking rules, detached rulesets, hooks, MLAG settings and MLAG ids. On 2026-12-07
they were run on 325 graphs of past runs converted to the simple ontology, campus_large and SR Linux labs among them,
and each found something on 26 to 75 of them. The tests run each of the eight on a changed healthy graph.

Every example finds on GraphDB what it finds in rdflib. GraphDB's DESCRIBE also follows a blank node: a device's ARP
entry that names a described interface comes with the triple that holds it.

The examples keep to one list per row (`GROUP_CONCAT`), for two reasons:

- Two lists in one row repeat each other.
- rdflib, the tests' store, gets two forms wrong that GraphDB answers rightly: `GROUP_CONCAT(DISTINCT …)` over an
  unbound variable is an error, and a subquery inside an `OPTIONAL` multiplies the rows.

The index holds 82 documents: the 44 examples, and 38 shapes, two per type of the simple ontology and one per type of
`nm:`. It is built at the server's start in `data/index` (git-ignored). It uses KG_sparql_full's embedding model, whose
download it shares (`sut/KG_sparql_full/data/fastembed`).

## GraphDB

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates network-kg-sparql and network-kg-sparql-simple
```

The repository is KG_sparql_full's configuration ([deploy/graphdb/network-kg-sparql.ttl](../../deploy/graphdb/network-kg-sparql.ttl))
under another id, so both subjects can run at once on one GraphDB.

## Running it

```bash
.venv/bin/python -m sut.KG_sparql_simple.a2a_server \
  --port 8022 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

| Flag | Variable | Default |
|---|---|---|
| `--graphdb-url` | `KG_SPARQL_SIMPLE_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_SIMPLE_GRAPHDB_REPOSITORY` | `network-kg-sparql-simple` |
| — | `KG_SPARQL_SIMPLE_QUERY_SECONDS` | 60 |
| — | `KG_SPARQL_SIMPLE_INDEX_DIRECTORY` | `sut/KG_sparql_simple/data/index` |
| — | `KG_SPARQL_SIMPLE_EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` |

The others are KG_full_context's, under `KG_SPARQL_SIMPLE_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_simple
```

They use KG_sparql_full's stand-ins (its `tests/conftest.py`) and need no lab, no model and no GraphDB.

`tests/test_kg_sparql_simple_graphdb.py` runs every example on a real GraphDB when one answers with the repository, and
checks that it finds what rdflib finds. It is configured by `KG_SPARQL_SIMPLE_TEST_GRAPHDB_URL` and
`KG_SPARQL_SIMPLE_TEST_GRAPHDB_REPOSITORY`.
