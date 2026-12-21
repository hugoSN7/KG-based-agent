# KG_sparql_simple_specialists

[KG_sparql_simple_multiagent](../KG_sparql_simple_multiagent/) with its one **reader** replaced by five
**specialists**, each reading one domain of the simple ontology (simpleV2), as
[KG_sparql_full_specialists](../KG_sparql_full_specialists/) replaces KG_sparql_full_multiagent's. Stage 1 of
[docs/multiagent_specialists_plan.md](../../docs/multiagent_specialists_plan.md), on the simple graph.

`KGSparqlSimpleSpecialists` ([agent.py](agent.py)) puts KG_sparql_full_specialists' two mixins (`SpecialistsMixin`,
`SpecialistsAdapterMixin`) before KG_sparql_simple_multiagent's agent and adapter. The graph is the simple one, built,
loaded, checked at each write and applied as KG_sparql_simple does it. The orchestrator, the five specialists, their
tools, the retrieval kept to a domain, the writer and the record are KG_sparql_full_specialists' (see its README).

| KG_sparql_simple_multiagent | here |
|---|---|
| one reader, asked with `read_knowledge_graph(request)` | five specialists: `read_interfaces`, `read_routing`, `read_filtering`, `read_services`, `read_qos` |
| the reader's prompt: KG_sparql_simple's whole card of the eight types (about 4 600 characters) | `prompts/agents/specialist.txt`, filled per domain, with the domain's part of the card (1 800 to 2 800 characters) |
| repository `network-kg-sparql-simple-multiagent` | repository `network-kg-sparql-simple-specialists` |
| port 8024, variables `KG_SPARQL_SIMPLE_MULTIAGENT_*` | port 8028, variables `KG_SPARQL_SIMPLE_SPECIALISTS_*` |

## simpleV2's split

The eight types are not split by layer: a Device and an Interface hold keys of several domains. So the split is by
type and, for those two, by key ([domains.py](../KG_sparql_full_specialists/domains.py)):

| Domain | Types | Keys of a Device or an Interface |
|---|---|---|
| interfaces | MLAG, MACEntry | `admin_status`, `mode`, `vlans`, `vlan`, `bound_to`, `mac`, `mlag_id`, `cabled_to`; a device's `mlag`, `arp_table` |
| routing | Route, VRF, ARPEntry | `admin_status`, `vlan`, `bound_to`, `addresses`, `vrf`; a device's `ip_forwarding`, `vrfs`, `arp_table` |
| filtering | Zone, Ruleset, Rule, Application, NATRule; baseV2's AddressObject and NetworkGroup, which the simple graph keeps as they are (`nm:`) | `zone` |
| services | DHCPPool, StaticMapping, Service | a device's `services`, `processes` |
| qos | QoSRule, Match | `shaping_rate` |
| anchors | Device, OS, Interface | `fact_kind`, `os`, the first sentence of each bullet |

A specialist's `# Ontology` is KG_sparql_simple's section cut this way (`domains.simple_section`): the paragraphs every
domain reads, the bullets of its types, and the sentences of the Device and Interface bullets that start with a key of
its own or every domain's. A sentence that starts with a key `domains.py` does not place fails loudly, as does a bullet
of a type it does not place.

Of KG_sparql_simple's 39 query examples, 9 use only anchors' terms and go to every domain; the others are routing's
(16), interfaces' (12), filtering's (6), services' (4) and qos' (1).

## The prompts

- `prompts/default.txt`, the orchestrator's: KG_sparql_simple_multiagent's, written for five specialists as
  KG_sparql_full_specialists' is written from KG_sparql_full_multiagent's (the same edits).
- `prompts/agents/specialist.txt`: KG_sparql_full_specialists' template, its `# Reading the graph` taken from
  KG_sparql_simple_multiagent's reader, and its answer naming each object by its IRI (`d:<device>:<interface>`).
- `prompts/agents/writer.txt`: KG_sparql_simple_multiagent's, word for word (a test checks it).
- `prompts/agents/domains/<domain>.txt`: KG_sparql_full_specialists' paragraphs. They say what each domain holds
  in words, not in either ontology's terms.

## Running

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py --repository network-kg-sparql-simple-specialists
.venv/bin/python -m sut.KG_sparql_simple_specialists.a2a_server --api-base ... --model ...
```

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_simple_specialists
```

They cover what the simple ontology changes: the specialists' prompts read the simple graph, each with its domain's part
of the card; the orchestrator's tools; an episode on the simple graph with every agent's tokens counted and the
retrieval kept to simpleV2's split; the settings and the server. The split itself is checked by
KG_sparql_full_specialists' `tests/test_domains.py`.

## Versions

- 1.0.0 (2026-12-21, Hugo): KG_sparql_simple_multiagent 1.2.0 with five specialists in place of its reader.
