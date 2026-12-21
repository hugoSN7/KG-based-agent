# KG_sparql_simple_multiagent

[KG_sparql_simple](../KG_sparql_simple/) with the repair split between three agents, as
[KG_sparql_full_multiagent](../KG_sparql_full_multiagent/) splits KG_sparql_full's:

- an **orchestrator** that gets the judge's task, validates, applies the graph to the network and submits;
- a **reader** that queries the simple graph in SPARQL;
- a **writer** that changes it.

The orchestrator asks the other two in natural language and reads their answers in natural language. The tokens of all
three agents are counted in the record.

`KGSparqlSimpleMultiAgent` ([agent.py](agent.py)) is `KGSparqlSimpleAgent` with KG_sparql_full_multiagent's two mixins
in front (`MultiAgentAdapterMixin`, `MultiAgentMixin`). The three agents, their tools, a request's bounds, the system's
note after each writer answer, and the record (`execution.agents`, `agent` on every row, `delegations`) are therefore
the ones [KG_sparql_full_multiagent's README](../KG_sparql_full_multiagent/README.md) describes. The graph is
KG_sparql_simple's: it is rewritten in simpleV2, loaded, checked at each write and applied as KG_sparql_simple does it.

What differs from KG_sparql_full_multiagent is the wording:

| KG_sparql_full_multiagent | here |
|---|---|
| the orchestrator's prompt names baseV2's nodes (`:L1Interface_<device>_<interface>`) | it names the simple graph's eight types of object and their ids (`d:<device>:<interface>`) |
| the reader's and the writer's `# Ontology`: KG_sparql_full's baseV2 in sentences | KG_sparql_simple's card of the eight types (`{BASE_SECTION:Ontology}`) |
| the reader's `# Reading the graph` and the writer's rules: baseV2's | the simple graph's (`:name` within a device, `:id` for a device, `:next_hop` as a bare address, no inverses) |
| a write refused for a node the graph does not hold ends "Query the node's IRI first", which the writer reads as sending it back to the orchestrator for the node's IRI (`WRITER_WORDS`, since 1.1.0) | KG_sparql_simple's ends "Query its IRI first", read the same way for the object's IRI |
| query and update examples, class schemas: KG_sparql_full's | KG_sparql_simple's, written on the simple graph (made-up names and values since 1.2.0, KG_sparql_simple 4.1.0) |
| repository `network-kg-sparql-multiagent`, index in `sut/KG_sparql_full_multiagent/data/index` | repository `network-kg-sparql-simple-multiagent`, index in `sut/KG_sparql_simple_multiagent/data/index` |
| port 8023, variables `KG_SPARQL_FULL_MULTIAGENT_*` | port 8024, variables `KG_SPARQL_SIMPLE_MULTIAGENT_*` |

The orchestrator's `# Configuration compliance` section comes from KG_sparql_simple's prompt.

Every rule of KG_sparql_simple's `# Reading the graph` is in the reader's prompt, and every rule of its
`# Changing the graph` is in the writer's. The one exception is the sentence that sends the model to
`execute_sparql_update`, which the reader does not have. A test checks this, as KG_sparql_full_multiagent's does for
KG_sparql_full.

The rest works as in KG_sparql_full_multiagent:
- The orchestrator reads the message about the simple graph's build without its first line, which names the
  prefixes `:`, `d:` and the `# Ontology` section. That line is replaced by one that says the reader and the writer
  handle the graph. The reader and the writer keep the original line.
- The report ([scripts/generate_report.py](../../scripts/generate_report.py)) splits each request: the agent's model
  time goes to `reflection_seconds` (`reflection_by_agent`), and its calls each go to their own phase.

## GraphDB

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates the four repositories, network-kg-sparql-simple-multiagent among them
```

## Running it

```bash
.venv/bin/python -m sut.KG_sparql_simple_multiagent.a2a_server \
  --port 8024 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `KG_SPARQL_SIMPLE_MULTIAGENT_DELEGATE_MAX_TURNS` | 20 |
| `--graphdb-url` | `KG_SPARQL_SIMPLE_MULTIAGENT_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_SIMPLE_MULTIAGENT_GRAPHDB_REPOSITORY` | `network-kg-sparql-simple-multiagent` |
| — | `KG_SPARQL_SIMPLE_MULTIAGENT_INDEX_DIRECTORY` | `sut/KG_sparql_simple_multiagent/data/index` |

The other settings are KG_sparql_simple's, under `KG_SPARQL_SIMPLE_MULTIAGENT_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_simple_multiagent
```

[tests/test_simple_multiagent.py](tests/test_simple_multiagent.py) uses KG_sparql_simple's stand-ins and
KG_sparql_full_multiagent's scripted agents. It covers:
- the prompts on the simple graph, and the rules they keep from KG_sparql_simple's prompt;
- the tools each agent is given;
- the messages each agent reads, and a second request that knows the writes kept;
- a whole episode on the simple graph, with the three agents' tokens summed;
- the configuration.

A request's turn limit, a reply with no words and a failing agent are covered by KG_sparql_full_multiagent's tests,
since that code is shared.
