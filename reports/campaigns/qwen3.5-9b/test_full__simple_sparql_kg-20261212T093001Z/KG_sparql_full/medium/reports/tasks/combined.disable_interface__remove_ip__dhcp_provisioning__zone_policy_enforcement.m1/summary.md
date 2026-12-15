# combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 108868364, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-combined-disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement-m1-fault-seed108868364-0120db922dfd`, recorded 2026-12-12T11:55:36 UTC.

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
| termination | own_conclusion: completed (turn 197) |
| model calls | 197 (tool calls 197) |
| wall clock | 1347 s of a 1600 s budget |
| time in the model | 819 s |
| tokens in / out | 13830336 / 53579 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 103 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Restored IPv6 connectivity by putting eth2.120 in TRUST zone, added interfaces 10.0.0.1/24 on eth1.100 and 10.0.4.1/24 on eth2.140, configured static routes 10.0.0.0/24→192.168.122.1 and 10.0.4.0/24→192.168.122.1 out eth2.140. Validation shows partial connectivity achieved (web-dmz, sftp-dmz, dns-access-4 reachable from some hosts). Remaining issues: host-access-1/host-access-4 need DHCP pool recreation and default route addition.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 95 accepted of 196 tool calls |
| repeat_action_rate | 19 repeated of 196 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected yes |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | insufficient_change; apply calls {'compiler_refused': 7, 'previewed': 1, 'applied': 1}, refusal kinds {'graph_error': 14} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 2, 'check_config': 131, 'search': 6, 'model_graph': 48, 'apply_config': 9} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

applied 1, compiler 6, derived_mismatch 1, no_change 5, shacl 4, syntax 15, unbound_variable 1, unknown_node 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.json`](../../../records/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.json)
* trace: [`logs/traces/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1/`](../../../logs/traces/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1/)
* judge log: [`logs/judge/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.judge.log`](../../../logs/judge/combined.disable_interface__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1.judge.log)
