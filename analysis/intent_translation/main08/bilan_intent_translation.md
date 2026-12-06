# Intent translation report, campaign main08

Updated 2026-11-25 19:25 CET, **400 episodes** in 10 cells.

For each episode, `analysis/intent_translation/analyze_episodes.py` reads the record the judge wrote and derives what the agent did with its intent. How the episode ended, what the network was left with, how a repair was reached, what it cost, and the sequence of operations the agent ran. The judge's success is kept as it is. The labels are derived from the record, which the analysis does not change. Their exact rules are in the script's docstring.

- this repository at `3e6a5b5682-dirty`
- the records read, `reports/campaigns/main08/`
- beside this report, one row per episode in `episodes.csv`, one row per ANI operation (the trajectories) in `steps.csv.gz`, the figures in `figures/`
- the same analysis run in a notebook, with more plots and one episode step by step, [`../episodes.ipynb`](../episodes.ipynb)

## Per cell

| model | topology | sut | episodes | success | budget_exhausted | declared_failed | declared_completed_fault_remains |
|---|---|---|---|---|---|---|---|
| qwen35-9b-think | campus_small | KG_simple_context | 40 | 10 | 0 | 13 | 17 |
| qwen35-9b-think | campus_small | dumb_baseline | 40 | 8 | 0 | 16 | 16 |
| qwen35-9b-think | campus_small | full_baseline | 40 | 7 | 0 | 14 | 19 |
| qwen35-9b-think | campus_small | kg_simple_constraint_v2 | 40 | 2 | 0 | 18 | 20 |
| qwen35-9b-think | campus_small | kg_simple_direct_read | 40 | 7 | 0 | 13 | 20 |
| qwen38-27b-think | campus_small | KG_simple_context | 40 | 37 | 3 | 0 | 0 |
| qwen38-27b-think | campus_small | dumb_baseline | 40 | 37 | 3 | 0 | 0 |
| qwen38-27b-think | campus_small | full_baseline | 40 | 38 | 1 | 0 | 1 |
| qwen38-27b-think | campus_small | kg_simple_constraint_v2 | 40 | 30 | 10 | 0 | 0 |
| qwen38-27b-think | campus_small | kg_simple_direct_read | 40 | 35 | 5 | 0 | 0 |

## Per cell and intent wording

| model | sut | topology | intent | episodes | success | budget_exhausted | declared_failed | declared_completed_fault_remains |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | campus_small | medium | 40 | 10 | 0 | 13 | 17 |
| qwen35-9b-think | dumb_baseline | campus_small | medium | 40 | 8 | 0 | 16 | 16 |
| qwen35-9b-think | full_baseline | campus_small | medium | 40 | 7 | 0 | 14 | 19 |
| qwen35-9b-think | kg_simple_constraint_v2 | campus_small | medium | 40 | 2 | 0 | 18 | 20 |
| qwen35-9b-think | kg_simple_direct_read | campus_small | medium | 40 | 7 | 0 | 13 | 20 |
| qwen38-27b-think | KG_simple_context | campus_small | medium | 40 | 37 | 3 | 0 | 0 |
| qwen38-27b-think | dumb_baseline | campus_small | medium | 40 | 37 | 3 | 0 | 0 |
| qwen38-27b-think | full_baseline | campus_small | medium | 40 | 38 | 1 | 0 | 1 |
| qwen38-27b-think | kg_simple_constraint_v2 | campus_small | medium | 40 | 30 | 10 | 0 | 0 |
| qwen38-27b-think | kg_simple_direct_read | campus_small | medium | 40 | 35 | 5 | 0 | 0 |

## The agents on the same episodes, two by two

Each scenario at each wording and topology ran once per agent, so the episodes pair up. `only` counts the pairs one agent repaired and the other did not (exact McNemar test). On the pairs both repaired, the second comparison counts the pairs in which only one agent wrote to the live network again after one of its public checks had failed (exact sign test).

`KG_simple_context` against `dumb_baseline`

| model | pairs | only KG_simple_context repaired | only dumb_baseline repaired | p | both repaired | only KG_simple_context wrote again | only dumb_baseline wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 6 | 4 | 0.75 | 4 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 3 | 3 | 1.00 | 34 | 3 | 5 | 0.73 |

`KG_simple_context` against `full_baseline`

| model | pairs | only KG_simple_context repaired | only full_baseline repaired | p | both repaired | only KG_simple_context wrote again | only full_baseline wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 5 | 2 | 0.45 | 5 | 1 | 0 | 1.00 |
| qwen38-27b-think | 40 | 2 | 3 | 1.00 | 35 | 4 | 8 | 0.39 |

`KG_simple_context` against `kg_simple_constraint_v2`

| model | pairs | only KG_simple_context repaired | only kg_simple_constraint_v2 repaired | p | both repaired | only KG_simple_context wrote again | only kg_simple_constraint_v2 wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 8 | 0 | 0.0078 | 2 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 8 | 1 | 0.04 | 29 | 3 | 2 | 1.00 |

`KG_simple_context` against `kg_simple_direct_read`

| model | pairs | only KG_simple_context repaired | only kg_simple_direct_read repaired | p | both repaired | only KG_simple_context wrote again | only kg_simple_direct_read wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 6 | 3 | 0.51 | 4 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 4 | 2 | 0.69 | 33 | 2 | 3 | 1.00 |

`dumb_baseline` against `full_baseline`

| model | pairs | only dumb_baseline repaired | only full_baseline repaired | p | both repaired | only dumb_baseline wrote again | only full_baseline wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 5 | 4 | 1.00 | 3 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 0 | 1 | 1.00 | 37 | 7 | 12 | 0.36 |

`dumb_baseline` against `kg_simple_constraint_v2`

| model | pairs | only dumb_baseline repaired | only kg_simple_constraint_v2 repaired | p | both repaired | only dumb_baseline wrote again | only kg_simple_constraint_v2 wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 8 | 2 | 0.11 | 0 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 7 | 0 | 0.02 | 30 | 5 | 2 | 0.45 |

`dumb_baseline` against `kg_simple_direct_read`

| model | pairs | only dumb_baseline repaired | only kg_simple_direct_read repaired | p | both repaired | only dumb_baseline wrote again | only kg_simple_direct_read wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 6 | 5 | 1.00 | 2 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 3 | 1 | 0.62 | 34 | 3 | 3 | 1.00 |

`full_baseline` against `kg_simple_constraint_v2`

| model | pairs | only full_baseline repaired | only kg_simple_constraint_v2 repaired | p | both repaired | only full_baseline wrote again | only kg_simple_constraint_v2 wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 5 | 0 | 0.06 | 2 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 8 | 0 | 0.0078 | 30 | 8 | 1 | 0.04 |

`full_baseline` against `kg_simple_direct_read`

| model | pairs | only full_baseline repaired | only kg_simple_direct_read repaired | p | both repaired | only full_baseline wrote again | only kg_simple_direct_read wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 4 | 4 | 1.00 | 3 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 3 | 0 | 0.25 | 35 | 8 | 5 | 0.58 |

`kg_simple_constraint_v2` against `kg_simple_direct_read`

| model | pairs | only kg_simple_constraint_v2 repaired | only kg_simple_direct_read repaired | p | both repaired | only kg_simple_constraint_v2 wrote again | only kg_simple_direct_read wrote again | p |
|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | 40 | 0 | 5 | 0.06 | 2 | 0 | 0 | 1.00 |
| qwen38-27b-think | 40 | 0 | 5 | 0.06 | 30 | 2 | 5 | 0.45 |

## Failures, what the network and the agent were left with

`repaired` failures are episodes where the judge found the network repaired but the agent did not conclude `completed` with its verification. `passed without change` are failures whose repair phase passed although the agent changed nothing (the judge's `repair_without_change`). `fault device` is a failure in which the agent changed a device the fault changed. Only an agent that concluded leaves a diagnosis (`with a diagnosis`), and `diagnosis names it` counts those that name such a device.

| model | sut | failures | repaired | passed without change | fault remains | other path broken | fault device | other devices only | no change | with a diagnosis | diagnosis names it | fault not visible |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | 30 | 0 | 0 | 29 | 1 | 27 | 1 | 2 | 30 | 28 | 0 |
| qwen35-9b-think | dumb_baseline | 32 | 0 | 0 | 30 | 2 | 30 | 1 | 1 | 32 | 32 | 0 |
| qwen35-9b-think | full_baseline | 33 | 0 | 0 | 33 | 0 | 29 | 0 | 4 | 33 | 30 | 0 |
| qwen35-9b-think | kg_simple_constraint_v2 | 38 | 0 | 0 | 38 | 0 | 26 | 0 | 12 | 38 | 36 | 0 |
| qwen35-9b-think | kg_simple_direct_read | 33 | 0 | 0 | 33 | 0 | 25 | 0 | 8 | 33 | 32 | 0 |
| qwen38-27b-think | KG_simple_context | 3 | 0 | 0 | 3 | 0 | 3 | 0 | 0 | 3 | 3 | 0 |
| qwen38-27b-think | dumb_baseline | 3 | 0 | 0 | 3 | 0 | 2 | 0 | 1 | 2 | 2 | 0 |
| qwen38-27b-think | full_baseline | 2 | 0 | 0 | 2 | 0 | 2 | 0 | 0 | 2 | 2 | 0 |
| qwen38-27b-think | kg_simple_constraint_v2 | 10 | 0 | 0 | 10 | 0 | 1 | 0 | 9 | 6 | 6 | 0 |
| qwen38-27b-think | kg_simple_direct_read | 5 | 0 | 0 | 5 | 0 | 1 | 0 | 4 | 4 | 4 | 0 |

## Successes, how the repair was reached

`clean` is a success the post-repair check (`post_repair/`) finds identical to the healthy network.

| model | sut | successes | single_write | single_write_after_rejections | several_writes | no_write | with a repeated write | with a write after a failed check | clean | median public checks | median checks before first write |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | 10 | 0 | 0 | 10 | 0 | 9 | 10 | 0 | 7 | 1 |
| qwen35-9b-think | dumb_baseline | 8 | 0 | 0 | 8 | 0 | 8 | 8 | 0 | 4.5 | 0.5 |
| qwen35-9b-think | full_baseline | 7 | 0 | 0 | 7 | 0 | 7 | 6 | 0 | 6 | 0 |
| qwen35-9b-think | kg_simple_constraint_v2 | 2 | 0 | 0 | 2 | 0 | 2 | 2 | 0 | 3.5 | 1 |
| qwen35-9b-think | kg_simple_direct_read | 7 | 0 | 0 | 7 | 0 | 7 | 6 | 0 | 4 | 1 |
| qwen38-27b-think | KG_simple_context | 37 | 0 | 0 | 37 | 0 | 25 | 9 | 0 | 2 | 1 |
| qwen38-27b-think | dumb_baseline | 37 | 13 | 2 | 22 | 0 | 10 | 10 | 0 | 3 | 1 |
| qwen38-27b-think | full_baseline | 38 | 10 | 4 | 24 | 0 | 12 | 15 | 0 | 3.5 | 1 |
| qwen38-27b-think | kg_simple_constraint_v2 | 30 | 24 | 1 | 5 | 0 | 5 | 5 | 0 | 2 | 1 |
| qwen38-27b-think | kg_simple_direct_read | 35 | 20 | 4 | 11 | 0 | 11 | 10 | 0 | 2 | 1 |

## Cost

Medians per episode, over all episodes and over the successes.

| model | sut | episodes | n | seconds | first write s | tokens k | output k | LLM calls | operations | device reads | graph reads | live writes | rejected writes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | all | 40 | 1122 | 115 | 1203 | 26 | 33 | 49 | 0 | 0 | 5.5 | 9.5 |
| qwen35-9b-think | KG_simple_context | successes | 10 | 911 | 107 | 908 | 21 | 29 | 44 | 0 | 0 | 6 | 6.5 |
| qwen35-9b-think | dumb_baseline | all | 40 | 1015 | 152 | 3197 | 20 | 56 | 58 | 29 | 0 | 6 | 6 |
| qwen35-9b-think | dumb_baseline | successes | 8 | 753 | 151 | 1466 | 17 | 36 | 38 | 20 | 0 | 4.5 | 4.5 |
| qwen35-9b-think | full_baseline | all | 40 | 1166 | 245 | 2659 | 18 | 80 | 80 | 57 | 0 | 5 | 6 |
| qwen35-9b-think | full_baseline | successes | 7 | 1023 | 204 | 2240 | 16 | 62 | 62 | 42 | 0 | 6 | 3 |
| qwen35-9b-think | kg_simple_constraint_v2 | all | 40 | 938 | 263 | 2689 | 17 | 78 | 82 | 0 | 52 | 1 | 3 |
| qwen35-9b-think | kg_simple_constraint_v2 | successes | 2 | 497 | 255 | 1278 | 11 | 50 | 52 | 0 | 39 | 2 | 0 |
| qwen35-9b-think | kg_simple_direct_read | all | 40 | 861 | 190 | 1806 | 22 | 44 | 48 | 22 | 0 | 1 | 2 |
| qwen35-9b-think | kg_simple_direct_read | successes | 7 | 814 | 131 | 1224 | 16 | 36 | 43 | 22 | 0 | 3 | 1 |
| qwen38-27b-think | KG_simple_context | all | 40 | 1769 | 1141 | 248 | 28 | 7 | 18 | 0 | 0 | 3 | 1 |
| qwen38-27b-think | KG_simple_context | successes | 37 | 1750 | 1097 | 245 | 28 | 7 | 17 | 0 | 0 | 3 | 1 |
| qwen38-27b-think | dumb_baseline | all | 40 | 1406 | 793 | 370 | 21 | 9 | 11 | 2 | 0 | 2 | 0 |
| qwen38-27b-think | dumb_baseline | successes | 37 | 1385 | 746 | 355 | 20 | 9 | 11 | 2 | 0 | 2 | 0 |
| qwen38-27b-think | full_baseline | all | 40 | 1336 | 883 | 468 | 19 | 16 | 18 | 9 | 0 | 2 | 0 |
| qwen38-27b-think | full_baseline | successes | 38 | 1301 | 853 | 455 | 18 | 16 | 18 | 9 | 0 | 2 | 0 |
| qwen38-27b-think | kg_simple_constraint_v2 | all | 40 | 1995 | 1677 | 1002 | 29 | 40 | 48 | 0 | 36 | 1 | 0 |
| qwen38-27b-think | kg_simple_constraint_v2 | successes | 30 | 1759 | 1664 | 825 | 25 | 34 | 46 | 0 | 31 | 1 | 0 |
| qwen38-27b-think | kg_simple_direct_read | all | 40 | 1643 | 1185 | 552 | 22 | 15 | 22 | 6.5 | 0 | 1 | 0 |
| qwen38-27b-think | kg_simple_direct_read | successes | 35 | 1621 | 1198 | 524 | 22 | 14 | 20 | 6 | 0 | 1 | 0 |

## Agent errors

Episodes with at least one, and the total. An unsupported tool is a name the agent does not have, a text turn a tool call written as text.

| model | sut | unsupported tool episodes | total | tool call as text episodes | total | no action turn episodes | total | compile rejection episodes | total |
|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | 0 | 0 | 7 | 7 | 0 | 0 | 0 | 0 |
| qwen35-9b-think | dumb_baseline | 0 | 0 | 9 | 9 | 0 | 0 | 0 | 0 |
| qwen35-9b-think | full_baseline | 0 | 0 | 8 | 8 | 0 | 0 | 0 | 0 |
| qwen35-9b-think | kg_simple_constraint_v2 | 0 | 0 | 2 | 2 | 2 | 2 | 31 | 159 |
| qwen35-9b-think | kg_simple_direct_read | 0 | 0 | 2 | 2 | 2 | 2 | 27 | 117 |
| qwen38-27b-think | KG_simple_context | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | dumb_baseline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | full_baseline | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | kg_simple_constraint_v2 | 0 | 0 | 0 | 0 | 0 | 0 | 8 | 20 |
| qwen38-27b-think | kg_simple_direct_read | 0 | 0 | 0 | 0 | 0 | 0 | 11 | 23 |

## Trajectories

Each episode's ANI operations, those the agent called itself, in order, one letter per phase. Consecutive operations of the same phase make one letter, however many there are, so `ECEWCS` reads explore, check, explore, write, check, submit.

| letter | phase | operations |
|---|---|---|
| `E` | explore | `get_topology`, the device reads `get_running_config`, `get_state` and `get_object`, the graph build `build_knowledge_graph` and the graph reads `get_node`, `get_neighbors` and `lookup_ontology` |
| `M` | graph edit and compile | the graph edits `create_node`, `create_relationship`, `delete_node`, `delete_relationship`, `edit_predicate` and `update_node`, and an `apply_graph_to_network` that sent nothing: a dry run, which compiles the edits and previews them, or an apply the compiler refused. LangChain, which has no graph, never has one |
| `W` | live write | `update_config` and `update_object` for LangChain, an `apply_graph_to_network` that reached the network, its compiled edits sent as an `update_config`, for kg_constraint, and `rollback_config` for both |
| `C` | public check | `execute_validation`, the agent running the intent's public success criteria |
| `S` | submit | `submit_result`, the agent's conclusion |

A failed operation keeps its letter: a compile the compiler rejected stays an `M`, a write the ANI refused a `W`, a failing check a `C`. A call to a tool the agent does not have is left out, and so are the reads the agent did not call (the harness's before the first turn, the running configuration `apply_graph_to_network` reads). A sequence without `S` is an episode in which the agent never called `submit_result`. A `C` before the first `W` is a check run before anything was changed on the network. For kg_constraint, `ECEMEMWCS` reads explore, check, explore, edit the graph and compile, explore, edit and compile again, apply to the network, check, submit.

Below, per model and agent, the six most frequent sequences, the episodes that followed each and, among them, the judge's successes.

**qwen35-9b-think, KG_simple_context**, 29 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `CWCWCS` | 3 | 2 |
| `CWCWCWCWCWCWCWCWCWCWCS` | 3 | 1 |
| `CWCS` | 2 | 0 |
| `CWCWCWCWCWCS` | 2 | 1 |
| `WCWCWCWCWCS` | 2 | 2 |
| `WCWCS` | 2 | 1 |

**qwen35-9b-think, dumb_baseline**, 40 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `EWEWCECES` | 1 | 0 |
| `CEWEWECEWCECS` | 1 | 0 |
| `ECWECEWECEWEWECECECEWCEWCECECES` | 1 | 0 |
| `ECECECECECWEWEWEWEWECECECWEWEWCEWECEWEWCECEWECEWCEWCECEWCECEWCEWCECECWCEWECECS` | 1 | 0 |
| `EWECEWEWEWECEWEWCECECECWECEWCECECECECECEWCECECECES` | 1 | 0 |
| `WECWEWCEWECEWEWCWCWEWECS` | 1 | 0 |

**qwen35-9b-think, full_baseline**, 40 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `EWEWEWEWEWEWECS` | 1 | 1 |
| `ECECEWEWS` | 1 | 0 |
| `EWECECECEWCECWCEWEWCECWCWS` | 1 | 0 |
| `EWEWEWECEWEWEWECECEWCEWCS` | 1 | 1 |
| `EWECEWECECEWCECECECECECES` | 1 | 0 |
| `EWECECECECECEWCWCEWCECEWCECECEWCECECWCEWEWECS` | 1 | 0 |

**qwen35-9b-think, kg_simple_constraint_v2**, 40 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `EMEMWMEMEMWECEMEMEMEMEMEMECEMEMEMEMEMEMEMEM` | 1 | 0 |
| `EMWCES` | 1 | 0 |
| `ECEMWCEMWEMEMWCEMECEMWCES` | 1 | 0 |
| `ECEMWCECEMWCS` | 1 | 1 |
| `ECEMWCEMEWCEMEMWCECECS` | 1 | 0 |
| `EMWCEMEMEMCMWCMCS` | 1 | 0 |

**qwen35-9b-think, kg_simple_direct_read**, 38 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `EMWECS` | 2 | 0 |
| `ECEMWECES` | 2 | 0 |
| `EMWECE` | 1 | 0 |
| `ECEMWEMECECEMECMCECECS` | 1 | 0 |
| `EMWECEMWEMWECS` | 1 | 0 |
| `ECEMWECECEMCECECEMWECS` | 1 | 1 |

**qwen38-27b-think, KG_simple_context**, 8 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `CWCS` | 25 | 25 |
| `CWCWCS` | 5 | 5 |
| `WCWCS` | 3 | 3 |
| `WCWCWCS` | 2 | 2 |
| `CWC` | 2 | 0 |
| `W` | 1 | 1 |

**qwen38-27b-think, dumb_baseline**, 24 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `CEWCS` | 4 | 4 |
| `ECWCWCS` | 4 | 4 |
| `ECWCS` | 4 | 4 |
| `EWCS` | 3 | 3 |
| `CWCS` | 3 | 3 |
| `ECWEWCS` | 2 | 2 |

**qwen38-27b-think, full_baseline**, 25 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `ECWCS` | 7 | 7 |
| `ECEWECS` | 3 | 3 |
| `ECEWCS` | 3 | 3 |
| `ECWECS` | 3 | 3 |
| `ECECWCEWCS` | 2 | 2 |
| `ECECECWCS` | 2 | 1 |

**qwen38-27b-think, kg_simple_constraint_v2**, 25 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `ECEMWCS` | 11 | 11 |
| `ECECEMWCS` | 3 | 3 |
| `ECEMEMWCS` | 3 | 3 |
| `ECECECEMWCS` | 2 | 2 |
| `ECMEMWCS` | 1 | 1 |
| `ECECEMWCEMWCS` | 1 | 1 |

**qwen38-27b-think, kg_simple_direct_read**, 16 distinct sequences

| phases | episodes | successes |
|---|---|---|
| `ECEMWECS` | 15 | 15 |
| `ECMWECS` | 5 | 5 |
| `EMWECS` | 3 | 3 |
| `EMWECEMWECS` | 2 | 2 |
| `ECMWECEMWECS` | 2 | 2 |
| `EMWECMWECS` | 2 | 2 |

## Figures

The numbers behind each figure are in the tables above. Each is also a PDF.

![01_outcomes](figures/01_outcomes.png)
![02_families](figures/02_families.png)
![03_how_repaired](figures/03_how_repaired.png)
![04_retries](figures/04_retries.png)
![05_failures](figures/05_failures.png)
![06_cost](figures/06_cost.png)

## Concluded completed, the judge disagrees

The agent submitted `completed` and the judge's success is false.

| model | topology | sut | intent | scenario | outcome | network left | devices changed |
|---|---|---|---|---|---|---|---|
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall web-dmz |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__disable_routing__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | switch-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall router-wan sftp-dmz web-dmz |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | declared_completed_fault_remains | fault_remains | firewall web-dmz |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall router-wan switch-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_routing__drop_traffic_to_from_subnet.m1` | declared_completed_fault_remains | fault_remains | firewall |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | declared_completed_fault_remains | fault_remains | switch-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | declared_completed_fault_remains | fault_remains | none |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall sftp-dmz switch-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-4 sftp-dmz |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.drop_traffic_to_from_subnet__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall router-wan wan-edge |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.remove_ip__zone_policy_enforcement.m1` | declared_completed_fault_remains | other_path_broken | firewall srv-site switch-access-1 |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.wrong_routing_table__dhcp_provisioning.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-4 router-wan srv-site |
| qwen35-9b-think | campus_small | KG_simple_context | medium | `combined.zone_policy_enforcement__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | switch-access-1 |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.dhcp_provisioning__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-3 |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall web-dmz |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall sftp-dmz srv-site switch-access-2 wan-edge |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall srv-site wan-edge |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | external1 firewall router-wan |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-3 sftp-dmz |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | router-wan sftp-dmz srv-site switch-access-1 wan-edge |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | sftp-dmz switch-access-1 |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | declared_completed_fault_remains | fault_remains | sftp-dmz switch-access-1 |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | declared_completed_fault_remains | other_path_broken | firewall router-wan sftp-dmz |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall sftp-dmz |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-2 |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall web-dmz |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.wrong_routing_table__dhcp_provisioning.m1` | declared_completed_fault_remains | fault_remains | firewall host-access-4 router-wan |
| qwen35-9b-think | campus_small | dumb_baseline | medium | `combined.zone_policy_enforcement__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall switch-access-1 |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.dhcp_provisioning__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | none |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | sftp-dmz srv-site switch-access-2 wan-edge |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | declared_completed_fault_remains | fault_remains | firewall srv-site wan-edge web-dmz |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__disable_routing__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | sftp-dmz switch-access-2 |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | declared_completed_fault_remains | fault_remains | firewall sftp-dmz |
| qwen35-9b-think | campus_small | full_baseline | medium | `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | declared_completed_fault_remains | fault_remains | firewall switch-access-1 |

and 53 more in `episodes.csv`.

## Repaired, not concluded

The judge found the network repaired, but the agent gave up, ran out of budget or did not verify.

| model | topology | sut | intent | scenario | outcome | network left | devices changed |
|---|---|---|---|---|---|---|---|

## Repair phase passed without a change

The judge's repair and preservation phases passed although the agent changed no device (the judge's `repair_without_change`). Why, after the list.

| model | topology | sut | intent | scenario | outcome | network left | devices changed |
|---|---|---|---|---|---|---|---|

