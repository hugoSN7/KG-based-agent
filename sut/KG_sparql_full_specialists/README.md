# KG_sparql_full_specialists

[KG_sparql_full_multiagent](../KG_sparql_full_multiagent/) with its one **reader** replaced by five **specialists**,
each reading one domain of the baseV2 ontology. The **orchestrator** chooses which specialist to ask. The **writer** is
unchanged. This is stage 1 of [docs/multiagent_specialists_plan.md](../../docs/multiagent_specialists_plan.md): one
change from the multi-agent subject, so that a campaign measures that change.

`KGSparqlFullSpecialists` ([agent.py](agent.py)) is a subclass of `KGSparqlFullMultiAgent`. The build, the load into
GraphDB, the check of each query and each write, the working copy, the applications, the writer and the record are the
multi-agent subject's, and through it KG_sparql_full's. What five specialists change lives in two mixins
(`SpecialistsAdapterMixin`, `SpecialistsMixin`). [KG_sparql_simple_specialists](../KG_sparql_simple_specialists/)
applies the same mixins to KG_sparql_simple_multiagent.

| KG_sparql_full_multiagent | here |
|---|---|
| one reader, asked with `read_knowledge_graph(request)` | five specialists, asked with `read_interfaces`, `read_routing`, `read_filtering`, `read_services`, `read_qos` |
| the reader's prompt: the whole `# Ontology` section (about 20 300 characters) | one template, `prompts/agents/specialist.txt`, filled per domain: the domain's paragraph, the other four specialists, the domain's part of the ontology (3 500 to 7 400 characters) |
| the reader's retrieval: the 6 query examples and 4 class schemas closest to the request, among all | the same numbers, among the domain's only |
| the reader answers the values the request names | a specialist answers every value its domain gives each object the request is about |
| `execution.agents`: orchestrator, reader, writer | orchestrator, the five domains, writer |
| repository `network-kg-sparql-multiagent`, index in `sut/KG_sparql_full_multiagent/data/index` | repository `network-kg-sparql-specialists`, index in `sut/KG_sparql_full_specialists/data/index` |
| port 8023, variables `KG_SPARQL_FULL_MULTIAGENT_*` | port 8027, variables `KG_SPARQL_FULL_SPECIALISTS_*` |

## The domains

The split is the graph build's own, one Turtle file per layer (`generate_rml_L1.py` ... `generate_rml_software.py`),
with L1 and L2 read by one specialist so that the orchestrator chooses among five read tools, not six. It lives in
[domains.py](domains.py), with the simple ontology's split.

| Domain | Tool | Classes of baseV2 |
|---|---|---|
| interfaces (L1, L2) | `read_interfaces` | PhysicalChassis, L1Interface, L2Interface, VLANid, MlagId, MLAGDomain, MACAddress, MACTable, MACTableEntry |
| routing (L3) | `read_routing` | L3Interface, Subnet, Routing_Table, Route, ARPTable, ARPEntry; a device's `ipForwarding` |
| filtering (L4) | `read_filtering` | SecurityZone, ZonePairPolicy, HookPolicy, RulesetApplication, FirewallRuleset, FirewallRule, AddressObject, AddressGroup, NetworkGroup, PortObject, NATRule, NATAction |
| services | `read_services` | NetworkService, DHCPService, DNSService, DHCPPool, DHCPStaticMapping, NetworkProcess, ForwardingL2, TrafficFiltering |
| qos | `read_qos` | QoSRule, Discriminant, Priority, TransmitRate, ShapingRate, QoSProtocol |
| anchors, every domain's | | Device, NetworkOS, ObservedState; `factKind`, `observedAt`, `osVendor`, `osVersion`, `runsOS` |

ForwardingL2 and TrafficFiltering are services because the build writes them with the processes a device runs
(`generate_rml_software.py`), not with its switching or its filtering.

**The ontology section.** Each specialist's `# Ontology` is written by KG_sparql_full's own verbalizer
(`sut/KG_sparql_full/ontology/verbalize.py`), given two filters (`domains.full_keep_pair`, `domains.full_keep_class`):

- a sentence about a class is kept when the class is the domain's or an anchor;
- a relation's sentence for one pair of classes is kept when either end is the domain's. So a relation between two
  domains is read by both: `interfacePartOfZone` (an L3 interface's zone) by routing and filtering. The specialist
  follows such a link to name the object at the other end, and that object's values are the other domain's to read;
- a relation a device holds as a value, which has no class at its other end, has its domain said by hand
  (`FULL_RELATION_DOMAINS`: `ipForwarding` is routing, the MLAG values are interfaces, `rateValue` is qos).

Without a filter, the verbalizer writes the prompt's section unchanged. A class or a relation added to baseV2 without a
home in `domains.py` fails the tests (`tests/test_domains.py`), since every class, relation and sentence must reach a
domain.

**The retrieval.** Before each request, a specialist is handed the query examples and class schemas closest to the
request, among those of its domain only (`domains.Partition.keep`, given to `Index.search` as `keep`):

- a query example is the domain's when its query uses a term of the domain, or only anchors' terms. A node named by
  its id (`:L3Interface_node1_eth8_998`) counts as its class;
- a class schema is the domain's when its class is the domain's or an anchor.

Of KG_sparql_full's 37 query examples, 2 use only anchors' terms and go to every domain. The others are routing's (23),
interfaces' (15), filtering's (6), services' (4) and qos' (1); an example that uses the terms of two domains goes to
both. So the QoS specialist is handed at most 3 examples, where the reader was handed 6. Its tools
`search_sparql_examples` and `search_sparql_classes` still search all of them.

## The agents

| Agent | Tools | Prompt | What it reads before it starts |
|---|---|---|---|
| orchestrator | `read_interfaces`, `read_routing`, `read_filtering`, `read_services`, `read_qos`, `write_knowledge_graph`, `apply_graph_to_network`, `execute_validation`, `submit_result` | KG_sparql_full_multiagent's, written for five specialists: one line per specialist with its domain (`{DOMAIN_SPECIALISTS}`); at the repair's step 2, ask the specialist of each layer a failing path crosses | the task, and the message about the graph's build, which names the five read tools |
| each specialist | the reader's: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query` | `prompts/agents/specialist.txt`, filled for its domain: its tool, its domain's paragraph (`prompts/agents/domains/<domain>.txt`), the other specialists and their domains, the reader's `# Reading the graph`, how to answer, its domain's `# Ontology` | which graph the store holds and its changes not yet applied, the query examples and class schemas of its domain closest to the request, then the request |
| writer | KG_sparql_full_multiagent's | KG_sparql_full_multiagent's, word for word (a test checks it) | KG_sparql_full_multiagent's |

A specialist's answer is an inventory: for each object of its domain the request is about, its device, its name, its
id, and every configuration value its domain gives it, not only those the request names; then what it looked for and
did not find. A request outside its domain is answered with what lies in its own and the specialist to ask for the
rest. The sparql campaigns had the reader see a fault in its rows and leave it out of its answer
(`wrong_routing_table.m2`, `disable_interface+disable_routing.m1` in sparql02); the inventory asks for every value of
the domain instead.

The words the orchestrator and the writer read that named the reader name the specialists here: the header of the
graph's message (`ORCHESTRATOR_HEADER`), the tools in the build's and the apply's messages (`ORCHESTRATOR_WORDS`), the
descriptions of `write_knowledge_graph` and `apply_graph_to_network` (`specialists_descriptions`), and the writer's
refusals, which send the orchestrator to "have a specialist check" (`WRITER_WORDS`). A specialist that gives no answer
is named "the routing specialist" in what the orchestrator reads (`agent_name`).

## The record

As KG_sparql_full_multiagent's, with seven agents:

- `execution.agents.<role>` for the orchestrator, each domain and the writer, in that order: requests, model calls,
  tokens, model seconds, tools, prompt size. `token_usage` and `llm_calls` are the sums over all seven;
- each row of `ani_operations` names its agent (`agent`: `routing`, `writer`, ...), and each request's row its
  `delegation`;
- `delegations[]`: each request, with its agent and, for a specialist, what was retrieved and for which domain
  (`retrieved.domain`);
- `graph_tool_access.agents` (each agent's tools) and `graph_tool_access.domains` (each domain's tool and classes).

`scripts/generate_report.py` files every request to an agent as a graph call, whatever its name: `read_qos` and
`read_services` are the names of kg_layer_agentic_ai's graph reads, which the report still knows.

## Running

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py --repository network-kg-sparql-specialists
.venv/bin/python -m sut.KG_sparql_full_specialists.a2a_server --api-base ... --model ...
```

The server takes KG_sparql_full_multiagent's flags (`serving.parse_args`), `--delegate-max-turns` included (the turns of
one request of a specialist or of the writer, 20 by default). It builds its retrieval index under `data/index` at the
first start. `--dry-run` checks neither GraphDB nor the index.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_full_specialists
```

`test_domains.py` checks both splits against what KG_sparql_full and KG_sparql_simple ship: every class, relation, type
and key has a home, every sentence of the `# Ontology` sections reaches a domain, every query example and class schema
is retrieved by a domain, and every domain has examples of its own. `test_full_specialists.py` runs the subject with a
scripted model for each agent, the harness of KG_sparql_full_multiagent's tests: the prompts, each agent's tools, an
episode with every agent's tokens counted, the retrieval kept to a domain, a failing specialist, a refused write, the
settings and the server.

## Versions

- 1.0.0 (2026-12-21, Hugo): KG_sparql_full_multiagent 1.2.0 with five specialists in place of its reader.
