# connectivity.drop_traffic_to_from_subnet.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 680131900, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-connectivity-drop_traffic_to_from_subnet-m1-fault-seed680131900-e129841b13a1`, recorded 2026-12-14T16:20:10 UTC.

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
| termination | model_error: litellm.APIError: APIError: OpenrouterException - This request would exceed your available credits given your current in-flight requests. Retry after in-flight requests settle, or add credits. (turn 24) |
| model calls | 24 (tool calls 23) |
| wall clock | 273 s of a 1600 s budget |
| time in the model | 183 s |
| tokens in / out | 675827 / 6753 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 5 |
| graph builds (successful) | 0 (0) |
| failed operations | 4 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: litellm.APIError: APIError: OpenrouterException - This request would exceed your available credits given your current in-flight requests. Retry after in-flight requests settle, or add credits.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 20 accepted of 23 tool calls |
| repeat_action_rate | 0 repeated of 23 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 1, 'search': 2, 'check_config': 20} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

none.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.drop_traffic_to_from_subnet.m1.json`](../../../records/connectivity.drop_traffic_to_from_subnet.m1.json)
* trace: [`logs/traces/connectivity.drop_traffic_to_from_subnet.m1/`](../../../logs/traces/connectivity.drop_traffic_to_from_subnet.m1/)
* judge log: [`logs/judge/connectivity.drop_traffic_to_from_subnet.m1.judge.log`](../../../logs/judge/connectivity.drop_traffic_to_from_subnet.m1.judge.log)
