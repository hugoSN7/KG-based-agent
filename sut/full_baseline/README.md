# full_baseline

[`LangChainAgentV2`](../common/langchain/v2_agent.py) (the subject `langchain_agent_v2` until its removal, 2026-11-30)
without `get_object`. The model reads the
network only through its whole views: `get_topology_simple`, `get_state` and `get_running_config`.
It has no read of one named object. `FullBaselineAgent` ([agent.py](agent.py)) is a subclass of
`LangChainAgentV2`, so a defect fixed there is fixed here.

| v2 | here |
|---|---|
| 9 tools, `get_object` among them | the same 8 tools without it, in the same order, each with v2's text and schema |
| the task's `tools` lists `get_object` | it does not: the list is the subject's own tools, whatever the judge declares |

The prompt is v2's, with `# Configuration compliance` and `# Repairing the network`. Until 1.1.0
(2026-11-21) the step-back prompts left the compliance rules out, while every graph subject they were
compared with had them; Hugo had them added to every repair prompt. Episodes before 1.1.0 do not
compare with later ones.

Since 1.3.0 (2026-12-16, Hugo), `# Repairing the network` gives the repair procedure of the subjects
full_baseline is compared with: the seven steps of KG_sparql_full's `# Changing the graph`, which
full_baseline_multiagent's `# Repairing the network` follows. Until then full_baseline alone had none,
so comparing it with full_baseline_multiagent measured the procedure as well as the three agents.
The steps are written for this subject's writes:

| step | KG_sparql_full, full_baseline_multiagent | here |
|---|---|---|
| 1. see what fails | `execute_validation` before the first query or request | the same, before the first read |
| 2. find the fault | queries, or the reader | `get_topology_simple`, `get_state`, `get_running_config` |
| 3. change | a write to the graph, or a change the writer stages | `update_config` with its `rollback_commands`, or `update_object` |
| 4. preview | `dry_run=true` | none: no tool previews a write |
| 5. apply | one transaction, a few per episode; landed changes rolled back when a device fails | each write is a transaction, with no limit; on a failure the answer says what landed and whether `rollback_config` can undo it |
| 6. check again | `execute_validation`, then `submit_result` | the same |
| 7. repair again | only if the fault remains; an application refused until the one before was checked | only if the fault remains; nothing refused |

`# Task` and `# Finish` have the same sentences on `execute_validation` as theirs. KG_full_context
and KG_simple_context keep the step-back prompt as it was before 1.3.0. Episodes before 1.3.0 do
not compare with later ones.

Since 1.2.0 (2026-12-16), every past turn goes back to the model with its reasoning, not the last
three alone (`reasoning_turns_sent_back`, recorded in `execution.model_parameters`), as in
KG_sparql_full (since 3.2.0) and KG_sparql_simple (since 2.1.0). A model that thinks writes no
words beside its calls, so with three turns the baseline lost its earlier conclusions where the
SPARQL subjects kept theirs. Thinking episodes before 1.2.0 do not compare with theirs on that
point.

Everything else is v2's:
- the ten most recent reads kept whole;
- the diagnosis turn of an episode with no conclusion;
- the record.

No other tool's text and no line of the prompt names `get_object`, and a test holds this.

A `get_object` call the model writes anyway gets `create_agent`'s answer for a tool the surface
lacks (`Error: get_object is not a valid tool, try one of [...]`). It is filed in `ani_operations`
as not dispatched (`FileRefusedCalls`), counts as no read, and the episode goes on.

## Running it

Start the server as `python -m sut.full_baseline.a2a_server`.

```bash
./sut/full_baseline/a2a_server.py \
  --model openai/gpt-4o-mini \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

It listens on port 8017. Settings come from the command line, then `FULL_BASELINE_*`, then
`IBN_SUT_*` and `LLM_*`.
