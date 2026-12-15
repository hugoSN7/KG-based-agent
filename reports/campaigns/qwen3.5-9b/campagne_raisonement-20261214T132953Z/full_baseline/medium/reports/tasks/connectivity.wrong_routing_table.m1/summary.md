# connectivity.wrong_routing_table.m1

**Verdict: repaired and concluded.**

Intent wording `medium`, seed 431921400, run `full_baseline-openrouter-qwen-qwen3-5-9b-connectivity-wrong_routing_table-m1-fault-seed431921400-38a3e8ff4cb3`, recorded 2026-12-14T14:22:55 UTC.

## Outcome

| question | answer |
|---|---|
| repair oracle passed | yes |
| success (the oracle's verdict) | yes |
| lab healthy before the fault | yes |
| fault degraded the lab as expected | yes |
| unaffected paths preserved | yes (score 1.0) |
| non-regression | yes |
| network converged to the reference | yes |
| repair score | 1.0 |
| subject's own status | completed (verified yes) |
| judge lifecycle | completed |

## Execution

| measure | value |
|---|---|
| termination | own_conclusion: completed (turn 80) |
| model calls | 80 (tool calls 80) |
| wall clock | 329 s of a 1600 s budget |
| time in the model | 179 s |
| tokens in / out | 1951443 / 16866 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 60 (59) |
| device mutations (successful) | 5 (4) |
| validations | 18 |
| graph builds (successful) | 0 (0) |
| failed operations | 10 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Restored IPv4 connectivity by fixing a static route on the firewall. The route for 10.1.0.0/24 had two next-hops (one correct via router-wan at 10.255.254.1 and one incorrect via external1 at 192.168.122.1). Deleted the redundant next-hop and recreated the route with only the correct next-hop via router-wan (eth7) to route traffic from host-access-3 and host-access-4 subnet (10.0.4.0/24) to the srv-site (10.1.0.0/24).

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | passed; oracle verdict reached |
| tool_call_success_rate | 77 accepted of 79 tool calls |
| repeat_action_rate | 19 repeated of 79 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | none (passed, not judged, no fault, or fault device unknown) |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'check_config': 60, 'validate': 14, 'apply_config': 5} |

## Tools given to the agent

* no graph tools: this subject works through the ANI tools (get_topology, get_state, get_running_config, get_object, update_config, update_object, execute_validation, rollback_config, submit_result)

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.wrong_routing_table.m1.json`](../../../records/connectivity.wrong_routing_table.m1.json)
* trace: [`logs/traces/connectivity.wrong_routing_table.m1/`](../../../logs/traces/connectivity.wrong_routing_table.m1/)
* judge log: [`logs/judge/connectivity.wrong_routing_table.m1.judge.log`](../../../logs/judge/connectivity.wrong_routing_table.m1.judge.log)
