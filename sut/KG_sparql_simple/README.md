# KG_sparql_simple

[KG_sparql_full](../KG_sparql_full/) with its knowledge graph rewritten in the simple ontology, simpleV2
([ontology/ontologySimple.ttl](ontology/ontologySimple.ttl), NetworkManagementOntology
`data/ontology/simpleV2/ontologySimple.ttl`), before it is loaded into GraphDB. The model reads it in SPARQL, in the
terms of the prompt's `# Ontology` section: 8 types of object instead of the pipeline's 38 classes. Since 3.0.0
(2026-12-11) it also repairs the network through that graph, and through it only: it edits the simple graph
(`execute_sparql_update`), then applies it to the network (`apply_graph_to_network`), as KG_sparql_full does; since
4.0.0 (2026-12-16) again, on the simple graph rebuilt from the devices, when the validation after an application shows
the fault is still there.
`KGSparqlSimpleAgent` ([agent.py](agent.py)) is a subclass of `KGSparqlFullAgent`, so a defect fixed there is fixed
here.

| KG_sparql_full | here |
|---|---|
| the pipeline's Turtle in baseV2, loaded as written: 363 nodes, 2,598 triples on campus_small | the same build rewritten (`simple.simplify`), then written in RDF (`rdf.to_graph`): 109 objects, 1,473 triples |
| prefix `:` baseV2, nodes and classes in it (`:L3Interface_firewall_eth1_100`) | `:` simpleV2's types and keys, `d:` the objects (`d:firewall:eth1.100`), `nm:` what simpleV2 does not declare |
| the prompt's `# Ontology`: baseV2 in sentences | a `# Ontology` card of the eight types, written by hand, and a `# Reading the graph` for this RDF |
| a node and a device named by `rdfs:label` | an object named by `:name` within its device, a device by its `:id` |
| 17 inverses the ontology names and the graph never stores, read backwards in a query | none: simpleV2 names no inverse |
| 37 query examples, a ShEx shape per class of baseV2 | 39 query examples, a ShEx shape per type of simpleV2 |
| 9 update examples on baseV2's nodes | the same 9 forms of a change, written on the simple graph's objects and parts |
| a write checked by baseV2's rules and SHACL shapes | a write checked by the simple ontology's rules and simpleV2's SHACL shapes |
| the edited graph compiled as it is | the simple graph's changes written in baseV2 when it is applied, for the compiler only |
| repository `network-kg-sparql`, index in `sut/KG_sparql_full/data/index` | repository `network-kg-sparql-simple`, index in `sut/KG_sparql_simple/data/index` |
| port 8021, variables `KG_SPARQL_FULL_*` | port 8022, variables `KG_SPARQL_SIMPLE_*` |

The rest is KG_sparql_full's:
- the build, by its baseV2 pipeline, before the first turn and after each application that changed the network;
- the load into GraphDB;
- the retrieval before the first turn;
- the eight tools: three to read the graph, two to change it, the apply, `execute_validation` and `submit_result`.
  `update_config`, `update_object` and `rollback_config`, offered until 2.1.0, are gone;
- the model's copy of the graph, its edits and their undo, the applications (up to `max_applications`, 3, an
  episode; `KG_SPARQL_SIMPLE_MAX_APPLICATIONS`), when each is refused, and their rollback;
- the check of each query, and the warning for a selected variable no pattern binds;
- the note when a name the query writes for an object it does not select is shared by several objects it matches;
- since 2.1.0 (2026-12-11), every past turn sent back to the model with its reasoning, not the last three alone;
- the record and the report.

The prompt's `# Changing the graph` is KG_sparql_full's: the same seven steps, word for word (a test checks it), from
the `execute_validation` before the first query to the one after an application, and the repair again when it shows the
fault is still there. The rules of an update that follow are
the simple ontology's.

One of KG_sparql_full's changes to the message before the first turn is not here: its filter on the query examples
(3.1.0, the SELECTs only). There it brought in the example that reads the interfaces' admin status. Here it would have
taken out the one that looked for the interfaces not up (`ask_interface_not_up`), with no SELECT on them in its place.
That example is gone since 4.1.0, with the others that looked for a fault; the filter was not added then, so that
4.1.0 changes the examples alone.

KG_sparql_full's adapter has the hooks for this: its `vocabulary`, `descriptions`, `graph_header`, `graph_text` and
`outside_lead`, and for the writes `validate_shapes`, `check_write`, `start_writes` and `graphs_to_compile`. The
vocabulary says which predicates name an object (`names`: `:name` here, `rdfs:label` there) and
which names a device (`device_name`: `:id` here). The shared-name note then reads, for
`SELECT ?address WHERE { ?i a :Interface ; :name "eth1" ; :addresses ?address }`:

> "eth1" is the name of 7 nodes this query matches (d:dns-access-4:eth1, d:dns-dmz:eth1, …), and ?i is not selected:
> a row does not say which of them it comes from, unless another column does. Select ?i, or keep one of them
> (?i :device/:id "dns-access-4").

## The graph

Each build is KG_sparql_full's (the baseV2 Turtle, in the build's directory).
`KGSparqlSimpleANIAdapter.build_graph` then rewrites its nodes as objects of the simple ontology
([simple.py](simple.py)), and writes the objects in RDF in `<build>/simple/graph_simple.ttl`. That file is what
GraphDB loads.

[simple.py](simple.py) is KG_simple_context's rewriting (`simple.py`, 2026-12-09), moved from base to baseV2. What
baseV2 changes is in its docstring. As simpleV2 writes it:

- **Devices.** A device is rooted at its `:Device`, named by its label, with the chassis it is hosted on. A user
  endpoint the lab's declared topology alone states is a Device with `:fact_kind "inventory"` and its cabled
  interfaces only. A device states `:ip_forwarding`, and the times its ARP and MAC tables were read
  (`:arp_observed_at`, `:mac_observed_at`). Routing is no process any more.
- **Interfaces.** `:vlans` come from the access and trunk VLANs, and `:addresses` from the interface's addresses,
  with their prefix length.
- **Routes.** A route's id is `<device>:route:<vrf>:<destination>`, never its next hop. A connected route names its
  exit `:interface` and has no `:next_hop`. A next hop is a bare address.

[rdf.py](rdf.py) is NetworkManagementOntology's `src/simple_json_to_ttl.py` (commit `7269ea1`). It is driven by the
ontology:

- **Objects.** An object is a node typed with its type, at the IRI of its id, with its id as `:id`.
- **Values.** A key is one triple per value: an int is `xsd:integer`, a bool `xsd:boolean`, a key whose range is
  `xsd:dateTime` is typed so, and the rest are plain strings.
- **References.** A reference (an interface's `zone`, `cabled_to`, `bound_to`, a route's `interface`…) is the IRI of
  the object it names.
- **Parts.** A part written in place (a device's `os`, `vrfs`, `arp_table`…, a ruleset's `rules` and `applied`, a
  pool's `static_mappings`, a QoS rule's `match`) is a node of its own type (`:Rule`, `:Application`, `:VRF`…). It has
  no `:id`, and since 3.0.0 its IRI is its object's followed by what it is: `d:firewall:ruleset:TRUST-DMZ:rule:10`,
  `d:firewall:dhcp:KG_VLAN_110:mapping:host-access-2`. The original writes a blank node, which no update can name: the
  model could neither point at a rule it read nor undo a change to it.
- **Undeclared terms.** A type or a key the ontology does not declare is written in `nm:` under the graph's own name
  (`nm:AddressObject`, `nm:addr_prefix`).

What changed from the original is in the file's docstring:

- The namespaces are written in the file.
- The ontology is simpleV2, copied in [ontology/](ontology/).
- An id keeps in its IRI only what a SPARQL prefixed name keeps as it is: ASCII letters and digits, `_`, `-`, `.` and
  `:`. Everything else is percent-encoded, so that every object is `d:<local>` in a query and in a result:
  `d:firewall:eth1`, `d:firewall:route:default:0.0.0.0%2F0`.

The healthy campus_small, written once in [examples/campus_small_healthy/](examples/campus_small_healthy/), comes from
KG_sparql_full's healthy Turtle in baseV2. The schema adds it to the ontology, and the examples are checked on it.
It conforms to simpleV2's SHACL shapes (NetworkManagementOntology, `src/validate.py simpleV2`: no violation on
2026-12-09). Write it again after a change to the rewriting, the converter or KG_sparql_full's healthy Turtle with:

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
- the predicates that name an object and a device, for the shared-name note;
- what `compact` writes as `prefix:local` in a result, a SPARQL `PN_LOCAL`.

It also gives the update examples, and how an update names a node, which the refusal of a blank node says.

## Changing the graph

The simple graph is the one the model edits, and the only one it reads about. `execute_sparql_update` checks an update
in this order, and keeps it whole or not at all:

1. **Syntax**, by KG_sparql_full's `check_update` with this vocabulary.
2. **A trial** on a copy of the graph. An update that changes nothing is refused and says why.
3. **The rules of a write** ([graph_management/write_policy.py](graph_management/write_policy.py)). Refused:
   - a change to what a device reports or the lab's declared topology states (ARP and MAC tables, connected routes, user
     endpoints, cables), to a route's `:protocol` or to an interface's `:mac`;
   - a change to an object's type, `:id`, `:name` or `:device`;
   - a new object without its `:id`, its `:device` or its name, or at another IRI than its id's; a new part no object
     points at, or at an IRI that does not say whose it is;
   - an IRI the graph does not hold (with the closest ones), a deleted object still pointed at, a part left alone;
   - a value of another kind than its key's;
   - more than 80 triples or 12 objects in one update.
4. **What the devices can be given** ([graph_management/translate.py](graph_management/translate.py)). The compiler reads
   baseV2, so the change is written in baseV2 in memory, then rewritten in simpleV2 and compared with what the model
   wrote. A change that does not come back the same is refused, and the answer says which key is lost (`not_carried`).
   The model learns it at the write, not when it applies.
5. **The shapes** ([verifications/structural](verifications/structural/)): simpleV2's SHACL shapes and the ontology's
   disjointness axioms, on the simple graph, through KG_sparql_full's differential gate.

The shapes are the longest of the five: about 2 s an update on campus_small, 3.5 s on campus_large.

The files of an episode, beside the pipeline's build:

| Path | What it holds |
|---|---|
| `<build>/*.ttl` | the pipeline's graph, in baseV2 |
| `<build>/simple/graph_simple.ttl` | the simple graph written from it: what the model starts from |
| `<build>/simple.edit_NNN/` | one kept edit of the simple graph: `graph.ttl`, which GraphDB loads, `update.rq`, `delta.nt` and a manifest |
| `<build>/simple.edit_NNN/compiled/graph.ttl` | written at the apply only: the same edit as the compiler reads it |

`<build>` is the build before the first turn, then the build after each application that changed the network
(`<first build>.after_change_N`), whose simple graph is the model's next copy.

`apply_graph_to_network` compiles `compiled/graph.ttl` against `<build>/*.ttl` with KG_sparql_full's compiler, once the
seals of the simple graphs and of the build are checked. The whole difference from the graph the copy started from is
written each time, so an edit the model undid leaves nothing behind. The compiler names baseV2 nodes in its refusals:
[graph_management/wording.py](graph_management/wording.py) says them as the model reads them
(`d:firewall:eth1.100 :addresses`, not `:L3Interface_firewall_eth1_100 :interfaceAddress`). The commands are never
reworded.

What the compiler cannot write is the same as in KG_sparql_full, NAT, a port's mode and a Linux host's forwarding among
them. So are the tools' limits and the record ("The record" in
[KG_sparql_full's README](../KG_sparql_full/README.md#the-record)).

Both graphs were compared on 2026-12-11 on the 19 distinct faults whose device reads `reports/` keeps, the healthy
values written back in each. In 16 they compile to the same commands. In two, which recreate a DHCP pool, only the
simple graph's values compile, and to the judge's own restore of the devices the graph covers. The last one, a Linux
host's forwarding, shows in neither graph.

The shapes come from NetworkManagementOntology (`shapes/SOURCES.json` names the files, the commit and their sha256).
Those of the axioms are generated from [ontology/axiome_reasoner_simple.ttl](ontology/axiome_reasoner_simple.ttl):

```bash
.venv/bin/python -m sut.KG_sparql_simple.verifications.structural.shacl --check   # or --write
```

## The documents

[examples/network_update_examples.ttl](examples/network_update_examples.ttl) holds 9 updates, KG_sparql_full's forms of
a change under the same names, written on the simple graph: a value replaced, two values replaced, a value added, a
reference added, an object created, an object deleted, a part created and linked from its object, a part copied from a
sibling, a part deleted with the link to it. Since 4.1.0 (2026-12-18, Hugo) their names and values are made up, as the
query examples' are; until then they were the 26 repairs of the bench's faults, written with campus_small's names. A
test checks each as written (the check of an update, no node, address or zone of any topology of the bench), then runs
it, with campus_small's names and values in place of the made-up ones
([fictional.py](../KG_sparql_full/tests/fictional.py)), on the graph of a fault it repairs: it passes every check, gives
the healthy simple graph back, and compiles to the expected commands.

[examples/network_examples.ttl](examples/network_examples.ttl) holds 39 queries in sparql-llm's SHACL form, written by
Claude for Hugo to review:

- **34 SELECTs:**
  - the devices, the inventory's user endpoints and their cables, object counts and an object's keys;
  - interfaces, cables, VLANs and port modes;
  - addresses and subnets;
  - routes (connected ones included), default routes, the routes to a subnet, VRFs;
  - ARP and MAC tables with the time they were read, where a user endpoint is attached, and locating an endpoint by
    its address;
  - zones, zone pairs, rules, rules for a port;
  - NAT, DHCP pools and reservations, services, QoS, MLAG;
  - the objects of a type of the graph's own.
- **2 ASKs:** whether an interface holds an address, whether two devices are cabled.
- **3 DESCRIBEs:** an object by its IRI, the interfaces of a device, an object found by its `:id`.

Since 4.1.0 (2026-12-18, Hugo) their names and values are made up and name no lab: the devices node1 and node2, the
host host1, the documentation prefixes 192.0.2.0/24 and 198.51.100.0/24, VLAN 999, ZONE-A, POLICY-A. Every text that
gives them to the model says so. Until then they were campus_small's, and seven of them were the queries that find a
fault of the bench: interfaces not up (SELECT and ASK), discard routes, next hops no interface holds, blocking rules,
hooks, detached rulesets. Those seven are gone.

Each example passes the check with no warning as written, names no node, address or zone of any topology of the bench,
and, with campus_small's names and values in place of the made-up ones, runs on the healthy graph and finds something
there, but MLAG settings and MLAG ids: campus_small has no MLAG pair, and the tests run those two on a changed healthy
graph. The uncabled ports example is gone: the cables are the lab's declared ones since baseV2, and every port of
campus_small has one.

Every example, with campus_small's names and values, finds on GraphDB what it finds in rdflib. GraphDB's DESCRIBE gives the triples where the object is the
value as well as those where it is the subject: an ARP entry that names a described interface comes with it.

The examples keep to one list per row (`GROUP_CONCAT`), for two reasons:

- Two lists in one row repeat each other.
- rdflib, the tests' store, gets two forms wrong that GraphDB answers rightly: `GROUP_CONCAT(DISTINCT …)` over an
  unbound variable is an error, and a subquery inside an `OPTIONAL` multiplies the rows.

The index holds 86 documents: the 39 query examples, the 9 update examples, and 38 shapes, two per type of the simple
ontology and one per type of `nm:`. It is built at the server's start in `data/index` (git-ignored). It uses KG_sparql_full's embedding model, whose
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
| — | `KG_SPARQL_SIMPLE_SHACL` | on; `off` skips the shapes |
| — | `KG_SPARQL_SIMPLE_MAX_WRITE_TRIPLES`, `KG_SPARQL_SIMPLE_MAX_WRITE_SUBJECTS` | 80, 12 |

The others are KG_full_context's, under `KG_SPARQL_SIMPLE_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_simple
```

They use KG_sparql_full's stand-ins (its `tests/conftest.py`) and need no lab, no model and no GraphDB.

| File | What it tests |
|---|---|
| `test_kg_sparql_simple.py` | the graph in RDF, the vocabulary, the query examples, the prompt, the messages |
| `test_simple_write_policy.py` | the rules of a write, what the devices can be given, the compiler's answers reworded |
| `test_simple_update_examples.py` | each update example, down to the device commands |
| `test_simple_structural_gate.py` | simpleV2's shapes, and the copied files |
| `test_simple_graph_only_episodes.py` | whole episodes: write, preview, apply, rebuild, submit |

`tests/test_kg_sparql_simple_graphdb.py` runs every example on a real GraphDB when one answers with the repository, and
checks that it finds what rdflib finds. It is configured by `KG_SPARQL_SIMPLE_TEST_GRAPHDB_URL` and
`KG_SPARQL_SIMPLE_TEST_GRAPHDB_REPOSITORY`.
