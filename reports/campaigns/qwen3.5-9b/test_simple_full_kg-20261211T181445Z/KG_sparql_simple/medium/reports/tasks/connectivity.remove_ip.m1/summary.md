# connectivity.remove_ip.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 295120749, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-connectivity-remove_ip-m1-fault-seed295120749-24901efdaa2a`, recorded 2026-12-11T20:12:32 UTC.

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
| termination | no_conclusion: LangChain agent ended without submit_result or a JSON conclusion (turn 76) |
| model calls | 76 (tool calls 75) |
| wall clock | 678 s of a 1600 s budget |
| time in the model | 365 s |
| tokens in / out | 3043177 / 22013 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 22 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: LangChain agent ended without submit_result or a JSON conclusion

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 55 accepted of 75 tool calls |
| repeat_action_rate | 10 repeated of 75 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | insufficient_change; apply calls {'compiler_refused': 1, 'previewed': 1, 'applied': 1}, refusal kinds {'graph_error': 1} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 2, 'check_config': 51, 'model_graph': 18, 'search': 1, 'apply_config': 3} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

applied 1, blank_node 1, fixed_fact 2, new_node 1, syntax 10.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.remove_ip.m1.json`](../../../records/connectivity.remove_ip.m1.json)
* trace: [`logs/traces/connectivity.remove_ip.m1/`](../../../logs/traces/connectivity.remove_ip.m1/)
* judge log: [`logs/judge/connectivity.remove_ip.m1.judge.log`](../../../logs/judge/connectivity.remove_ip.m1.judge.log)
