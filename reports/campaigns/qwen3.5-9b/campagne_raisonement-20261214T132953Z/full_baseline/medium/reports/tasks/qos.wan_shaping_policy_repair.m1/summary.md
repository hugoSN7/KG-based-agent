# qos.wan_shaping_policy_repair.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 994776404, run `full_baseline-openrouter-qwen-qwen3-5-9b-qos-wan_shaping_policy_repair-m1-fault-seed994776404-6d69eb82544c`, recorded 2026-12-14T15:02:19 UTC.

## Outcome

| question | answer |
|---|---|
| repair oracle passed | no |
| success (the oracle's verdict) | no |
| lab healthy before the fault | yes |
| fault degraded the lab as expected | yes |
| unaffected paths preserved | yes (score 1.0) |
| non-regression | yes |
| network converged to the reference | yes |
| repair score | 0.0 |
| subject's own status | failed (verified no) |
| judge lifecycle | completed |

## Execution

| measure | value |
|---|---|
| termination | no_conclusion: LangChain agent ended without submit_result or a JSON conclusion (turn 23) |
| model calls | 23 (tool calls 22) |
| wall clock | 190 s of a 1600 s budget |
| time in the model | 90 s |
| tokens in / out | 394985 / 20111 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 20 (20) |
| device mutations (successful) | 0 (0) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 1 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: LangChain agent ended without submit_result or a JSON conclusion

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 22 accepted of 22 tool calls |
| repeat_action_rate | 3 repeated of 22 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'check_config': 20, 'validate': 2} |

## Tools given to the agent

* no graph tools: this subject works through the ANI tools (get_topology, get_state, get_running_config, get_object, update_config, update_object, execute_validation, rollback_config, submit_result)

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/qos.wan_shaping_policy_repair.m1.json`](../../../records/qos.wan_shaping_policy_repair.m1.json)
* trace: [`logs/traces/qos.wan_shaping_policy_repair.m1/`](../../../logs/traces/qos.wan_shaping_policy_repair.m1/)
* judge log: [`logs/judge/qos.wan_shaping_policy_repair.m1.judge.log`](../../../logs/judge/qos.wan_shaping_policy_repair.m1.judge.log)
