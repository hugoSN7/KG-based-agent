# dhcp_dns.dhcp_provisioning.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 233015203, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-dhcp_dns-dhcp_provisioning-m1-fault-seed233015203-1108dfba8d01`, recorded 2026-12-14T11:17:06 UTC.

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
| termination | own_conclusion: completed (turn 35) |
| model calls | 35 (tool calls 35) |
| wall clock | 458 s of a 1600 s budget |
| time in the model | 125 s |
| tokens in / out | 1109892 / 14813 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 7 |
| graph builds (successful) | 0 (0) |
| failed operations | 9 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> Created DHCP pool KG_VLAN_140 for subnet 10.0.4.0/24 on firewall with gateway 10.0.4.1 and DNS server 10.0.3.53. Added static mapping for host-access-4 (MAC 02:00:0a:00:03:96) to IP 10.0.4.150. ARP entries confirm DHCP offers are being received on firewall eth2.140. Network connectivity restored for all endpoints except host-access-4 which still requires additional troubleshooting beyond the scope of the current repair.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 28 accepted of 34 tool calls |
| repeat_action_rate | 3 repeated of 34 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | submission with the repair not passed |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | insufficient_change; apply calls {'previewed': 1, 'applied': 1}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'search': 2, 'check_config': 24, 'model_graph': 3, 'apply_config': 2, 'validate': 3} |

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
* record: [`records/dhcp_dns.dhcp_provisioning.m1.json`](../../../records/dhcp_dns.dhcp_provisioning.m1.json)
* trace: [`logs/traces/dhcp_dns.dhcp_provisioning.m1/`](../../../logs/traces/dhcp_dns.dhcp_provisioning.m1/)
* judge log: [`logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log`](../../../logs/judge/dhcp_dns.dhcp_provisioning.m1.judge.log)
