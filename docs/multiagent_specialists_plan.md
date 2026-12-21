# Domain specialists for the multi-agent SPARQL subjects

Status, 2026-12-21: stages 0 and 1 are implemented and tested. Stages 2 to 4 are planned: each waits for the campaign
of the stage before it. One smoke episode of `KG_sparql_full_specialists` has run on a lab (below); no campaign yet.

## Why

`KG_sparql_full_multiagent` and `KG_sparql_simple_multiagent` split the repair between three agents: an orchestrator,
one general reader and a writer. The sparql01 to sparql03 campaigns (Qwen3.5-9B with thinking, campus_small, seed 9,
3600 s per episode) put their limit in the reading of the graph:

| Finding (sparql02, sparql03) | Figure |
|---|---|
| unrepaired episodes that end on the budget, sparql03 | 27 of 28 (full), 22 of 25 (simple) |
| share of the model's time spent in the reader | 77 to 78 % |
| model calls per reader request, requests per episode | 8 to 10, 16 to 29 |
| SPARQL queries that do not parse | 32 % (full), 23 to 24 % (simple); refused by the store: mostly GROUP BY (165 of 292) and BIND (74) |
| main cause of failure on the basic scenarios | "fault not found" (7 of 9, 5 of 7): IPv4 forwarding (`ipForwarding`), forward filter, MTU, blackhole route, ruleset reached by a jump |
| the reader sees the fault in its rows and leaves it out of its answer | `wrong_routing_table.m2`, `disable_interface+disable_routing.m1` |
| combined scenarios | one application repairs one fault, and the others are not found before the budget ends (16 faults repaired in episodes that ran out of budget) |
| complementary strengths | graph: zones, DHCP; baseline: interfaces, forwarding, `drop_traffic` |

The plan replaces the general reader with **domain specialists**, each limited to one domain of its subject's own
ontology (baseV2 for full, simpleV2 for simple), the orchestrator choosing which to ask. The specialists' context may
change, and generic SPARQL query tools may be added (paths that link distant facts of the graph, for example). Each
improvement is a new pair of subjects.

Rules every stage keeps:

- a tool exposes stored facts and never computes the diagnosis: no "which device holds this address", no forwarding
  simulation;
- the examples stay made up, with no repair recipe (KG_sparql 4.1.0);
- a subject differs from the one before it by one change, so that a campaign measures that change;
- no lab runs without Hugo's agreement, and one campus lab at a time.

## The domains

The split is the graph build's own, one Turtle file per layer (`generate_rml_L1.py` ... `generate_rml_software.py`,
`instances_<layer>.ttl`), the one kg_layer_agentic_ai's tools followed. L1 and L2 share a specialist, so that a 9B
orchestrator chooses among five read tools. The Device, its operating system and where a fact comes from (`factKind`,
`fact_kind`) are anchors every domain reads.

| Domain | baseV2 classes | simpleV2 types and keys |
|---|---|---|
| `interfaces` (L1, L2) | PhysicalChassis, L1Interface, L2Interface, VLANid, MlagId, MLAGDomain, MACAddress, MACTable, MACTableEntry | MLAG, MACEntry; Interface `admin_status`, `mtu`, `mode`, `vlans`, `vlan`, `bound_to`, `cabled_to`, `mac`, `mlag_id`; Device `mlag`, `arp_table` |
| `routing` (L3) | L3Interface, Subnet, Routing_Table, Route, ARPTable, ARPEntry; Device `ipForwarding` | Route, VRF, ARPEntry; Interface `admin_status`, `vlan`, `bound_to`, `addresses`, `vrf`; Device `ip_forwarding`, `vrfs`, `arp_table` |
| `filtering` (L4) | SecurityZone, ZonePairPolicy, HookPolicy, RulesetApplication, FirewallRuleset, FirewallRule, AddressObject, AddressGroup, NetworkGroup, PortObject, NATRule, NATAction | Zone, Ruleset, Rule, Application, NATRule, `nm:AddressObject`, `nm:NetworkGroup`; Interface `zone` |
| `services` | NetworkService, DHCPService, DNSService, DHCPPool, DHCPStaticMapping, NetworkProcess, ForwardingL2, TrafficFiltering | DHCPPool, StaticMapping, Service; Device `services`, `processes` |
| `qos` | QoSRule, Discriminant, Priority, TransmitRate, ShapingRate, QoSProtocol | QoSRule, Match; Interface `shaping_rate` |

A relation's sentence for one pair of classes belongs to the domain of each end. So a relation that crosses a boundary
(`interfacePartOfZone`, `activatedOnL2`, `boundToL2`, `routeExitInterface`) is read by both domains: the specialist
follows the link to name the object at the other end, and that object's values are the other domain's to read. A test
checks that every class, relation, type and key of the ontologies shipped has a home, and that every sentence of the
`# Ontology` sections reaches a domain.

Two changes from the table first drafted: ForwardingL2 and TrafficFiltering are services, not interfaces and filtering,
because the build writes them with the processes a device runs (`generate_rml_software.py`). And the simple graph keeps
two baseV2 classes as they are, `nm:AddressObject` and `nm:NetworkGroup` (the address objects a rule names), whose
schemas went to every domain until they were placed in filtering.

## The series of subjects

The ports 8017 to 8026 were taken (8026 is KG_perfect_tools), so the series starts at 8027. Each subject has a GraphDB
repository of its own.

| Stage | Subjects | Ports | Repositories | The one change from the stage before | Status |
|---|---|---|---|---|---|
| 1 | `KG_sparql_full_specialists`, `KG_sparql_simple_specialists` | 8027, 8028 | `network-kg-sparql-specialists`, `network-kg-sparql-simple-specialists` | the one reader becomes five domain specialists, the same writer | implemented |
| 2 | `KG_sparql_full_specialists_paths`, `KG_sparql_simple_specialists_paths` | 8029, 8030 | `network-kg-sparql-specialists-paths`, `network-kg-sparql-simple-specialists-paths` | three generic graph tools for each specialist, and a sixth agent, `paths`, that links the domains | planned |
| 3 | `KG_sparql_full_specialists_writers`, `KG_sparql_simple_specialists_writers` | 8031, 8032 | `network-kg-sparql-specialists-writers`, `network-kg-sparql-simple-specialists-writers` | one writer per domain, its writes kept to its domain | planned |
| 4 | `KG_sparql_full_specialists_parallel`, `KG_sparql_simple_specialists_parallel` | 8033, 8034 | `network-kg-sparql-specialists-parallel`, `network-kg-sparql-simple-specialists-parallel` | the orchestrator sends several read requests at once | planned |

Beside the series, one pair changes the specialists' model rather than their tools: `KG_sparql_full_specialists_qwen27b`
and `KG_sparql_simple_specialists_qwen27b` (ports 8035, 8036, repositories `network-kg-sparql-specialists-qwen27b`,
`network-kg-sparql-simple-specialists-qwen27b`) are stage 1's subjects with the five specialists always on a
Qwen3.8-27B, as KG_perfect_tools puts KG_sparql_simple_multiagent's reader on it. The orchestrator and the writer stay on
the run's model. Implemented 2026-12-21; no campaign yet.

## Stage 0: infrastructure (done)

No new behaviour: the existing subjects behave as before, and their tests pass unchanged.

**0a. sparql03's code.** KG-based-agent's SPARQL subjects lagged those sparql03 ran (in ibn-agentic-ai-eval, branch
sparql-agent). Two commits were ported from there:

- `028652193d`: the made-up examples, KG_sparql_full and KG_sparql_simple 4.1.0, the two multi-agent subjects 1.2.0;
- `ca29d87cb3`: a query's schema check no longer repeats the same check, which stalled the validator
  (`verifications/syntaxical/validate_sparql.py`).

The parts of `028652193d` for full_baseline and full_baseline_multiagent were not ported: the specialists do not
depend on them. KG_perfect_tools copies KG_sparql_simple_multiagent's reader and writer prompts, and a test wants them
equal: its copies were updated with them, and its version raised to 1.1.0.

**0b. Delegation to any number of agents** (`sut/common/langchain/delegation.py`). The agents a subject's orchestrator
hands requests to are the roles of its `agent_tool_sets` other than the orchestrator (`delegate_roles`), no longer the
reader and the writer written out. A subject whose agents share a prompt template fills it in `agent_prompt_text`. How
the orchestrator reads of an agent that gave no answer (`agent_name`: "the routing specialist") is a method too. The
three-agent subjects list orchestrator, reader and writer, so nothing changes for them.

The web interface needed no change: its agent frames are made for each agent the subject's log names
(`webui/static/sut_log.js`, `AgentPanes`), so the catalog has no `agents` field. The report
(`scripts/generate_report.py`) gives each domain a colour, and files a request to an agent as a graph call whatever its
name, since `read_qos` and `read_services` are also the names of kg_layer_agentic_ai's graph reads, which it still
knows.

**0c. The domains** (`sut/KG_sparql_full_specialists/domains.py`): the table above for both ontologies. KG_sparql_full's
verbalizer (`sut/KG_sparql_full/ontology/verbalize.py`) takes two optional filters, one on a relation's sentence for a
pair of classes and one on a class's, so that a specialist's `# Ontology` is written in the same sentences as the whole
section. Without a filter its output is unchanged. For simpleV2, KG_sparql_simple's card of the eight types is cut by
type, and the Device and Interface bullets sentence by sentence, by the key each sentence starts with.

**0d. Retrieval kept to a domain.** `Index.search` (`sut/KG_sparql_full/index.py`) takes an optional `keep` filter on
the stored document. A query example is a domain's when its query uses a term of the domain, or only anchors' terms (a
node named by its id counts as its class); a class schema is a domain's when its class is the domain's or an anchor.
Nothing is labelled by hand.

## Stage 1: read specialists (done)

`sut/KG_sparql_full_specialists/` and `sut/KG_sparql_simple_specialists/`; the second imports the first, as
KG_sparql_simple_multiagent imports KG_sparql_full_multiagent. Two mixins (`SpecialistsAdapterMixin`,
`SpecialistsMixin`) build on the multi-agent subjects' (`MultiAgentAdapterMixin`, `MultiAgentMixin`), whose build,
working copy, application, writer and record they keep.

- **The orchestrator** has `read_interfaces`, `read_routing`, `read_filtering`, `read_services` and `read_qos`, then
  `write_knowledge_graph`, `apply_graph_to_network`, `execute_validation` and `submit_result`. Each read tool's
  description says what its domain holds. Its prompt is the multi-agent subject's, with one line per specialist under
  `# Your agents`; at the repair's step 2 it asks the specialist of each layer a failing path crosses.
- **Each specialist** has the reader's three tools. One template, `prompts/agents/specialist.txt`, is filled per
  domain, so that five copies cannot drift: its tool, its domain's paragraph (`prompts/agents/domains/<domain>.txt`,
  which says what the domain holds and nothing of a fault), the other four specialists and their domains, the reader's
  `# Reading the graph`, how to answer, and its domain's `# Ontology`. Before each request it is handed the graph's
  state, then the query examples and class schemas of its domain closest to the request (6 and 4, the reader's
  numbers).
- **Its answer is an inventory**, against the fault seen and then left out: for each object of its domain the request
  is about, its device, its name, its id and every configuration value its domain gives it, not only those the request
  names; then what it looked for and did not find. A request outside its domain is answered with the specialist to ask.
- **The writer** is the multi-agent subject's, its prompt word for word. Its refusals send the orchestrator to "have a
  specialist check".
- **The record**: `execution.agents` for each of the seven agents, `token_usage` and `llm_calls` summed over them;
  each row of `ani_operations` names its agent; `delegations[]` keeps, for a specialist's request, what was retrieved
  and for which domain; `graph_tool_access.domains` each domain's tool and classes.

Prompt sizes, in characters, against the multi-agent reader's 27 100 (full) and its simple counterpart:

| | interfaces | routing | filtering | services | qos | whole section |
|---|---|---|---|---|---|---|
| baseV2 `# Ontology` part | 6 653 | 7 309 | 7 391 | 4 118 | 3 525 | 20 299 |
| simpleV2 `# Ontology` part | 2 507 | 2 802 | 2 160 | 1 986 | 1 788 | 4 576 |
| full specialist's whole prompt | 15 798 | 16 454 | 16 536 | 13 263 | 12 670 | (reader: 27 147) |

Query examples each domain retrieves among (its own, plus those that use only anchors' terms):

| | interfaces | routing | filtering | services | qos | anchors only |
|---|---|---|---|---|---|---|
| KG_sparql_full (37) | 15 | 23 | 6 | 4 | 1 | 2 |
| KG_sparql_simple (39) | 12 | 16 | 6 | 4 | 1 | 9 |

The QoS and services specialists thus have few examples of their own. Adding examples would change the base subjects'
retrieval too (they share the examples files), so it is left for a decision of its own, outside this series.

Registration: `webui/catalog/architectures.py`, `scripts/graphdb_setup.py`, `sut/common/tests/test_subject_identity.py`,
`sut/common/tests/test_max_tokens_unlimited.py`, `webui/tests/test_validate_route.py`, README.md, RUNNING.md,
`webui/README.md`, and a README per subject.

Verification without a lab: `tests/test_domains.py` (both splits against the ontologies, the prompts and the examples
shipped) and the two subjects' tests (prompts, tools, an episode with scripted agents and every agent's tokens counted,
retrieval kept to a domain, a failing specialist, a refused write, settings and server), with the existing suites of the
SPARQL subjects, `sut/common`, `webui/tests` and `scripts/tests`.

Smoke episode, 2026-12-21 (`reports/manual/specialists-smoke/run2/`, not committed). Settings:
- `KG_sparql_full_specialists` on campus_small, `connectivity.wrong_routing_table.m2`, seed 9, 3600 s;
- `openrouter/qwen/qwen3.5-9b` with thinking on and no output limit (`--max-tokens none`);
- providers held to bf16 (`IBN_SUT_PROVIDER_ROUTING`, see RUNNING.md), since sparql03 ran bf16 on vLLM.

Outcome: repaired and verified by the oracle, 486 s in the subject. Where sparql03 ran `KG_sparql_full_multiagent` on
this scenario, it ended on the budget.

The fault was a discard route on the firewall. The orchestrator asked:
- the routing specialist 10 times, 43 model calls in all, about 4 per request against 8 to 10 for sparql03's reader;
- the interfaces specialist 4 times, 21 calls;
- the writer 3 times, 26 calls.

Two dry runs were refused by the compiler, and one apply was enough. 114 model calls in all, 1.59 M input tokens. The
readers took 54 % of the model time, against 77 to 78 % in sparql03, but OpenRouter does not serve at vLLM's speed, so
only the counts of calls compare.

Twice the routing specialist answered without running a query: it wrote one as text and gave results it made up. The
first of these answers listed four invented routes for the firewall and none to the server's subnet. From it the
orchestrator concluded a route was missing, and had the writer add one. The compiler refused that route at the dry run,
and nothing reached the network. The fault came out later, when a reply about the firewall's interfaces also listed its
routes with `routeDiscard`. The detour cost about 80 s, one writer request (20 calls) and two dry runs. One episode measures nothing. An earlier attempt (`specialists-smoke/`, run 1) was cut at its second turn
by the subject's default output limit of 400 tokens, before anything was read.

## Stage 2: generic graph tools and a `paths` agent (planned)

Three parametrized SPARQL tools for each specialist (`graph_tools.py`). They go through `_sparql_call`, `graph_lock`
and `graphdb.query`, are recorded as SPARQL reads and counted in the report's reading phase. Every value put into a
query is checked: an IRI in the vocabulary's namespace, a string escaped.

- **`describe_node(node, hops=1|2, classes=<domain>)`**: every triple where the node is the subject or the object, with
  each neighbour's class and label. It removes the trap of the inverse the graph never stores, and most of the
  hand-written queries that do not parse.
- **`find_nodes(text, classes=None)`**: the nodes whose id, label or a literal value contains the text, case ignored.
  It does no more than the shipped examples `who_has_ip` and `node_by_label` (KG_sparql_full) or `objects_by_text`
  (KG_sparql_simple). A borderline case under the rule "no
  which device holds this address": it is a text match the model chooses, with no inference.
- **`trace_relations(from, to, max_hops<=6, via_classes=None)`**: the shortest chains of stored object relations, in
  either direction, between two nodes, by a breadth-first walk of successive queries with a capped `VALUES` frontier;
  up to 3 chains of triples. It links distant facts (an endpoint's port, the switch, the Subnet, the gateway
  interface, the zone). A literal is never an edge: it matches no next hop to an address and does no longest-prefix
  match, so it simulates no forwarding.

A sixth agent, **`paths`** (the orchestrator's `read_paths`), covers the whole ontology but only its relations, with
`trace_relations`, `describe_node`, `find_nodes` and `execute_sparql_query`. It answers "which objects link A to B,
domain by domain", and the orchestrator then hands each link to the specialist of its domain.

## Stage 3: a writer per domain (planned)

`write_<domain>` tools replace `write_knowledge_graph`. Each writer has its domain's part of the ontology, its domain's
rules from `# Changing the graph` (forwarding: `ipForwarding` and `routingAdminStatus` together; admin status on the
lowest layer), the nine generic update forms and its domain's schemas. A write whose delta (`_working.Delta`) touches a
subject outside the domain and the anchors is refused.

A change of separation, flagged: the domain writer gets `describe_node`, read-only, to copy a sibling node's values.
Today's writer reads no data. The reason: only 20 to 26 % of the writes are kept, and the compiler refuses incomplete
graphs (`graph_error`: a route with no next hop, a pool with no reservation).

## Stage 4: parallel requests (planned)

The orchestrator gets `ask_specialists(requests=[{specialist, request}, ...])`, at most 4 read requests at once, no
write. Each `Delegate.run` runs in its own thread and `contextvars.Context`, and `graph_lock` serializes the store. The
record adds a `parallel_group`. The aim is the elapsed time (the episodes that end on the budget). The gain will be
smaller when 12 lanes share the vLLM server, and the campaign will say how much.

## Campaign protocol (each stage, with Hugo's agreement)

sparql03's protocol: campus_small, seed 9, medium wording, Qwen3.5-9B with thinking, 3600 s, 20 basic and 20 combined
scenarios, one run each. Each new pair is compared with the pair before it. At stage 1, `KG_sparql_*_multiagent` 1.2.0
runs again in KG-based-agent to check parity with sparql03.

Measures: repairs, episodes that end on the budget, the readers' share of model time (summed over the reading roles),
calls per request, queries that do not parse, faults named and repaired in the combined scenarios, the post-repair kgfv
verdict. The campaigns' `analysis/tables.py` must sum the specialist roles where they read `agents.reader`.

A limit of fairness: `full_baseline_multiagent` has no specialists. A symmetric control (device readers by family of
commands, say) remains an option for later, outside this plan.
