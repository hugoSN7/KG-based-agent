# Shared code of the subjects

What `full_baseline`, `KG_full_context` and `KG_simple_context` share: the LangChain agent they
are built on, the A2A server, the configuration, and the `self_execute` report the Judge reads.

```text
Judge -> A2A (a2a_app) -> subject (prompts + subclass) -> langchain/ (agent loop) -> ANI -> ContainerLab
```

A subject contributes its prompts (`prompts/default.txt`, any other stem being a variant a run
selects with `prompt_variant`), a subclass of `LangChainAgentV2`, and an `a2a_server.py` that is
argument parsing and an Agent Card. Everything else is here.

Until 2026-11-30 this package also held the shared `self_execute` loop of the graph subjects
(`run_self_execute`, `SelfExecuteRuntime`) and its LiteLLM model caller (`litellm_backend.py`).
They were removed with those subjects; their records stay in `reports/`.

## Modules

| Module | Holds |
|---|---|
| `langchain/baseline_agent.py`, `baseline_tools.py` | The `create_agent` loop over the ANI: model binding (`ChatLiteLLM`), budget, conclusion through `submit_result`, record, and the LangChain tools with their paging and artifacts. Formerly the subject `langchain_agent` ([docs/langchain_baseline.md](../../docs/langchain_baseline.md)) |
| `langchain/v2_agent.py`, `v2_tools.py` | The same without what coaches the model or corrects it: no send-back, note or nudge, no method in the prompt (full_baseline's has, since its 1.3.0, the repair procedure of the subjects it is compared with), the ANI's own tool descriptions. Formerly `langchain_agent_v2`; the three subjects subclass it |
| `langchain/own_reads.py` | The ANI reads a subject makes on its own behalf (`read_on_own_behalf`, filed with `source`), and the counts that leave them out |
| `self_execute.py` | The ANI call budget, the rule on older reads (`_elide_older_reads`), the tool-less diagnosis turn after an episode with no conclusion (`_request_diagnosis`), `can_have_changed_the_network` |
| `messages.py` | Model-message accessors, JSON parsing, the two prompt stanzas, the nudge after a reply with no call |
| `ani_report.py` | ANI results → `device_changes[]`, `ani_operations[]`, the objective projection, the task the model reads (`public_task_for_model`) |
| `repeated_requests.py` | The note on a failed request repeated identically |
| `agent_config.py` | `ModelAgentConfig` defaults, `env_fields(prefix)`, `resolve_endpoint`, the `--max-tokens` words |
| `thinking.py` | The thinking condition of a run, and what the record says of it |
| `prompt_variants.py` | Prompt files and variants, and the stanza substitution |
| `a2a_app.py` | Executor, ANI wiring, log rendering |
| `trace.py`, `serving_info.py`, `tool_schema_transport.py` | The server-log audit trace, what the model endpoint says about itself, the tool schemas as a served parser needs them |

## The prompt boundary

Prompt text belongs to each subject. Two constants are the exception, and they live in
`messages.py` next to the parsers that enforce them:

- `FINAL_STATUS_CONTRACT` — parsed by `parse_final_response`
- `ANSWER_CONTRACT` — parsed by `parse_answer`

A prompt file asks for one by writing `{FINAL_STATUS_CONTRACT}` or `{ANSWER_CONTRACT}`, which
`load_prompt` substitutes on load. Substitution is by name, not `str.format`, so any other brace
in the prose — a JSON example, say — needs no escaping.

## Older reads

Before each model call, `KeepRecentReads` (`langchain/v2_agent.py`) keeps the ten most recent
read results whole and turns every older one into a stub naming its call (`_elide_older_reads`);
`keep_recent_read_chars` does the same counted in characters, the answers to the model's last turn
always kept whole, and with both a result stays whole only if each rule keeps it. A stub keeps the
`unattached` nodes its answer listed (`_unattached_in`). Writes, validations and the model's own
messages are never elided. `IBN_SUT_KEEP_RECENT_READS` and `IBN_SUT_KEEP_RECENT_READ_CHARS` set
either rule for every subject of a run, 0 turning it off; `execution.context` records what ran.

## The report

The report has the keys `mode`, `status`, `verified`, `device_changes`, `ani_operations`,
`execution`, `final_observation`, `error` (and `diagnosis` when the tool-less turn was asked); only
`mode` and `device_changes` are validated Judge-side by `parse_self_execute_report`. Correctness is
never taken from the report: the Judge re-observes the lab itself.

## Tests

```bash
.venv/bin/python -m pytest -q sut/common/tests
```

The LangChain base is tested under `full_baseline`'s prompt (`tests/conftest.py`), with a fake ANI
and a scripted model: no lab, no provider, no server.
