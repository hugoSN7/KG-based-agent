# combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 825679250, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-combined-disable_routing__dhcp_provisioning__vlan_misconfiguration-m1-fault-seed825679250-8d2f821840fa`, recorded 2026-12-11T14:44:33 UTC.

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
| subject's own status | completed (verified no) |
| judge lifecycle | completed |

## Execution

| measure | value |
|---|---|
| termination | own_conclusion: completed (turn 162) |
| model calls | 162 (tool calls 162) |
| wall clock | 788 s of a 1600 s budget |
| time in the model | 437 s |
| tokens in / out | 10575240 / 42838 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 7 |
| graph builds (successful) | 0 (0) |
| failed operations | 98 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Created DHCP pool KG_VLAN_120 for VLAN 120 with gateway 10.0.2.1, DNS 10.0.3.53. Added DHCP static reservation for host-access-3 at 10.0.2.150. Graph updated but changes not yet applied to network due to compiler errors with MACAddress nodes.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 66 accepted of 160 tool calls |
| repeat_action_rate | 13 repeated of 160 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {'compiler_refused': 7}, refusal kinds {'graph_error': 2, 'unsupported_edit': 7} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 3, 'check_config': 71, 'search': 5, 'model_graph': 74, 'apply_config': 7} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

fixed_fact 15, no_change 4, not_an_update 7, syntax 39, type_change 4, unknown_node 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.json`](../../../records/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.json)
* trace: [`logs/traces/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1/`](../../../logs/traces/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1/)
* judge log: [`logs/judge/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.judge.log`](../../../logs/judge/combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1.judge.log)
