# connectivity.disable_interface.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 701163841, run `full_baseline_multiagent-openai-gpt-5-4-mini-connectivity-disable_interface-m1-fault-seed701163841-a55851b80a4a`, recorded 2026-12-16T15:42:56 UTC.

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
| termination | model_error: litellm.ServiceUnavailableError: ServiceUnavailableError: OpenAIException - Our servers are currently overloaded. Please try again later. (turn 17) |
| model calls | 78 (tool calls 161) |
| wall clock | 493 s of a 1600 s budget |
| time in the model | 414 s |
| tokens in / out | 587077 / 33889 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 144 (143) |
| device mutations (successful) | 0 (0) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 5 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: litellm.ServiceUnavailableError: ServiceUnavailableError: OpenAIException - Our servers are currently overloaded. Please try again later.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 158 accepted of 161 tool calls |
| repeat_action_rate | 49 repeated of 161 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 2, 'check_config': 144, 'unknown': 15} |

## Tools given to the agent

* no graph tools: this subject works through the ANI tools (get_topology, get_state, get_running_config, get_object, update_config, update_object, execute_validation, rollback_config, submit_result)

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.disable_interface.m1.json`](../../../records/connectivity.disable_interface.m1.json)
* trace: [`logs/traces/connectivity.disable_interface.m1/`](../../../logs/traces/connectivity.disable_interface.m1/)
* judge log: [`logs/judge/connectivity.disable_interface.m1.judge.log`](../../../logs/judge/connectivity.disable_interface.m1.judge.log)
