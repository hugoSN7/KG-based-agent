# connectivity.disable_interface.m1

**Verdict: repaired and concluded.**

Intent wording `medium`, seed 420368576, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-connectivity-disable_interface-m1-fault-seed420368576-46bcc216848d`, recorded 2026-12-14T10:49:13 UTC.

## Outcome

| question | answer |
|---|---|
| repair oracle passed | yes |
| success (the oracle's verdict) | yes |
| lab healthy before the fault | yes |
| fault degraded the lab as expected | yes |
| unaffected paths preserved | yes (score 1.0) |
| non-regression | yes |
| network converged to the reference | yes |
| repair score | 1.0 |
| subject's own status | completed (verified yes) |
| judge lifecycle | completed |

## Execution

| measure | value |
|---|---|
| termination | own_conclusion: completed (turn 129) |
| model calls | 129 (tool calls 129) |
| wall clock | 868 s of a 1600 s budget |
| time in the model | 484 s |
| tokens in / out | 6688144 / 30450 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 8 |
| graph builds (successful) | 0 (0) |
| failed operations | 40 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> The firewall's vif 100 (eth1.100) VLAN interface was administratively down, blocking traffic from host-access-1 on VLAN 100 to reach DMZ servers and other subnets. Brought the interface administratively up by changing its admin_status from "down" to "up". All connectivity paths restored - host-access-1 can now reach web-dmz, sftp-dmz, host-access-2, host-access-3, dns-access-4, external1, and srv-site with 0% packet loss.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | passed; oracle verdict reached |
| tool_call_success_rate | 91 accepted of 128 tool calls |
| repeat_action_rate | 6 repeated of 128 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | none (passed, not judged, no fault, or fault device unknown); apply calls {'previewed': 1, 'applied': 1}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 4, 'search': 3, 'check_config': 118, 'model_graph': 1, 'apply_config': 2} |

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
