# combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 108868364, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-combined-disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement-m1-fault-seed108868364-571288a1e5e3`, recorded 2026-12-12T14:57:46 UTC.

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
| termination | own_conclusion: completed (turn 47) |
| model calls | 47 (tool calls 47) |
| wall clock | 817 s of a 1600 s budget |
| time in the model | 395 s |
| tokens in / out | 1525501 / 12263 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 7 |
| graph builds (successful) | 0 (0) |
| failed operations | 6 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Fixed IPv4 connectivity issues by bringing eth1.100 administratively up, correcting the DNS server for KG_VLAN_110 DHCP pool, adding static routes on wan-edge for VLAN subnets (10.0.1.0/24, 10.0.2.0/24, 10.0.3.0/24, 10.0.4.0/24), and fixing the default route on router-wan for 10.0.0.0/16. host-access-1 and host-access-2 now have full connectivity. host-access-3 has an IP address but cannot reach DMZ or srv-site due to missing zone assignment on eth2.120. host-access-4 has no DHCP address.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 43 accepted of 46 tool calls |
| repeat_action_rate | 8 repeated of 46 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | insufficient_change; apply calls {'previewed': 1, 'applied': 1}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 3, 'check_config': 34, 'search': 2, 'model_graph': 5, 'apply_config': 2} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

applied 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.json`](../../../records/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.json)
* trace: [`logs/traces/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1/`](../../../logs/traces/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1/)
* judge log: [`logs/judge/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.judge.log`](../../../logs/judge/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.judge.log)
