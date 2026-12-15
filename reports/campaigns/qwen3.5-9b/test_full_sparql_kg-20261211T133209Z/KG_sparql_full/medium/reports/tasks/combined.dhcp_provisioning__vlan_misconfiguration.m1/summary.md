# combined.dhcp_provisioning__vlan_misconfiguration.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 199299192, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-combined-dhcp_provisioning__vlan_misconfiguration-m1-fault-seed199299192-b2878401bb4d`, recorded 2026-12-11T15:21:05 UTC.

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
| termination | budget: execution budget exceeded (turn 151) |
| model calls | 151 (tool calls 150) |
| wall clock | 1600 s of a 1600 s budget |
| time in the model | 1484 s |
| tokens in / out | 8604553 / 39966 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 5 |
| graph builds (successful) | 0 (0) |
| failed operations | 91 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: execution budget exceeded

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 60 accepted of 150 tool calls |
| repeat_action_rate | 1 repeated of 150 tool calls |
| time_limit_rate | hit the time limit |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 1, 'search': 6, 'check_config': 113, 'model_graph': 30} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

blank_node 3, fixed_fact 1, new_node 1, not_an_update 4, syntax 19, unbound_variable 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.dhcp_provisioning__vlan_misconfiguration.m1.json`](../../../records/combined.dhcp_provisioning__vlan_misconfiguration.m1.json)
* trace: [`logs/traces/combined.dhcp_provisioning__vlan_misconfiguration.m1/`](../../../logs/traces/combined.dhcp_provisioning__vlan_misconfiguration.m1/)
* judge log: [`logs/judge/combined.dhcp_provisioning__vlan_misconfiguration.m1.judge.log`](../../../logs/judge/combined.dhcp_provisioning__vlan_misconfiguration.m1.judge.log)
