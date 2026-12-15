# dhcp_dns.dhcp_provisioning.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 688105980, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-dhcp_dns-dhcp_provisioning-m1-fault-seed688105980-e59bb64f198f`, recorded 2026-12-11T17:09:06 UTC.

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
| termination | own_conclusion: completed (turn 87) |
| model calls | 87 (tool calls 87) |
| wall clock | 1007 s of a 1600 s budget |
| time in the model | 670 s |
| tokens in / out | 3897385 / 26829 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 37 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Restored DHCP provisioning for host-access-1 by creating DHCP pool KG_VLAN_100 for subnet 10.0.0.0/24 on firewall with default gateway 10.0.0.1, DNS server 10.0.3.53, domain campus.lab. Added static reservation mapping host-access-1's MAC 02:00:0a:00:01:96 to IP 10.0.0.150. Lease renewal confirms DHCP is functioning correctly for affected endpoint.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 51 accepted of 86 tool calls |
| repeat_action_rate | 5 repeated of 86 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | insufficient_change; apply calls {'compiler_refused': 2, 'previewed': 1, 'applied': 1}, refusal kinds {'graph_error': 1, 'unsupported_edit': 1} |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 2, 'check_config': 65, 'search': 2, 'model_graph': 13, 'apply_config': 4} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

applied 1, fixed_fact 1, new_node 1, no_change 1, syntax 5, unbound_variable 1.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/dhcp_dns.dhcp_provisioning.m1.json`](../../../records/dhcp_dns.dhcp_provisioning.m1.json)
* trace: [`logs/traces/dhcp_dns.dhcp_provisioning.m1/`](../../../logs/traces/dhcp_dns.dhcp_provisioning.m1/)
* judge log: [`logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log`](../../../logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log)
