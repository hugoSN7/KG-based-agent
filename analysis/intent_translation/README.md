# Intent translation analysis

`analyze_episodes.py` reads what each agent did with its intent in a campaign, from the records the judge wrote. It
keeps the judge's success boolean as it is and derives, per episode, how the episode ended, what the network was
left with, how a repair was reached, what it cost, and the sequence of operations the agent ran (the interaction
trajectory). It needs no lab and changes no record. A campaign of 1728 episodes takes a few seconds.

**The main08 report is [main08/bilan_intent_translation.md](main08/bilan_intent_translation.md)**, with its tables
and figures, and the data it was drawn from beside it in [main08/](main08/).

```bash
python3 analysis/intent_translation/analyze_episodes.py --campaign main08
```

`--model`, `--topology` and `--sut` narrow the cells, `--no-figures` skips the figures, `--out` writes elsewhere
than `analysis/intent_translation/<campaign>/`. `--pair A B` names two subjects compared on the same episodes, and
can be given more than once; by default kg_constraint_graph_only and langchain when both are there, else every two
subjects of the campaign in the order they are read (main08: KG_simple_context against dumb_baseline, against
full_baseline, then dumb_baseline against full_baseline). The retries figure compares the first pair, and with one
subject only the comparison and that figure are left out. The campaign is read in the
campaign-first layout, `reports/campaigns/<campaign>/<model>/<topology>/<sut>/<intent>/records/<plate>.json`, together
with `reports/campaigns/<campaign>/post_repair/episodes.json` when it is there (the `clean` column).

## Output

In `analysis/intent_translation/<campaign>/`

| path | holds |
|---|---|
| `bilan_intent_translation.md` | the report, in English. Outcomes per cell and per intent wording, the two agents on the same episodes, failures, successes, cost, agent errors, trajectories, figures, and the episodes to read |
| `episodes.csv` | one row per episode, with every label and count below |
| `steps.csv.gz` | one row per ANI operation in order, with the seconds since the agent started, whether the agent called it, the targets of a write and the error with identifiers and addresses taken out |
| `figures/` | six figures, PNG and PDF |

## Outcome labels

One label per episode, the first that applies. The exact rules are in the script's docstring.

| label | the episode |
|---|---|
| `success` | the judge's success |
| `budget_exhausted` | stopped at the 3600 s budget |
| `context_window_exceeded` | a request longer than the model's context window |
| `declared_failed` | the agent concluded `failed` itself |
| `declared_completed_fault_remains` | concluded `completed`, the judge's repair phase failed |
| `declared_completed_broke_other_path` | concluded `completed`, the judge's preservation phase failed |
| `not_converged` | concluded `completed`, the judge's phases passed, the network did not converge |
| `declared_completed_unverified` | concluded `completed` without its own verification, the judge's phases passed |

Beside it, `network_left` says what the judge found (repaired, passed without a change, fault remains, other path
broken), `located` whether the agent changed a device the fault changed, and `how` whether a success took one live
write, one after rejected attempts, or several. A live write is an ANI write that went through, for kg_constraint
the second step of `apply_graph_to_network`, which sends the compiled graph edits. For a fault on DHCP clients
only, `client_fault_replay` replays the commands the agent applied to the faulty devices on their `before_sut`
snapshot, without the lease renewal the judge and the ANI run, and says whether they give back the healthy
snapshot (`client_fault_missing`, what they leave out): the renewal undoes such a fault whatever the agent wrote, and
the bilan's "Repair phase passed without a change" section counts the successes it, not the agent, completed. A
write after a failed check is a
live write that follows an earlier one and a public check that failed between them, the clearest sign of trying on
the live network. The trajectory compresses the operations to phases, `E` explore, `M` graph edit and compile, `W`
live write, `C` public check, `S` submit.

## Prerequisites

- Python 3.10 and its standard library for the analysis and the bilan.
- pandas and matplotlib (in the repository's [requirements.txt](../../requirements.txt)) for the figures. Without them the
  bilan is written without figures.

## Limits

- Times are rebuilt from the model turns' seconds and the operations' durations, not from timestamps.
- `diagnosis_names_fault_device` is a name match on the agent's final diagnosis, and only an agent that concluded
  leaves one. It is not a judgement of the diagnosis.
- A repeated write is a later write to a device already written, which includes a repair in two parts on one device.
- The medians include every episode, also those stopped by the budget.

Tests, which need no lab:

```bash
python3 -m pytest -q analysis/intent_translation/tests
```
