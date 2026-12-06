# Post-repair KG validation

`validate_post_repair_kg.py` checks the network an agent left behind in a campaign. For every episode of one
campaign cell, it rebuilds that network on Containerlab, regenerates its knowledge graph from the devices and
runs the verifier of [formal-verification/](../../formal-verification/README.md), copied from
kg-network-validation-containerlab (`kgfv verify`: the structural checks and the 32 first-order rules decided by
Z3) on that graph. It is not a judge oracle. It changes no record and no reference file.

```bash
.venv/bin/python analysis/post_repair_kg/validate_post_repair_kg.py \
    --campaign main09 --model qwen35-9b-think --topology campus_small --sut KG_full_context
```

The four parameters name the cell:

- `reports/campaigns/<campaign>/<model>/<topology>/<sut>/` in the campaign-first layout (main08, main09).
- `reports/campaigns/<model>/<campaign>/<sut>/` for the earlier campaigns (`e19_…`, `netrepairarena-…`). There,
  the records are kept when the testbed they ran on is `--topology`.

`--list` shows the episodes the filters select (`--intent`, `--scenario 'qos.*'`, `--successes-only`) without
touching the lab.

## Without a lab: `--from-snapshots`

Since 2026-11-10 the judge keeps, for every subject, its own read of every device at the end of the episode,
after convergence, the oracles and priming: `logs/devices/<plate>/<device>/post_repair.json.gz`.
`--from-snapshots` builds the graph from those reads with `scripts/build_graph_from_snapshots.py`'s
`build_moment` and verifies it. No deployment, no fault, no replay: the graph is that of the network the agent
left, so there is no fidelity to check, and an episode takes about two minutes on campus_small (15 s for the
graph, about 100 s for `kgfv verify --no-explain`).

```bash
.venv/bin/python analysis/post_repair_kg/campaign.py run --campaign main09 --topology campus_small \
    --intent low --passes 1 --from-snapshots --verify-workers 1 --no-explain
```

The output and the bilan have the same layout as a lab run. What this mode cannot build is the healthy
baseline, which needs the lab at its reference state. Until there is one, no rule is compared: the cell
summaries say so, the bilan reports kgfv's absolute counts (episodes are `uncompared`, never `clean`), and
no figure is drawn. Running the script without `--from-snapshots` on the same output, once the lab is free,
builds the baseline alone (every episode is then done) and the next bilan compares them. An episode recorded
before 2026-11-10 has no `post_repair.json.gz` and is reported as not verified.

## What one episode goes through

1. The scenario is compiled again from its id and recorded seed, with the experiment suite that runs its
   domain on that testbed.
2. The lab is deployed fresh and its reference state applied. Then the fault is injected.
3. The agent's writes (`sut_result.device_changes`, the graph subjects' applies included) are replayed in
   order through the ANI's write path. The failed writes are replayed too.
4. The judge's three text snapshots are taken again (healthy, before_sut, after_sut).
5. The judge's convergence step runs. The Linux nodes are primed and every device is read as
   `get_running_config(format=json)`.
6. The graph is built by the subject pipeline's parse and kg stages. No GraphDB is involved.
7. `kgfv verify` runs on the graph, in the background while the next lab is prepared.

Once per output directory, the same read, build and verification run at the reference state (`healthy/`). The
campus labs already fail three kgfv rules there, so an episode is compared to that baseline. The comparison
uses each rule's status and its number of findings. It does not compare findings one by one, because a
finding's message names an example (a device pair, a witness packet) that two runs may pick differently.
A rule Z3 did not decide within the rule timeout (kgfv's `error` status) is *undecided*: it is compared
neither way, since its status says nothing about the network.

## Is the rebuilt network the agent's?

Each episode records two checks:

- `replay`: for every write, whether it ended as it did in the episode.
- `fidelity`: per device, the replay's change from healthy compared with the record's, for the fault
  (before_sut) and for the fault plus the agent (after_sut).

Changes are compared, not texts. A fresh deployment gives other interface indexes, MAC, link-local and
management addresses, and VyOS password salts. Those cancel out within one deployment. `summary.md` lists the
episodes whose replay differs from the record. Their graph may not be the network the agent left.

The lane episodes (lab `campus_small-b`…`-h`) ran on a lane copy of the topology descriptor, which this host
does not have. The replay uses the canonical descriptor. Both hashes are kept in `episode.json`, and the
fidelity check shows whether the difference mattered.

## Output

The default output directory is `reports/manual/post_repair_kg/<campaign>/<model>/<topology>/<sut>/`, which
git ignores (about 3 MB per episode):

| path | holds |
|---|---|
| `summary.md`, `episodes.json` | one row per episode: judge verdict, replay and fidelity, KG size, kgfv counts, rules worse or better than at healthy |
| `healthy/` | the baseline: `devices/`, `kg/healthy/*.ttl`, `kgfv/` |
| `<intent>/<plate>/episode.json` | the replay write by write, fidelity per device, phase timings |
| `<intent>/<plate>/devices/` | the text snapshots and diffs in the judge's layout, plus `post_repair.json.gz` (the graph's input) |
| `<intent>/<plate>/kg/post_repair/` | the graph (`instances_*.ttl`, `manifest.json`) |
| `<intent>/<plate>/kgfv/` | kgfv's own reports (`summary.md`, `REPORT.md`, `checks.json`, `findings.json`, …) |

A run that stops can be started again with the same command. It resumes where it stopped: the episodes
already verified are skipped, and those with a graph but no verification are only verified. `--no-resume`
redoes the selected episodes. A verification that left a rule undecided under a shorter `--rule-timeout`
than the current one is run again on the graph it has. The baseline is kept: remove `healthy/` to rebuild
it, for example after a change to the graph pipeline. `--summarize-only` rewrites the summary from what is there.

## A whole campaign

`campaign.py` runs this script over every cell of a campaign and keeps its bilan up to date:

```bash
# one lane per topology: each episode destroys and redeploys that topology's lab
.venv/bin/python analysis/post_repair_kg/campaign.py run --campaign main09 --topology campus_small --no-explain
# the bilan, rewritten each minute while a lane runs
.venv/bin/python analysis/post_repair_kg/campaign.py bilan --campaign main09 --watch 60
```

The cells are found in either layout: `<campaign>/<model>/<topology>/<sut>/` (main08, main09), or
`<model>/<campaign>/<sut>/<intent>/`, the layout the web interface exports a campaign in, where a cell's
topology is the testbed its records ran on (since 2026-11-19; `fault_visibility.py` too).
In either, an intent folder may hold repeats of the same scenarios instead of records
(`<intent>/r1/records/`, `r2/`, …, as main09 lays them out, since 2026-11-28). Each repeat's record is then
an episode of its own, kept under `<intent>/<repeat>/<plate>/` in the output and with a `repeat` column in
`episodes.csv`. The bilan adds a *Repeat by repeat* table (the judge's and kgfv's verdicts of every repeat
of a scenario, and the rules worse in how many of them), and `fault_visibility.py` builds each fault once,
from the first repeat.

A lane goes intent by intent (every cell's `high` episodes, then `medium`, then `low`), so the bilan
covers every model and subject early, and resumes like the script when started again. Lanes of
different topologies use different labs and can run at the same time. Each lane writes its state
to `reports/manual/post_repair_kg/<campaign>/lanes/<topology>.json`; `bilan --watch` stops once no
lane runs.

**The bilans are [main08/bilan_kgfv.md](main08/bilan_kgfv.md) and [main09/bilan_kgfv.md](main09/bilan_kgfv.md)**, with their CSV and figures beside them. A
lane after every cell, and `bilan`, write into `analysis/post_repair_kg/<campaign>/` (`--out` names another
folder, `--no-figures` skips the figures, `--sut` keeps to the cells of some subjects):

| path | holds |
|---|---|
| `bilan_kgfv.md` | the report, in English. It crosses the judge's verdict with kgfv's per cell, per subject, per rule and per scenario, and lists the episodes where they disagree. Its *Duration* ends with Z3's time per graph (since 2026-11-26), per topology from the smallest graph to the largest and per rule, from each verification's `kgfv/fol_results.json` |
| `episodes.csv` | one row per episode of the campaign, verified or not: the judge's verdict and phases, kgfv's verdict and its pairing with the judge's (`quadrant`), the rules worse, better and undecided against healthy, the replay's fidelity, kgfv's rule counts per status, the graph's size, the lab time (the graph build's, without a lab), `kgfv verify`'s time and Z3's on the rules (`kgfv_seconds`, `z3_seconds`) |
| `figures/` | three figures over the verified episodes, PNG and PDF: the two verdicts per model and agent, the rules worse than at healthy, the two verdicts per scenario family |

## The fault alone: `fault_visibility.py`

A post-repair rule worse than at healthy does not say whether it is the fault the agent left or damage
it did. `fault_visibility.py` builds, for every fault of a campaign, the graph of the judge's `before_sut`
read (after the fault, before the agent) with the same pipeline, verifies it, and reads each episode through
the three kgfv runs: whether kgfv sees the fault at all, which of its rules the agent cleared, which remain,
and which rules the agent made worse on its own. No lab; the healthy baseline must already be there.

```bash
.venv/bin/python analysis/post_repair_kg/fault_visibility.py run --campaign main09 --topology campus_small \
    --intent low --verify-workers 2
.venv/bin/python analysis/post_repair_kg/fault_visibility.py report --campaign main09 --topology campus_small
```

One graph per fault, from the first cell's reads: every subject of a model receives the same fault when its
scenario seed is the same, and an episode whose seed differs is left out. The report is
`analysis/post_repair_kg/<campaign>/fault_visibility.md`, with one row per episode in `fault_visibility.csv`;
the graphs and kgfv runs are in `reports/manual/post_repair_kg/<campaign>/<model>/<topology>/before_sut/`.
Rules are compared, not findings, so an agent that cleared the fault and broke the same rule elsewhere reads
as *remaining*. `--sut` keeps to some subjects' cells (the faults are then read from the first of them) and
`--out` names the report's folder, as for `campaign.py bilan`: with both, one subject verified on its own leaves
the campaign's report as it is (main08's `KG_full_context`, in `reports/campaigns/main08/KG_full_context/kgfv/`).

## Prerequisites and cost

- Docker and Containerlab, as for a judge run.
- the repository's [requirements.txt](../../requirements.txt) in the Python that runs the script (z3-solver
  for kgfv, pandas and matplotlib for the figures). kgfv is run from
  [formal-verification/](../../formal-verification/README.md) itself (`python -m kgfv`, that folder first on
  `PYTHONPATH`), so nothing is installed and the code verified with is the folder's. If
  `formal-verification/.venv` exists, its Python runs kgfv instead. `--kgfv-repo` or `KGFV_REPO` name another
  folder that holds the `kgfv` package.
- pandas and matplotlib for the bilan's figures. Without them the bilan
  and its CSV are written all the same, without the figures.
- **The script destroys and redeploys the lab named after the testbed (`campus_small`, …) for every
  episode.** It refuses to start if that lab is already deployed, unless `--replace-running-lab` is given. It
  destroys the lab at the end, unless `--keep-lab` is given.
- Measured on campus_medium (2026-11-04, five episodes), the lab part takes 8 to 10 minutes per episode:
  - deploy: 130 to 170 s
  - reference state: 210 to 230 s
  - convergence: about 65 s
  - read and graph build: about 30 s

  kgfv runs beside the lab (`--verify-workers`, 2 by default). It takes 5 to 10 minutes per graph with
  explanations, and 2.5 to 5 minutes with `--no-explain`. A 96-episode cell is therefore about 15 hours.
- The rule timeout is 1800 s on every topology. kgfv's own 300 s is short for campus_large, and on
  campus_medium beside a lab it left `HLD_DZF_USER_TO_DMZ_BOTH_FW` or `DHCP_DNS_UNREACHABLE` undecided in
  4 of 60 episodes (2026-11-05).

## What a clean kgfv result does not say

"No rule worse than at healthy" means that kgfv sees no new defect. It does not mean that the agent repaired
the network. On the first test episodes, kgfv at `1ad1677` gave the healthy verdict to two episodes the judge
scored as failures. In both, the regenerated graph does state the defect:

- `kg_constraint_graph_only`, `connectivity.disable_routing.high.m2`: the fault's VyOS forward filter with
  `default-action drop` is still there. It is a `HookPolicy` in the graph, and kgfv at `1ad1677` modelled only
  `ZonePairPolicy`. A kgfv that reads hooks (the change after `1ad1677`) fails it on two rules:
  `HLD_P1_PERMITS_ENFORCED` (the forward chain drops what six zone policies permit) and `DHCP_DNS_UNREACHABLE`.
  It also fails `connectivity.drop_traffic_to_from_subnet.high.m4`, where a jump into `IBN-SUBNET-GUARD`
  drops the ICMP of one DMZ subnet, on `HLD_P1_PERMITS_ENFORCED` alone.
- `kg_constraint_graph_only`, `qos.wan_shaping_policy_repair.high.m1`: the assured class is gone, the CORP
  traffic is in another class, and there is no default class left. No kgfv rule checks this.

Reading hooks made one parser gap matter. The rules an agent writes straight into a base chain
(`forward filter rule 10 action accept` in front of a `default-action drop`, in 7 main01 episodes,
6 of them judge successes) reached the graph nowhere, so kgfv would have read those repairs as a
chain that drops everything. Since 2026-11-04 the parser (here and in containerlab2kg) writes them as
rules of the chain's ruleset, and kgfv consults them by number with the chain's jumps.

To see what changed, read `devices/*/healthy_to_before_sut.diff` and `before_sut_to_after_sut.diff`, or
diff the triples of `kg/post_repair/` against `healthy/kg/healthy/`. The observed ARP entries differ on every
deployment.

Tests, which need no lab:

```bash
.venv/bin/python -m pytest -q analysis/post_repair_kg/tests
```
