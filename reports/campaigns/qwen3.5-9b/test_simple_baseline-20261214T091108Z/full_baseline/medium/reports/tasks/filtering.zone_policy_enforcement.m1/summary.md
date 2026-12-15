# filtering.zone_policy_enforcement.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 602213028, run `full_baseline-openrouter-qwen-qwen3-5-9b-filtering-zone_policy_enforcement-m1-fault-seed602213028-6935a000c869`, recorded 2026-12-14T10:18:07 UTC.

## Outcome

| question | answer |
|---|---|
| repair oracle passed | no |
| success (the oracle's verdict) | no |
| lab healthy before the fault | yes |
| fault degraded the lab as expected | yes |
| unaffected paths preserved | yes (score 1.0) |
| non-regression | yes |
| network converged to the reference | no |
| repair score | 0.0 |
| subject's own status | failed (verified no) |
| judge lifecycle | completed |

## Execution

| measure | value |
|---|---|
| termination | model_error: litellm.APIError: APIError: OpenrouterException - Upstream error from PrimeIntellect: Service temporarily unavailable. Please retry. (turn 34) |
| model calls | 34 (tool calls 33) |
| wall clock | 279 s of a 1600 s budget |
| time in the model | 257 s |
| tokens in / out | 536168 / 3923 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 27 (24) |
| device mutations (successful) | 0 (0) |
| validations | 10 |
| graph builds (successful) | 0 (0) |
| failed operations | 5 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: litellm.APIError: APIError: OpenrouterException - Upstream error from PrimeIntellect: Service temporarily unavailable. Please retry.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 29 accepted of 33 tool calls |
| repeat_action_rate | 3 repeated of 33 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'check_config': 27, 'validate': 6} |

## Tools given to the agent

* no graph tools: this subject works through the ANI tools (get_topology, get_state, get_running_config, get_object, update_config, update_object, execute_validation, rollback_config, submit_result)

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/filtering.zone_policy_enforcement.m1.json`](../../../records/filtering.zone_policy_enforcement.m1.json)
* trace: [`logs/traces/filtering.zone_policy_enforcement.m1/`](../../../logs/traces/filtering.zone_policy_enforcement.m1/)
* judge log: [`logs/judge/filtering.zone_policy_enforcement.m1.judge.log`](../../../logs/judge/filtering.zone_policy_enforcement.m1.judge.log)
