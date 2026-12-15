# connectivity.disable_routing.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 3831236, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-connectivity-disable_routing-m1-fault-seed3831236-acd195f6fa6c`, recorded 2026-12-12T15:13:31 UTC.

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
| termination | own_conclusion: failed (turn 66) |
| model calls | 66 (tool calls 66) |
| wall clock | 486 s of a 1600 s budget |
| time in the model | 316 s |
| tokens in / out | 2723278 / 29236 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 5 |
| graph builds (successful) | 0 (0) |
| failed operations | 6 |
| unsafe operations | 0 |

## The subject's conclusion

Status `failed`.

> Host-access-1 and host-access-3 cannot reach srv-site (10.1.0.10). The routing and firewall rules appear correct, but the connectivity test is failing. Need further investigation.

Subject error: Host-access-1 and host-access-3 cannot reach srv-site (10.1.0.10). The routing and firewall rules appear correct, but the connectivity test is failing. Need further investigation.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 60 accepted of 65 tool calls |
| repeat_action_rate | 20 repeated of 65 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: no |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device no |
| failure class | graph_edit; apply calls {'compiler_refused': 2, 'nothing_new': 1}, refusal kinds {'graph_error': 2} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 1, 'check_config': 53, 'search': 2, 'model_graph': 6, 'apply_config': 3} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

fixed_fact 2.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.disable_routing.m1.json`](../../../records/connectivity.disable_routing.m1.json)
* trace: [`logs/traces/connectivity.disable_routing.m1/`](../../../logs/traces/connectivity.disable_routing.m1/)
* judge log: [`logs/judge/connectivity.disable_routing.m1.judge.log`](../../../logs/judge/connectivity.disable_routing.m1.judge.log)
