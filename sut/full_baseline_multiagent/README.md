# full_baseline_multiagent

[full_baseline](../full_baseline/README.md) with the three agents of
[KG_sparql_full_multiagent](../KG_sparql_full_multiagent/README.md), and no knowledge graph. An orchestrator receives
the task. A reader reads the devices for it, and a writer prepares their changes. The orchestrator asks each of them
in natural language and gets an answer in natural language. Every model call of the three agents is counted.

## Why this subject

It is the multi-agent control arm of the comparison. The two multi-agent subjects share the agents, the requests in
natural language, the applications and their limits, and the rule on what the writer changes (below, and
[KG_sparql_full_multiagent](../KG_sparql_full_multiagent/README.md#what-the-writer-changes)). They differ only in what
the reader and the writer work on:

| | single agent | three agents |
|---|---|---|
| devices read through the ANI | `full_baseline` | `full_baseline_multiagent` |
| knowledge graph | `KG_sparql_full` | `KG_sparql_full_multiagent` |

Comparing `full_baseline_multiagent` with `KG_sparql_full_multiagent` measures what the graph brings, with three
agents on both sides. Comparing `full_baseline` with `full_baseline_multiagent` measures what splitting the work into
three agents changes, with no graph.

## The three agents

| Agent | Tools | Prompt | What it reads first |
|---|---|---|---|
| orchestrator | `read_network(request)`, `write_network(request)`, `apply_changes_to_network(dry_run)`, `execute_validation`, `submit_result` | [prompts/default.txt](prompts/default.txt) | the task, then the names of the lab's nodes |
| reader | `get_topology_simple`, `get_state`, `get_running_config` | [prompts/agents/reader.txt](prompts/agents/reader.txt) | the names of the lab's nodes, what was sent to the network so far and the batch not yet sent, then the request |
| writer | `stage_config_change`, `withdraw_staged_change` | [prompts/agents/writer.txt](prompts/agents/writer.txt) | the names of the lab's nodes, the same state, the batch with each change's number, then the request |

- **The orchestrator** never sees the devices' configuration or state. Its prompt takes `# Configuration compliance`
  from full_baseline's prompt (`{BASE_SECTION:...}`, as KG_sparql_full_multiagent takes it from KG_sparql_full's), so
  a change there reaches it. `execute_validation` and `submit_result` are full_baseline's, word for word.
- **The reader** has full_baseline's three reads, with the same descriptions and examples. It answers with each
  device's node name and platform and the exact configuration lines it read, because the orchestrator names the
  device to the writer by that name and the writer writes its commands from those lines.
- **The writer** reads nothing of the network but the names of its nodes. It turns the request into native commands, one
  change per device, each with the commands that undo it (`rollback_commands` is required), and stages them in a batch.
  No device changes. A change is checked before it is staged, as the ANI checks a command: one native command per entry,
  no transport wrapper (`sr_cli`, `docker`), no session control (`commit`, `exit`, `configure`...). Its target is
  checked as the ANI resolves one: a node of the lab (`clab-<lab>-` prefix allowed), of a platform the ANI writes. A
  change for a Linux host is checked in the ANI's Linux grammar, as the apply checks it: `ip link set` (admin state or
  MTU), `ip address`, `ip route` or `tc`, one command and one undo (`linux_problems`, since 1.2.0; before, a `sysctl`
  was staged and only the apply refused it). A refused change is not staged, and the writer reads why.
- **The node a change is for** is the orchestrator's to give: it names each device to the writer by its node name in the
  lab, never by its platform or role. Each agent reads the names of the lab's nodes first (`NODES_LEAD`, from the lab
  the ANI holds, no ANI call): the orchestrator in a message after its task (`LabNodesMessage`), the reader and the
  writer at the start of each request, as each of KG_sparql_full_multiagent's agents reads the devices of its graph. The
  writer stages for the node the request names, by its name in that list, and never for one the request does not name.
  KG_sparql_full_multiagent's agents read more: the devices apart from the user endpoints, and the ports each endpoint
  is cabled to; here, the names alone. A name that is no node of the lab is refused at the staging, and the refusal
  sends the writer back to the orchestrator. Since 1.1.0: before, `VyOS firewall` or `vyos-firewall` was staged, and the
  ANI refused the whole batch at the apply.
- **What the reads and the writes reach** is said as KG_sparql_full_multiagent's prompts say what its graph holds and
  what its writer changes (since 1.2.0):
  - The orchestrator and the reader learn what the reads show on each platform. A VyOS, SR Linux or Arista EOS device
    prints its whole configuration. A Linux host shows its addresses, links, routes, `tc` and listening sockets, but
    never its `sysctl` settings (IPv4 forwarding among them) nor its packet filter. The reader says so at once when a
    request needs them. Before, in campaign_test_baseline_multi_suite-20261217T091953Z, four requests (one of them
    making 40 reads) sought wan-edge's `ip_forward`.
  - The reader quotes each line with every level of the configuration it sits under, and the writer names that whole
    path in each VyOS or SR Linux command. A VyOS firewall rule joins the staging examples, with VyOS 1.4 and later's
    `firewall ipv4 name`. Before, two episodes of the same campaign each spent an application on `set firewall name`,
    which the device refused.
  - The orchestrator and the writer learn what a Linux host accepts: `ip link set` (admin state or MTU),
    `ip address`, `ip route` and `tc`. The writer says a change asked for in another way, such as `sysctl`, cannot be
    staged, and the staging refuses one, with the ANI's reason.
  - The prompts say all this without naming a vendor's platform (since 1.2.1), as no prompt file may
    ([test_prompt_variants.py](../common/tests/test_prompt_variants.py)). The names stay in the tool descriptions.

The writer's batch plays the role of the SPARQL subjects' working graph. After each writer request, a note of the
system lists the changes staged, refused and withdrawn, and the whole batch with its commands. The orchestrator reads
that note under the writer's answer.

## Sending the batch

`apply_changes_to_network` follows the same rules as KG_sparql_full's `apply_graph_to_network`:

- `dry_run=true` shows the batch as it would be sent, change by change, each with its undo. Nothing is sent.
- `dry_run=false` sends the batch as one `update_config` transaction. An episode sends at most `max_applications`
  (3).
- A refusal before sending uses no application. This covers an empty batch, and the ANI refusing a command before any
  device ran it (`ANIRequestError`: management plane, platform syntax). A Linux change outside the ANI's grammar, or
  with several commands, is refused earlier, at the staging.
- A transaction a device fails uses one application. The changes that landed are rolled back at once, through the
  ANI's compensation; the rollback is a row with `source: apply_compensation_rollback`, which the judge and the report
  count inside the apply, as for KG_sparql_full. The batch stays staged, for the writer to correct.
- A transaction the network took empties the batch.
- The next application is refused until `execute_validation` has checked the network, if the last transaction changed
  it. The same batch a device just failed is refused too.
- A submission while the batch holds changes never sent is sent back once, while an application is left.

## The record

The record is the one of KG_sparql_full_multiagent, built by the same shared code
([sut/common/langchain/delegation.py](../common/langchain/delegation.py)):

- `execution.token_usage`, `execution.llm_calls` and `execution.model_seconds` are the sums over the three agents.
  `execution.agents.<agent>` gives each agent's share, its tools and its prompt length.
- Every row of `ani_operations` names the agent that made it (`agent`). Each request is a row of its own
  (`read_network`, `write_network`), filed after its agent's rows, with a `delegation` block. For the writer, that
  block counts the changes staged, refused, withdrawn and still pending.
- A sent transaction is a row `apply_changes_to_network` of category `mutation`, so it counts in
  `execution.mutations`. A preview or a refusal is category `tool`. Each apply row carries `network_apply`: its
  outcome, whether it was a dry run, and the batch's size.
- `network_apply` (top level) holds every apply call, the transactions sent, the batch left unsent and the submission
  sent back. `tool_access` holds each agent's tools. `delegations` holds every request with its answer.

The report ([scripts/generate_report.py](../../scripts/generate_report.py)) treats these tools as no knowledge-graph
calls. In `time_by_phase`, staging counts as `graph_editing_seconds` and the apply, previews included, as
`action_seconds`, as a graph write and a graph apply do for the SPARQL subjects. The timeline names the agent of
each step, the `agents` block gives each agent's share and its requests, and the web interface shows each agent's
lines in a frame of its own, as for the SPARQL subjects
([KG_sparql_full_multiagent](../KG_sparql_full_multiagent/README.md#the-record)).

## Running it

```bash
.venv/bin/python -m sut.full_baseline_multiagent.a2a_server \
  --port 8025 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

The three agents use the same model and settings (`--model`, `--temperature`, `--max-tokens`, thinking). No GraphDB is
needed.

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `FULL_BASELINE_MULTIAGENT_DELEGATE_MAX_TURNS` | 20 |
| `--max-applications` | `FULL_BASELINE_MULTIAGENT_MAX_APPLICATIONS` | 3 |

The other settings are full_baseline's, under `FULL_BASELINE_MULTIAGENT_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/full_baseline_multiagent
```

They need no lab and no model: a fake ANI and one scripted model per agent (`role_models`).
[tests/test_full_baseline_multiagent.py](tests/test_full_baseline_multiagent.py) covers:

- the prompts, the compliance rules taken from full_baseline, and the tools each agent is given (the reader's are
  full_baseline's, word for word); what the prompts say the reads and the writes reach, held to the ANI's Linux reads
  and its Linux grammar;
- a whole episode: validate, read, stage, preview, send, validate, submit. The tokens of the three agents are summed,
  and every row names its agent;
- the batch: a change the ANI would refuse, a target no node of the lab is named, a Linux change outside the ANI's
  grammar, a withdrawal, the limit on applications, the validation between two applications, a transaction a device
  fails and its rollback, a batch the ANI refuses before any device, the submission sent back;
- the turn limit of a request, and the configuration.
