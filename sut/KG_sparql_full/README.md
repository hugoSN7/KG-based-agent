# KG_sparql_full

[KG_full_context](../KG_full_context/) with its knowledge graph loaded into GraphDB and read in SPARQL, instead of
handed whole as JSON, and, since 2.0.0 (2026-12-08), built by its own pipeline in the baseV2 ontology
([ontology/ontologyMultiLayers.ttl](ontology/ontologyMultiLayers.ttl), NetworkManagementOntology 2.0.0). The SPARQL
side comes from [sparql-llm](https://github.com/sib-swiss/sparql-llm) (SIB, MIT
licence): its retrieval of query examples and class schemas, its check of a query against a VoID description, and
its three MCP tools, written here as tools of the agent. `KGSparqlFullAgent` ([agent.py](agent.py)) is a subclass of
`KGFullContextAgent`, so a defect fixed there is fixed here.

Since 3.0.0 (2026-12-10) it is **graph only**. The model repairs the network by editing the graph in SPARQL
(`execute_sparql_update`). Each edit is checked for syntax and then for structure before it is kept. The model then
applies the graph to the network (`apply_graph_to_network`): the compiler
([graph_management/kg2network](graph_management/kg2network/)) turns the difference between the graph it started from
and the edited graph into device commands, sent as one transaction. The ANI's writes (`update_config`,
`update_object`, `rollback_config`) are not offered. Since 4.0.0 (2026-12-16) an episode may apply more than once,
when the validation after an application shows the fault is still there: the graph rebuilt from the devices is then
the one the model edits and the next application compares with (step 7 below).
[KG_sparql_simple](../KG_sparql_simple/) does the same on the graph rewritten in the simple ontology (simpleV2), graph
only since its own 3.0.0 (2026-12-11). It is a subclass: a change here to the writes or the apply changes it too.

| KG_full_context | here |
|---|---|
| the graph's nodes as JSON in the first message: about 90,000 characters on campus_small | a short header (build, repository, counts, prefix, device names), and the graph in GraphDB |
| no read tool | `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query` |
| `update_config`, `update_object`, `rollback_config` on the devices | `search_sparql_update_examples` and `execute_sparql_update` on the graph, then `apply_graph_to_network`, up to 3 times an episode |
| — | before the first turn, the examples and the class schemas closest to the task, and the list of the update examples, in a message of their own |
| the base ontology, built by KG_full_context's pipeline | baseV2, built by [graph_management/](graph_management/) ([graph.py](graph.py)) |

The model is handed 8 tools, in this order (`GRAPH_TOOLS`): the three reads, the two writes, the apply,
`execute_validation` and `submit_result`.

The rest is KG_full_context's:
- the evidence it reads, and its stages (`graph.build_graph`, learned tables primed first);
- the rebuild after an application (`GraphMessages`), loaded into GraphDB in place of the edited graph;
- the lines on the lab's nodes whose configuration the graph does not hold;
- `execute_validation` and `submit_result`, with their argument schemas.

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
   them past 3 steps) and its 5 closest class schemas. Since 3.1.0 only the SELECT examples are searched here: the
   ASKs and DESCRIBEs took the place of the SELECTs that survey the lab. `search_sparql_examples` still finds them,
   and KG_sparql_simple still searches every form. What several searches find is kept once, all sorted by score and
   formatted by sparql-llm's `format_docs`. On a task of 2 criteria, that was 30 documents, 15,219 characters. They are the message `retrieved_docs`, after the graph's. A
   rebuild never replaces it: the examples and the schema do not depend on the network's state. What was searched
   and found is in `execution.retrieval_before_first_turn`.
   Since 3.2.0 no update example is given in full here, only their list, one line each. The intent does not say what
   the fault is: the three closest to it were the same in every episode, VyOS forwarding first, and a model wrote
   that one about ten times on a firewall that already forwarded. The model searches them
   (`search_sparql_update_examples`) once it has found the fault. Since 4.1.0 the message, the list and the tools'
   descriptions say that the examples' names and values are made up, none of them this network's (see
   [The documents](#the-documents)).
3. **Validate, then query.** Since 3.2.0 the prompt has the model call `execute_validation` before its first query:
   `lab_connectivity` names no endpoint, and the pairs that fail are said nowhere else. It takes about 55 s on
   campus_small, on the episode's budget. Nothing enforces it.

   `execute_sparql_query` checks the query first, in process ([verifications/syntaxical](verifications/syntaxical/check.py)),
   with sparql-llm's `validate_sparql`:
   - a name of another prefix written after `:` (`:rdfs:label`, valid SPARQL for a predicate no graph holds) is read
     with that prefix (`rdfs:label`), and the answer says so (`rewritten`);
   - a missing prefix is declared, and the query run is given back (`query_run`);
   - a syntax error, an update (`INSERT`, `DELETE`, `LOAD`, `CLEAR`…) and a `SERVICE` are refused before GraphDB.
     A syntax error says where rdflib's parser really stops, in the model's own lines (rdflib names the start of
     the block it could not read), and the rule of SPARQL the text breaks, for the forms the model wrote in the
     campaign test_full_sparql_kg-20261211T133209Z, where 416 of 872 texts did not parse
     ([parse_errors.py](verifications/syntaxical/parse_errors.py)): a second `WHERE`, `?d/ipForwarding`, a
     predicate without its prefix, a function SPARQL has not (`STREND(`), `[name]`, `<>` for "different from", a
     line left without `.`, a triple of four terms, a test outside the braces of `WHERE`;
   - a named inverse the graph never stores, used as a step (`?t :macTableOf ?d`, `:belongsTo/:hosts`), is read as
     the relation it is the inverse of walked backwards (`?t ^:hasMACTable ?d`, `:belongsTo/^:hostedOn`), and the
     answer says so (`inverted`). Only where `^` can stand: not a term of `VALUES` or `FILTER`, a subject, a
     `CONSTRUCT` template, nor in a negated property set (`!:hosts`), where it would change what the set leaves out;
   - a class or predicate the schema does not hold is a warning (`schema_warnings`), and the query still runs;
   - a variable a SELECT projects and no pattern binds (`?interface` where the pattern binds `?iface`) is a warning
     too (`unbound`): valid SPARQL, and a column empty in every row;
   - a string written as a prefixed name (`FILTER(STR(?t) = ":Routing_Table_firewall_default")`), which no value of
     the graph equals, is a warning (`iri_strings`): `STR()` of a node is its whole IRI;
   - the patterns of a SELECT that fall into groups no variable, node IRI or `FILTER` links (`?l3 … OPTIONAL {
     ?port :interfaceAdminStatus ?s }`) are a warning (`disjoint_patterns`): each row of one group is paired with
     each row of the others. A subquery that gives one row (a total) is linked on purpose.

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
4. **Edit the graph.** `execute_sparql_update` takes one SPARQL update (`INSERT DATA`, `DELETE DATA`,
   `DELETE WHERE`, `DELETE … INSERT … WHERE`). It keeps the update whole or not at all, after these checks:
   1. Syntax ([verifications/syntaxical/check_update.py](verifications/syntaxical/check_update.py)). An update of
      whole graphs (`LOAD`, `CLEAR`, `DROP`, `CREATE`, `COPY`, `MOVE`, `ADD`) is refused, as are `GRAPH`, `WITH`,
      `USING` and `SERVICE`, a blank node, a variable in a `DATA` block or one the `WHERE` does not bind, a `:`
      name the ontology does not declare (with the closest names), a literal of the wrong datatype
      (`:interfaceMtu "1500"`), and a language tag on a label. A named inverse is read backwards, as in a query. A
      syntax error is said as in a query, with the forms of an update: two operations without `;`,
      `DELETE WHERE { … } WHERE`, a `WHERE` after a `DATA` block, `LIMIT` in an update, a path in a template.
   2. A trial on a copy of the graph in rdflib ([graph_management/working_graph.py](graph_management/working_graph.py)),
      which gives the triples it adds and removes. An update that changes nothing is refused and says why: its
      `WHERE` matched nothing, or everything was already there.
   3. The write policy ([graph_management/write_policy.py](graph_management/write_policy.py)). It refuses:
      - an edit of a fact the compiler would ignore (observed, inventory or deployment default);
      - a `:configurable false` fact, except the subnet derived from an address;
      - a change of class;
      - a new node without its class, `:factKind "configuration"`, a plain label and an IRI that starts with its
        class;
      - an unknown IRI;
      - a deleted node still referenced;
      - an address whose network is not its subnet's prefix;
      - more than 80 triples or 12 nodes in one update.
   4. What the compiler of the network would refuse of the difference between the graph built before the first
      turn and the graph the update leaves, without reading a device
      ([graph_management/write_compiler.py](graph_management/write_compiler.py)): a changed fact the compiler's
      registry neither represents, derives nor holds for metadata (a `:MACAddress` created with `:attachTo`), and a
      subject the diff cannot judge. It is the compiler's own audit (`compile.audit_facts`), run at each write and
      worded as the apply words it; a problem the graph before the update already had does not refuse it
      (`kind: "compiler"`). In the campaign above every check kept such a write, and six applies of one episode refused it.
   5. The structural gate ([verifications/structural](verifications/structural/)): baseV2's SHACL shapes, the
      generated ones, the OWL disjointness axioms of [ontology/axiome_reasoner.ttl](ontology/axiome_reasoner.ttl)
      converted to shapes, and the compiler's shapes
      ([shapes/compiler_baseV2.ttl](verifications/structural/shapes/compiler_baseV2.ttl): a `:DHCPPool` has a
      reservation and a `:dhcp_subnet_id`, without which the compiler does not create it), in one pyshacl pass. The
      gate is differential: only a violation that did not hold before the update blocks it, and a violation it
      removes is named in the answer. The violations of the graph built before the first turn are computed in the
      background while the model reads. A shape judges a graph, not a change: a pool and its reservation are
      written in one update, and the last reservation of a pool is replaced in one update too.

   The ontology's shapes cannot say what the compiler writes: `:attachTo` on a `:MACAddress` is valid there, and
   what the compiler refuses is mostly a change (a fact edited, deleted, a node re-keyed), which no shape of one
   graph states. Its rules of one graph are shapes (step 5); its rules of a change are its own audit (step 4).

   A kept update is written to `<graph it started from>.edit_NNN/` (`graph.ttl`, `update.rq`, `delta.nt`, a
   manifest) and GraphDB is loaded from it. If that load fails, the previous graph is loaded again and the update is
   refused. The answer lists the triples added and removed, the structural check, `pending` (every difference from
   the graph the copy started from, which is what the apply will compile) and `undo` (the update that reverses it).
5. **Preview, then apply.** `apply_graph_to_network(dry_run=true)` compiles that difference and answers the plan:
   each device's commands and their rollback. Nothing is sent, and a preview can be asked any number of times.
   `apply_graph_to_network()` sends it ([graph_management/apply_graph.py](graph_management/apply_graph.py)):
   1. a fresh read of the devices the graph covers (`get_running_config`, JSON), the compiler's evidence;
   2. the compilation, from the two graphs as sealed: the sha256 of their Turtle is checked before the
      compilation and again before the transaction is sent;
   3. one `update_config` with every device's commands. If it fails, the commands that landed are rolled back
      (`rollback_config`).

   An episode sends at most `max_applications` transactions (3; `KG_SPARQL_FULL_MAX_APPLICATIONS`). A refusal by the
   compiler uses none: nothing was sent, and the answer states each problem in the graph's terms without proposing a
   fix ([graph_management/apply_feedback.py](graph_management/apply_feedback.py)). A transaction sent uses one, even
   if it failed and was rolled back. Some edits cannot become commands at all (a Linux host's forwarding, VyOS QoS,
   a VLAN's creation, a port's mode, cabling, NAT): they are refused by name
   ([graph_management/kg2network/README.md](graph_management/kg2network/README.md)). The prompt, the tool's
   description and each answer say to apply only once the graph holds every change the model believes the repair
   needs, not after each write.
6. **Rebuild, validate, submit.** After a transaction that changed the network (a change a device confirmed, rolled
   back or not, or an outcome nobody knows) the graph is rebuilt from the network and loaded again; the queries read
   it from then on. Each row of a query says which graph it read (`sparql.graph_version`: 0 before the first
   application, n after the n-th rebuild; `sparql.edit`: the edit it read). The model then runs `execute_validation`
   again and, if the task's goals are met, `submit_result`. In an episode with a time budget, a `submit_result`
   while the graph holds edits never applied, with an application left, is answered once with a reminder, and
   accepted the second time.
7. **Repair again, only if the fault is still there.** The rebuilt graph becomes the model's copy (a new
   `WorkingGraph`, its edits under `<rebuilt graph>.edit_NNN/`, its shapes' baseline validated again) and the next
   application's reference: an edit the network did not keep is not in it, and a second transaction carries the new
   changes alone. So that an application follows a repair the model believes done, and not each write, a real
   apply is refused, sending nothing and using none:
   - after a transaction that changed the network, until an `execute_validation` has checked it (`not_validated`);
   - after a transaction a device failed with no change kept (nothing is rebuilt, the copy and its reference stay),
     until a write changes what would be sent again (`not_edited`);
   - between the application and the rebuild (a call in the same turn), or when the graph could not be rebuilt or
     loaded (`not_rebuilt`; writes are refused too, and the rebuild's message says so);
   - once every application is used (`already_applied`; writes are refused too).

The model is the one to call the tools: the loop is `LangChainAgentV2`'s, as for the other subjects (budget, record,
`submit_result`, judge), with one difference since 3.2.0: every past turn goes back to the model with its reasoning,
not the last three alone (`reasoning_turns_sent_back`, recorded in `execution.model_parameters`). A model that thinks
writes no words beside its calls, so its conclusions were lost after three turns. sparql-llm's own agent loop, which asks again until its one answer holds a valid query, is
not used; its check is in `execute_sparql_query` instead, and the tool's answer is what its "recall" message was.

## The record

Each SPARQL call is a row of `ani_operations`, `category: "tool"`, without `source`: a call of the model, claimed by
its turn in `model_turns`. The judge counts it in no read or write category; a call that failed counts in
`failed_operations`. The calls do not go through the ANI, so `ani_call_limit` does not count them;
`graph_call_limit` does, and a call past it is refused with `dispatched: false`. Each row holds `sparql`:
- for a query: `query`, `fixed_query`, `rewritten` (each name read with its own prefix, as written and as read),
  `inverted` (each named inverse read backwards, as written and as read), `form`, `validation_errors`, `unbound`
  (the variables selected and bound by no pattern), `iri_strings` (the strings written as prefixed names),
  `disjoint` (the groups of variables no pattern links), `shared_labels` (each label written for a node not selected
  that several matched nodes carry: variable, label, how many nodes), `graph_version`, `repository`, `rows`,
  `rows_shown`, `truncated`, `graphdb_seconds`, and `refusal` when it was not sent;
- for a search: `queries` and the `documents` found (id, type, score).

A write is a row of its own too, `category: "tool"`, and counts against `graph_call_limit`. It holds
`graph_write`: `update`, `fixed_update`, `operations`, `rewritten`, `inverted`, `schema_warnings`, `added`,
`removed`, `nodes`, `edit`, `shacl` (`checked`, `new`, `fixed`, `remaining`, `new_by_origin`, the violations),
`policy`, `compiler_error` (why the compiler's audit could not be made, which refuses nothing), the `seconds` of
each step, and `kind` and `refusal` when it was refused. Its answer never carries
`"operation": "update_config"`, so a graph write is never counted as a change to a device.

An apply is a row `apply_graph_to_network`, and `graph_apply` holds its `outcome`, `dry_run`, the `kinds` of the
problems a refusal named, `commands` and `devices`. Its category is set as follows:
- the transaction it sent is the ANI's `update_config` answer, so that row is `category: "mutation"` and its
  changes are in `device_changes`;
- a preview or a refusal is `category: "tool"`, and a refusal carries `dispatched: false`;
- the device read before it (`source: "apply_evidence_refresh"`) and the rollback after a failure
  (`source: "apply_compensation_rollback"`) are rows of their own, which the report shows inside the apply.

The outcomes are `applied`, `device_failed`, `previewed`, `compiler_refused`, `nothing_new`, `not_edited`,
`already_applied`, `not_validated`, `not_rebuilt`, `no_graph`, `evidence_failed`, `ani_refused`, `after_submission`
and `error`.

`execution.sparql` counts the calls, `execution.sparql_store` names GraphDB, the repository and the index, and
`execution.interaction_limits.graph` is the state of `graph_call_limit`. The result's top level adds:
- `graph_tool_access`: the tool sets, and `graph_only: true`;
- `graph_writes`: calls, kept, refusals by kind, each kept edit with its `round` (0 on the graph built before the
  first turn, n on the graph rebuilt after the n-th application that changed the network), and the graph each round
  `started_from`;
- `graph_validation`: the structural gate's state and baseline, each write's check (`rounds`), and the violations
  the refused writes would have added, by origin (`checks.shacl` for the shapes, `checks.owl` for the axioms);
- `graph_apply`: outcomes, history, `applications` (the `limit`, how many were `used`, and each one `sent`: its
  outcome, transaction, round, edit, the directory it sent, the graph it was `compared_with`, and whether it
  `changed_network`), and the reminder at submission if one was sent. Until 4.0.0 `one_shot` held the one
  application;
- `scenario_graphs`: the directories of the first graph, each edit of every round, each graph applied (a list since
  4.0.0) and the rebuilds.

`scripts/generate_report.py` shows the queries and the updates in clear in the timeline, and three sections:
**Retrieved before the first turn**, **SPARQL queries** and **GraphDB loads**. `scripts/evaluation_parameters.py`
files a write under `model_graph` and the apply under `apply_config`. It reads the device a write went to from the
names in the update.

## The documents

- [examples/network_examples.ttl](examples/network_examples.ttl): 37 queries in sparql-llm's SHACL form
  (`sh:SPARQLExecutable`, `rdfs:comment`, then `sh:select`, `sh:ask` or `spex:describe`), written by Claude for Hugo
  to review, in baseV2's terms since 2026-12-08. 32 SELECTs cover the inventory (the devices and the inventory's
  endpoints, and where an endpoint is attached), interfaces and cables, VLANs and port modes, addresses and subnets,
  VRFs and routes, ARP and MAC tables, zones and zone pairs, rulesets and their rules, NAT, DHCP and DNS, QoS and
  MLAG. 2 ASKs answer yes or no (does an interface hold an address, are two devices cabled), and 3 DESCRIBEs give a
  node, the L3 interfaces of a device and a subnet with its interfaces in Turtle; GraphDB's DESCRIBE gives the triples
  where the node is the object as well as those where it is the subject.
  Since 4.1.0 (2026-12-18, Hugo) their names and values are made up and name no lab: the devices node1 and node2, the
  host host1, the documentation prefixes 192.0.2.0/24 and 198.51.100.0/24, VLAN 999, POLICY-A. Every text that gives
  them to the model says so. Until then they were campus_small's, whose addresses, routes, segments, QoS and zone
  policies campus_medium and campus_large hold as well, and seven of them were the queries that find a fault of the
  bench (an interface down, twice, a discard route, a next hop no interface holds, a blocking rule, a hook, a
  detached ruleset): those seven are gone. `tests/test_kg_sparql_full.py` checks each as written (the check, and no
  node, address or zone of any topology of the bench, `tests/fictional.py`), then runs it on campus_small's healthy
  graph with campus_small's names and values in place of the made-up ones (`fictional.instantiate`), in rdflib and on
  GraphDB: each finds something there but the two on MLAG, which campus_small has not, and which follow the mappings
  that write it.
- One ShEx shape per class (44 classes), from a VoID description [sparql.py](sparql.py) writes: the `rdfs:domain`
  and `rdfs:range` of [the ontology](ontology/ontologyMultiLayers.ttl), `owl:unionOf` unfolded and superclasses
  inherited, the named inverses left out, merged with what campus_small's healthy graph holds. A label and a
  `:factKind` are claimed for a class the healthy graph has no node of only: one it has nodes of carries what they
  carry, so `?policy a :ZonePairPolicy ; rdfs:label ?name` is a warning (no ZonePairPolicy, no MACTableEntry has a
  label). A query is checked against that, and against what the last build holds.
- [examples/network_update_examples.ttl](examples/network_update_examples.ttl): 9 updates
  (`sh:SPARQLUpdateExecutable`, `sh:update`), one per form of a change: a value replaced (a value matched in the
  WHERE, whatever it is), two values replaced in one update, a value added to a predicate that holds several, a link
  added, a node created complete as its siblings are, a node deleted, a node created linked to the node it belongs
  to, a node copied from a sibling (`INSERT … WHERE`), a linked node deleted. Their names and values are made up, as
  the query examples' are. Until 4.1.0 (2026-12-18, Hugo) they were 26 repairs, one per kind of repair the
  scenarios' faults call for, written with campus_small's IRIs: what the retrieval gave was the repair of each fault
  family. `tests/test_update_examples.py` checks each as written (the check of an update, no lab term), then, with
  campus_small's names and values in place of the made-up ones, run on the graph with the fault it then repairs
  (`INSTANCES`), that it passes every check of a write and gives back the healthy graph. The bench's faults stay
  there (`FAULTS`): `tests/test_graph_compile.py` checks that each compiles, from the graph the fault leaves to the
  healthy graph, to the native repair and its rollback, against device records that show the same fault.
  `search_sparql_update_examples` searches them alone; a one-line catalogue of every update is in the message before
  the first turn.

The index ([index.py](index.py)) holds them. sparql-llm's loader files each shape twice, under its class's label and
under its description, and a search keeps one hit per shape. A search filters on the document's type exactly, so a
query example is never answered for an update example. They are embedded with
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
prefixes, parse, a named inverse read backwards, `SERVICE`, then sparql-llm's validation, and the variables selected
and bound by nothing, the strings written as prefixed names and the patterns nothing links as warnings), which
`sparql.check` calls with this subject's vocabulary, [parse_errors.py](verifications/syntaxical/parse_errors.py),
what a text that does not parse is told (query and update), and sparql-llm's
[validate_sparql.py](verifications/syntaxical/validate_sparql.py), which since then also checks a step walked
backwards (`^:hostedOn`) as the triple it stands for.
[check_update.py](verifications/syntaxical/check_update.py) is the same check for `execute_sparql_update`
(episode step 4).
[verifications/structural](verifications/structural/) checks the graph an update leaves:
- [shacl.py](verifications/structural/shacl.py) loads the shapes once per process;
- [gate.py](verifications/structural/gate.py) keeps the baseline and judges each write against it;
- [axioms_to_shapes.py](verifications/structural/axioms_to_shapes.py) writes
  `shapes/axioms_generated_baseV2.ttl` from the ontology's disjointness axioms (`--check` says whether it is up to
  date, `--write` writes it again).

baseV2's label shape is checked natively instead of by pyshacl, with the same rule and message: through pyshacl
it took 12 of the 16 seconds of a check on campus_small. A check now costs each write, on the graph built from a
`before_sut` read (2026-12-10, one CPU of a laptop-class VM):

| lab | triples | one check |
|---|---|---|
| campus_small | 2,587 | 5 to 6 s |
| campus_medium | 3,383 | 6.3 s |
| campus_large | 4,629 | 8.5 s |

None of the three graphs breaks a shape of the ontology. The compiler's shapes were added after that measure
(2026-12-12): campus_small's graph conforms to them (tests/test_structural_gate.py), and every DHCP subnet of the
three labs' healthy configurations has a subnet-id and reservations. `shapes/SOURCES.json` names where each shape
file copied from NetworkManagementOntology comes from, with its sha256; `compiler_baseV2.ttl` is this subject's own.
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
| — | `KG_SPARQL_FULL_SHACL` | on (`off` turns the structural gate off, for an ablation) |
| — | `KG_SPARQL_FULL_MAX_WRITE_TRIPLES` | 80 |
| — | `KG_SPARQL_FULL_MAX_WRITE_SUBJECTS` | 12 |

The others are KG_full_context's, under `KG_SPARQL_FULL_`.

## Offline bench

[scripts/check_graph_repairs_offline.py](../../scripts/check_graph_repairs_offline.py) checks the graph route
against recorded faults, without a lab, a model or GraphDB. For each judge result, it:
1. builds the graph the subject would have started from (the judge's `before_sut` read);
2. writes the perfect edit, that graph's difference from the healthy graph in configuration facts;
3. runs the edit through `execute_sparql_update`'s checks;
4. compiles it as `apply_graph_to_network` would;
5. compares the plan with the restore commands of the fault the judge injected.

```bash
.venv/bin/python scripts/check_graph_repairs_offline.py reports/manual --json /tmp/bench.json
```

On the 6 recorded campus_small episodes (2026-12-10), all 6 plans are exactly the fault's restore commands:

| family | episodes | edit kept | compiled | exact |
|---|---|---|---|---|
| connectivity.disable_interface | 2 | 2 | 2 | 2 |
| connectivity.remove_ip | 4 | 4 | 4 | 4 |

The healthy graph is `examples/campus_small_healthy`, built from another deployment of the lab. The MAC addresses
containerlab draws at each deployment differ there (168 triples), and the bench sets them aside by name.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_full
```

They need no lab, no model and no GraphDB: GraphDB is an rdflib graph behind httpx's `MockTransport`, the embedding a
bag of words, the pipeline the healthy Turtle. The devices are campus_small's recorded reads
([tests/fixtures](tests/fixtures/), without keys or password hashes): an episode test edits the graph, previews,
applies, validates and submits against them, with the real compiler
([tests/test_graph_only_episodes.py](tests/test_graph_only_episodes.py)). The compiler's own suite is in
[graph_management/kg2network/tests](graph_management/kg2network/tests/). `tests/test_graphdb.py` also runs every example on a real GraphDB when
one answers with the repository (`KG_SPARQL_FULL_TEST_GRAPHDB_URL`, `KG_SPARQL_FULL_TEST_GRAPHDB_REPOSITORY`), and checks it
finds what rdflib finds.
