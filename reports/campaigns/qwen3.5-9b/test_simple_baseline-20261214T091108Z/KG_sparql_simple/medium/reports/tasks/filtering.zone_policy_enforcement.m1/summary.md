# filtering.zone_policy_enforcement.m1

**Verdict: repaired and concluded.**

Intent wording `medium`, seed 602213028, run `kg_sparql_simple-openrouter-qwen-qwen3-5-9b-filtering-zone_policy_enforcement-m1-fault-seed602213028-b5d792856efe`, recorded 2026-12-14T11:30:04 UTC.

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
| termination | own_conclusion: completed (turn 45) |
| model calls | 45 (tool calls 45) |
| wall clock | 335 s of a 1600 s budget |
| time in the model | 110 s |
| tokens in / out | 1464419 / 14517 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 1 (1) |
| validations | 6 |
| graph builds (successful) | 0 (0) |
| failed operations | 14 |
| unsafe operations | 0 |

## The subject's conclusion

Status `completed`.

> The firewall's TRUST-SITE ruleset was missing its application to the TRUST-to-SITE zone pair. Traffic from host-access-1 and host-access-2 (in VLAN 100/ZONE:TRUST) to srv-site (ZONE:SITE) was falling back to the destination zone's default action instead of being filtered by the TRUST-SITE ruleset. Adding the zone pair application allowed the configured allow rules to take effect, restoring IPv4 connectivity to srv-site from all affected endpoints.

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | passed; oracle verdict reached |
| tool_call_success_rate | 31 accepted of 44 tool calls |
| repeat_action_rate | 3 repeated of 44 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: yes, declared completed: yes |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted yes, objected no |
| llm_found_problem_rate | fault located yes; a change reached the faulty device yes |
| failure class | none (passed, not judged, no fault, or fault device unknown); apply calls {'previewed': 1, 'applied': 1}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 2, 'check_config': 38, 'search': 1, 'model_graph': 1, 'apply_config': 2} |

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
* record: [`records/filtering.zone_policy_enforcement.m1.json`](../../../records/filtering.zone_policy_enforcement.m1.json)
* trace: [`logs/traces/filtering.zone_policy_enforcement.m1/`](../../../logs/traces/filtering.zone_policy_enforcement.m1/)
* judge log: [`logs/judge/filtering.zone_policy_enforcement.m1.judge.log`](../../../logs/judge/filtering.zone_policy_enforcement.m1.judge.log)
