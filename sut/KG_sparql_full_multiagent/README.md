# KG_sparql_full_multiagent

[KG_sparql_full](../KG_sparql_full/) with the repair split between three agents: an **orchestrator**, a **reader**
and a **writer**. The orchestrator gets the judge's task. It validates, applies the graph to the network and submits,
but it never reads or changes the knowledge graph itself. To read the graph it asks the reader, and to change it it asks
the writer. Each request is written in natural language, and each answer comes back in natural language. The tokens of
all three agents are counted in the record.

`KGSparqlFullMultiAgent` ([agent.py](agent.py)) is a subclass of `KGSparqlFullAgent`. Everything KG_sparql_full does
with the graph happens here in the same way: the build, the load into GraphDB, the check of each query and each write,
the working copy, the applications and their rebuilds. What three agents change lives in two mixins
(`MultiAgentAdapterMixin`, `MultiAgentMixin`). [KG_sparql_simple_multiagent](../KG_sparql_simple_multiagent/) applies the
same mixins to KG_sparql_simple.

| KG_sparql_full | here |
|---|---|
| one model with eight tools | three agents, each with its own tools (below) |
| one prompt, `prompts/default.txt` | three prompts: `prompts/default.txt` (orchestrator), `prompts/agents/reader.txt`, `prompts/agents/writer.txt` |
| the query examples and class schemas retrieved once, before the first turn | retrieved again for each request, from the request's text: query examples for the reader, update examples for the writer |
| `token_usage` and `llm_calls`: the model's | the sums over the three agents, with each agent's own figures under `execution.agents` |
| repository `network-kg-sparql`, index in `sut/KG_sparql_full/data/index` | repository `network-kg-sparql-multiagent`, index in `sut/KG_sparql_full_multiagent/data/index` |
| port 8021, variables `KG_SPARQL_FULL_*` | port 8023, variables `KG_SPARQL_FULL_MULTIAGENT_*` |

## The three agents

| Agent | Tools | Prompt | What it reads before it starts |
|---|---|---|---|
| orchestrator | `read_knowledge_graph(request)`, `write_knowledge_graph(request)`, `apply_graph_to_network`, `execute_validation`, `submit_result` | the task, how to ask its two agents, the seven repair steps, a summary of what a write may do, KG_sparql_full's `# Configuration compliance` | the task, and the message about the graph's build (device names, the lab nodes it leaves out). No ontology and no examples. |
| reader | `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query` | how to read the graph (KG_sparql_full's bullets), how to answer, KG_sparql_full's `# Ontology` | which graph the store holds and its changes not yet applied, the query examples and class schemas closest to the request, then the request |
| writer | `search_sparql_update_examples`, `search_sparql_classes`, `execute_sparql_update` | the graph's terms, the rules of an update, how to answer, KG_sparql_full's `# Ontology` | the same graph state, every write it has kept so far with the update that undoes it, the closest update examples and class schemas, the list of every update example, then the request |

The reader's and the writer's prompts take their `# Ontology` section from KG_sparql_full's shipped prompt, and the
orchestrator's prompt takes `# Configuration compliance` from it, through a `{BASE_SECTION:<heading>}` token
(`compose_prompt`). When KG_sparql_full's prompt changes, these prompts change with it. The rules of its `# Reading the graph`
are in the reader's prompt, and those of its `# Changing the graph` in the writer's. The one exception is the sentence
that sends the model to `execute_sparql_update`. A test checks this. Each prompt names only its own
agent's tools, and a test checks this. The two agents' prompts sit in `prompts/agents/`, so `--prompt-variant` never
lists them.

The orchestrator reads the message about the graph's build without its first line as KG_sparql_full writes it, which
names the store's prefixes and a `# Ontology` section its prompt does not have. That line is replaced by one that says
the reader and the writer handle the graph (`ORCHESTRATOR_HEADER`, `orchestrator_text`). The reader and the writer keep
the original line, since their prompts do have that section.

The descriptions of the tools are KG_sparql_full's, rewritten for the agent that reads them (`delegated_descriptions`).
For example, the reader is told that the writer changes the graph, and the orchestrator is told that it has the graph
read and changed by its agents. The messages the orchestrator gets about the graph's build and rebuild, and the answers
of `apply_graph_to_network`, name `read_knowledge_graph` and `write_knowledge_graph` in place of the SPARQL tools.

Since 1.2.0 (2026-12-18, Hugo) the examples are KG_sparql_full 4.1.0's: made-up names and values, 9 forms of a
change where there were the repairs of the bench's faults, and no query example that looks for a fault. The reader's
and the writer's retrieved documents (`READER_DOCUMENTS`, `WRITER_DOCUMENTS`), the writer's prompt and the reader's
rule on the query examples say that their names and values are made up, none of them this network's.

### Two separations on purpose

- **The writer reads no data.** It has the class schemas and the update examples, but no query tool. Everything it
  knows about the graph's contents comes from the request. The orchestrator must therefore pass along the ids and
  current values the reader found (the prompts and the tool descriptions say so).
- **Only the orchestrator touches the network.** The writer changes the orchestrator's working copy of the graph.
  `apply_graph_to_network` stays with the orchestrator, as do the validations and the submission.

### What the writer changes

The node a write is for is the orchestrator's to give: its prompt has it give the writer each object's IRI as the
reader read it, and the writer's prompt tells it never to guess an IRI the request does not give. The writer's first
message names the devices of the graph and its user endpoints (the graph's build message, `DEVICES_LEAD` and
`OUTSIDE_LEAD`). A write that names a node the graph does not hold is refused (`unknown_node`, KG_sparql_full's
`write_policy`), with the closest names. Since 1.1.0, the writer reads the end of that refusal as sending it back to
the orchestrator, which gives the node's IRI as the reader read it (`WRITER_WORDS`), and not to one of the closest
names: before, it told the writer, which has no query tool, to query the IRI. In campaign_multi_agent-20261216T140445Z
(dhcp), the three closest names were the MAC addresses of other hosts.

[full_baseline_multiagent](../full_baseline_multiagent/README.md) follows the same rule with the names of the lab's
nodes: its orchestrator names each device to the writer by its node name, each of its agents reads the names of the
lab's nodes first (the orchestrator after its task), and a target that is no node of the lab is refused at the
staging, the refusal sending the writer back to the orchestrator. Its agents read the names alone, where these read the
devices apart from the user endpoints and the ports each endpoint is cabled to. [KG_sparql_simple_multiagent](../KG_sparql_simple_multiagent/) reads the same rewriting of
KG_sparql_simple's refusal.

## A request

`read_knowledge_graph` and `write_knowledge_graph` call `Delegate.run`
([sut/common/langchain/delegation.py](../common/langchain/delegation.py), shared with
[full_baseline_multiagent](../full_baseline_multiagent/README.md)):

- **Each request is a fresh conversation.** A `create_agent` graph is built for it, with the agent's system prompt,
  its tools and the three messages above. The agent does not remember earlier requests. The writer is still told which
  writes it kept before, through the graph state message.
- **It ends on a reply with no tool call**, and that reply's text is the answer. If a reply holds neither words nor a
  tool call, it is sent back once (`EmptyAnswerNudge`).
- **A request has at most `delegate_max_turns` model calls** (20). The last call is told to answer now, without tools.
  If it calls a tool anyway, the request ends with no answer, and the orchestrator reads
  `The reader gave no answer to this request within its 20 turns.` (`DelegateBounds`).
- **A model error ends the request, not the episode.** The orchestrator reads why the agent gave no answer.
- **The episode's budget is shared.** Past the deadline, the request raises `ExecutionBudgetExceeded`, which ends the
  episode as KG_sparql_full's budget end does.
- **The writer's answer ends with a note from the system:** the writes kept and refused for that request, and the
  graph's changes not yet applied to the network, as the working copy holds them:

  > [Recorded by the system, not written by the writer: 1 write(s) kept and 0 refused for this request. Your graph
  > holds 1 change(s) not yet applied to the network:
  > - :L1Interface_firewall_eth1 modified: :interfaceAdminStatus]

  The orchestrator does not have to trust the writer's own account to know what changed.
- **An accepted write's `next` tells the writer to finish the request and answer** (`WRITER_NEXT`). In KG_sparql_full,
  that `next` told the model to preview and apply, which is the orchestrator's job here.

## The tokens

The reader's and the writer's graphs run in an empty `contextvars.Context`. The orchestrator's callbacks and graph
configuration therefore never reach them, and each of their model calls is counted once, by their own
`RunUsageCallback`. These counts are summed per agent over the episode (`AgentUsage`). The report then sets:

- `execution.token_usage` (input, output, total) and `execution.llm_calls`: the sums over the three agents, which the
  judge and the web interface read;
- `execution.model_seconds`: the sum as well;
- `execution.agents.<agent>`: each agent's `llm_calls`, `token_usage`, `model_seconds`, tools and prompt length. For
  the reader and the writer, it also holds `requests` and their `model_turns`, numbered over the episode, each with its
  `request` and its `turn_in_request`;
- `execution.model_turns`: the orchestrator's turns only. The rows of `ani_operations` are attributed to those turns:
  the turn that made a request also gets the rows its agent made.

## The record

- Every row of `ani_operations` names the agent that made it (`agent`: `orchestrator`, `reader` or `writer`). The
  server log prints it as well (`3. reader execute_sparql_query ...`).
- Each request is a row of its own (`read_knowledge_graph`, `write_knowledge_graph`, category `tool`), filed after the
  rows its agent made. Its `delegation` holds the agent, the request number, the agent's model calls and tokens for
  that request, the indexes of its rows, whether the turn limit was reached, and, for the writer, the writes kept,
  refused and pending.
- `delegations` (at the top level of the report) holds every request with its text, its answer (the first 4,000
  characters), and the documents retrieved for it.
- `graph_tool_access.agents` gives each agent's tools.
- `model_parameters.delegate_max_turns` holds the turn limit.

The trace in the server log labels each of the two agents' model calls: `SUT model response [reader]`.

The report ([scripts/generate_report.py](../../scripts/generate_report.py)) splits each request instead of counting it as
one graph call:
- in `time_by_phase`, the agent's model time goes to `reflection_seconds`, with each agent's share in
  `reflection_by_agent`;
- the agent's calls each go to their own phase (a query to reading, an update to graph editing);
- what the request took beyond them (the retrieval for it, building its agent) is in `unaccounted_seconds`;
- in the timeline, the agent's calls are shown under their request and timed only once. Each step names its agent
  (`agent`). Under each request come the turns of the agent that answered it, each before the calls it made, with its
  words from the trace. The request holds what was asked and the answer (`delegation`). `turns_by_agent` and
  `cut_turns_by_agent` give each agent's turns. In the HTML, each row is tinted with its agent's colour;
- `agents` gives each agent's share: model calls, turns (the ones cut at max_tokens among them), tokens, model
  seconds, the rows it made by tool and by category, and the requests made or answered. `agents.requests` lists each
  request in order, with the calls it made. The per-task `summary.md` has the same in its `## Agents` section.

The web interface shows the server log again in one frame per agent, under the subject's pane (`webui/static/sut_log.js`,
`AgentPanes`).

## GraphDB

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates the four repositories, network-kg-sparql-multiagent among them
```

The repository has KG_sparql_full's configuration under another id, so this subject can run alongside KG_sparql_full
on one GraphDB.

## Running it

```bash
.venv/bin/python -m sut.KG_sparql_full_multiagent.a2a_server \
  --port 8023 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

The three agents use the same model and the same settings (`--model`, `--temperature`, `--max-tokens`, thinking).

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `KG_SPARQL_FULL_MULTIAGENT_DELEGATE_MAX_TURNS` | 20 |
| `--graphdb-url` | `KG_SPARQL_FULL_MULTIAGENT_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_FULL_MULTIAGENT_GRAPHDB_REPOSITORY` | `network-kg-sparql-multiagent` |
| — | `KG_SPARQL_FULL_MULTIAGENT_INDEX_DIRECTORY` | `sut/KG_sparql_full_multiagent/data/index` |

The other settings are KG_sparql_full's, under `KG_SPARQL_FULL_MULTIAGENT_`. The embedding model is downloaded once
into `sut/KG_sparql_full/data/fastembed` and shared.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_full_multiagent
```

They use KG_sparql_full's stand-ins (its `tests/conftest.py`, its scripted model, its `LabANI`), with one scripted
model per agent (`role_models`). They need no lab, no model and no GraphDB, and they never touch a live repository.

[tests/test_full_multiagent.py](tests/test_full_multiagent.py) covers:

- the prompts, the sections they take from KG_sparql_full, the rules they keep from its prompt, and the tools
  each agent is given;
- a whole episode: validate, read, write, preview, apply, validate, submit. The tokens of the three agents are summed,
  and every row names its agent;
- the messages each agent reads, and a second request that starts afresh;
- the turn limit, the reply with no words, a failing agent;
- the configuration and the server's flags.
