# combined.disable_interface__disable_routing.m1

**Verdict: not repaired.**

Intent wording `medium`, seed 536743856, run `kg_sparql_full-openrouter-qwen-qwen3-5-9b-combined-disable_interface__disable_routing-m1-fault-seed536743856-ff657f1f4706`, recorded 2026-12-11T13:57:06 UTC.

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
| termination | model_error: litellm.ServiceUnavailableError: ServiceUnavailableError: OpenrouterException - <!DOCTYPE html>
<!--[if lt IE 7]> <html class="no-js ie6 oldie" lang="en-US"> <![endif]-->
<!--[if IE 7]>    <html class (turn 94) |
| model calls | 94 (tool calls 93) |
| wall clock | 1012 s of a 1600 s budget |
| time in the model | 912 s |
| tokens in / out | 4184801 / 27202 |

## Operations

| operation | count |
|---|---|
| ANI reads (successful) | 0 (0) |
| device mutations (successful) | 0 (0) |
| validations | 5 |
| graph builds (successful) | 0 (0) |
| failed operations | 40 |
| unsafe operations | 0 |

## The subject's conclusion

No conclusion was returned.

Subject error: litellm.ServiceUnavailableError: ServiceUnavailableError: OpenrouterException - <!DOCTYPE html>
<!--[if lt IE 7]> <html class="no-js ie6 oldie" lang="en-US"> <![endif]-->
<!--[if IE 7]>    <html class="no-js ie7 oldie" lang="en-US"> <![endif]-->
<!--[if IE 8]>    <html class="no-js ie8 oldie" lang="en-US"> <![endif]-->
<!--[if gt IE 8]><!--> <html class="no-js" lang="en-US"> <!--<![endif]-->
<head

## How this episode counts in the evaluation parameters

| parameter | this episode |
|---|---|
| pass_rate | failed; oracle verdict reached |
| tool_call_success_rate | 54 accepted of 93 tool calls |
| repeat_action_rate | 0 repeated of 93 tool calls |
| time_limit_rate | within the budget |
| interaction_limit_rate | no limit hit (uncapped) |
| early_submission_rate | no; concluded by itself: no, declared completed: no |
| error_submission_rate | no |
| validator_error_detection_rate | validator consulted no, objected no |
| llm_found_problem_rate | fault located no; a change reached the faulty device no |
| failure class | diagnosis; apply calls {}, refusal kinds none |
| false_positive_rate | not a no-fault episode |
| ani_call_type_ratio | {'validate': 1, 'check_config': 81, 'model_graph': 10, 'search': 1} |

## Tools given to the agent

* tool sets: sparql_read, sparql_write, apply
* apply: `apply_graph_to_network`
* sparql_read: `search_sparql_examples`, `search_sparql_classes`, `execute_sparql_query`
* sparql_write: `search_sparql_update_examples`, `execute_sparql_update`
* apply_graph_to_network: offered
* direct device writes (update_config, update_object): withdrawn, graph only

## Graph writes refused before they ran

not_an_update 1, syntax 9.

## Files

* in this folder: `report.html` (the per-task report in the shared format), `summary.json`, `timeline.json`, `tool_calls.json`, `knowledge_graph.json`, `evaluation_parameters.json`, `provenance.json`
* record: [`records/combined.disable_interface__disable_routing.m1.json`](../../../records/combined.disable_interface__disable_routing.m1.json)
* trace: [`logs/traces/combined.disable_interface__disable_routing.m1/`](../../../logs/traces/combined.disable_interface__disable_routing.m1/)
* judge log: [`logs/judge/combined.disable_interface__disable_routing.m1.judge.log`](../../../logs/judge/combined.disable_interface__disable_routing.m1.judge.log)
