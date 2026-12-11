# connectivity.disable_interface.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 947224160, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-connectivity-disable_interface-m1-fault-seed947224160-452c57f99c26`, recorded 2026-12-11T08:04:24 UTC.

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
| termination | no_conclusion: LangChain agent ended without submit_result or a JSON conclusion (turn 26) |
| model calls | 26 (tool calls 25) |
| wall clock | 239 s of a 1600 s budget |
| time in the model | 196 s |
| tokens in / out | 672015 / 21856 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 4 |
| graph builds (successful) | 0 (0) |
| failed operations | 2 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: LangChain agent ended without submit_result or a JSON conclusion

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 23 accepted of 25 tool calls |
| repeat_action_rate | 0 repeated of 25 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'search': 3, 'check_config': 22} |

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
* record: [`records/connectivity.disable_interface.m1.json`](../../../records/connectivity.disable_interface.m1.json)
* trace: [`logs/traces/connectivity.disable_interface.m1/`](../../../logs/traces/connectivity.disable_interface.m1/)
* judge log: [`logs/judge/connectivity.disable_interface.m1.judge.log`](../../../logs/judge/connectivity.disable_interface.m1.judge.log)
