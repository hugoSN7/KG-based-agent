# connectivity.remove_ip.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 531661577, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-connectivity-remove_ip-m1-fault-seed531661577-0983dc4b77be`, recorded 2026-12-10T11:10:53 UTC.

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
| termination | budget: execution budget exceeded (turn 192) |
| model calls | 192 (tool calls 191) |
| wall clock | 1600 s of a 1600 s budget |
| time in the model | 1469 s |
| tokens in / out | 10257543 / 33383 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 5 |
| graph builds (successful) | 0 (0) |
| failed operations | 99 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: execution budget exceeded

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 93 accepted of 191 tool calls |
| repeat_action_rate | 10 repeated of 191 tool calls |
| time_limit_rate | hit the time limit |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected yes |
| llm_found_problem_rate | fault located yes; a change reached the faulty device no |
| failure class | graph_edit; apply calls {'compiler_refused': 1}, refusal kinds {'no_command': 1} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'check_config': 167, 'search': 6, 'model_graph': 16, 'validate': 1, 'apply_config': 1} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

fixed_fact 1, no_change 4, shacl 1, syntax 3, unbound_variable 6.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/connectivity.remove_ip.m1.json`](../../../records/connectivity.remove_ip.m1.json)
* trace: [`logs/traces/connectivity.remove_ip.m1/`](../../../logs/traces/connectivity.remove_ip.m1/)
* judge log: [`logs/judge/connectivity.remove_ip.m1.judge.log`](../../../logs/judge/connectivity.remove_ip.m1.judge.log)
