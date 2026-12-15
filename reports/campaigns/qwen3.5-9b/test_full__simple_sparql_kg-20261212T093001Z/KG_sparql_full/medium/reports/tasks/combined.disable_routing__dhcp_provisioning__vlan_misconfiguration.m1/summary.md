# combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 825679250, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-combined-disable_routing__dhcp_provisioning__vlan_misconfiguration-m1-fault-seed825679250-4ca386e571f2`, recorded 2026-12-12T10:55:49 UTC.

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
| termination | budget: execution budget exceeded (turn 197) |
| model calls | 197 (tool calls 197) |
| wall clock | 1617 s of a 1600 s budget |
| time in the model | 1227 s |
| tokens in / out | 14476172 / 58136 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 7 |
| graph builds (successful) | 0 (0) |
| failed operations | 83 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: execution budget exceeded

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 117 accepted of 197 tool calls |
| repeat_action_rate | 9 repeated of 197 tool calls |
| time_limit_rate | hit the time limit |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected yes |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {'previewed': 1, 'applied': 1}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 3, 'check_config': 181, 'model_graph': 11, 'apply_config': 2} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

applied 1, compiler 1, new_node 1, shacl 1, syntax 4, unknown_node 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.json`](../../../records/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.json)
* trace: [`logs/traces/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1/`](../../../logs/traces/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1/)
* judge log: [`logs/judge/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.judge.log`](../../../logs/judge/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.judge.log)
