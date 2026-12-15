# dhcp_dns.dhcp_provisioning.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 233015203, run `full_baseline-openrouter-qwen-qwen3-5-9b-dhcp_dns-dhcp_provisioning-m1-fault-seed233015203-a883c80ec790`, recorded 2026-12-14T10:05:44 UTC.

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
| termination | budget: execution budget exceeded (turn 251) |
| model calls | 251 (tool calls 250) |
| wall clock | 1600 s of a 1600 s budget |
| time in the model | 1474 s |
| tokens in / out | 10989448 / 40374 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 245 (242) |
| device mutations (successful) | 1 (0) |
| validations | 8 |
| graph builds (successful) | 0 (0) |
| failed operations | 8 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: execution budget exceeded

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 243 accepted of 250 tool calls |
| repeat_action_rate | 74 repeated of 250 tool calls |
| time_limit_rate | hit the time limit |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | not_reached |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'check_config': 245, 'validate': 4, 'apply_config': 1} |

## Tools given to the agent

* no graph tools: this subject works through the ANI tools (get_topology, get_state, get_running_config, get_object, update_config, update_object, execute_validation, rollback_config, submit_result)

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/dhcp_dns.dhcp_provisioning.m1.json`](../../../records/dhcp_dns.dhcp_provisioning.m1.json)
* trace: [`logs/traces/dhcp_dns.dhcp_provisioning.m1/`](../../../logs/traces/dhcp_dns.dhcp_provisioning.m1/)
* judge log: [`logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log`](../../../logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log)
