# main09 / kgfv

kgfv's verdict on the network each of the 90 main09 episodes left: three scenarios of main08 run five times each by
`full_baseline`, `KG_simple_context` and `KG_full_context`, with Qwen3.5-9B and Qwen3.8-27B
([reports/campaigns/main09](../../../reports/campaigns/main09/README.md)). Verified on 2026-11-28, 90 of 90 episodes,
no rule left undecided.

- Each episode's graph is built without a lab from the judge's read of every device at the end of the episode
  (`post_repair.json.gz`), with the pipeline of `sut/tool_kg_based_agentic_ai`, and verified by `kgfv verify
  --no-explain --rule-timeout 1800` at `abbbac4` with NetworkManagementOntology at `9d33216` (the commit
  `formal-verification/ontology-catalog.yml` names). The bilan writes `abbbac4eb-dirty` because the nested submodule
  is checked out at `9d33216`: containerlab2kg pins `0a6af42`, which is on no remote. This repository is
  `ee5dd76af-dirty`: the repeat layout of main09 (`medium/r1` to `r5`) was added to the tool for this run.
- A rule is *worse* when its status is worse than on the healthy graph, or it has more findings there. Rules are
  compared, not findings. The fault alone is each scenario's `before_sut` read, verified the same way
  ([fault_visibility.md](fault_visibility.md)).

## The healthy baseline

There is no lab on the host this ran on. The baseline is the `post_repair` read of one main08 episode whose
configuration is the healthy one: 27B, `KG_simple_context`, `combined.dhcp_provisioning__vlan_misconfiguration.m1`,
lab `campus_small`. Its `healthy.txt` and `after_sut.txt` are the same on all 15 devices, once Linux address
lifetimes, interface indexes, MAC and link-local addresses are dropped. Why it stands for main08's baseline:

- The 113 main08 episodes in that case have, in [../main08/episodes.csv](../main08/episodes.csv) and
  [kg_simple_subjects/kgfv](../../../reports/campaigns/main08/kg_simple_subjects/kgfv/episodes.csv), no rule worse,
  better or undecided against main08's lab-built baseline, and the same counts: 103 pass, 5 info, 7 warn, 4 fail.
  The graph built here gives 2,563 triples and those counts.
- 11 main08 episodes, picked to cover 32 of the 35 rules main08 found worse, rebuilt and verified here against this
  baseline, give main08's rules worse and better, triples and counts per status exactly.
- main09 has main08's reference state (`c0bc9c66`) on every lane.

The same baseline is in every cell's `healthy/`, with its provenance in `healthy/copied_from.json`, under
`reports/manual/post_repair_kg/main09/`.

| file | holds |
|---|---|
| [bilan_kgfv.md](bilan_kgfv.md) | per cell, judge against kgfv, rules worse, per scenario, repeat by repeat, the disagreements |
| [episodes.csv](episodes.csv) | one row per episode, with its repeat |
| [fault_visibility.md](fault_visibility.md), [fault_visibility.csv](fault_visibility.csv) | the rules each fault makes worse, and whether the agent cleared them, left them or broke others |
| [figures/](figures/) | the bilan's figures |

## What it shows

- **kgfv and the judge agree on 84 of 90 repeats.** All 40 failures leave at least one rule worse than at
  healthy. 44 of 50 successes leave none. The 6 others are 1 of 11 9B successes and 5 of 39 27B successes, read
  one by one below.

- **kgfv's verdict repeats about as well as the judge's.** The 27B gives the same kgfv verdict five times in 7 of
  its 9 cells (the judge in 8), the 9B in 4 of 9 (the judge in 3). Which rules are worse varies more. With the 9B,
  `KG_full_context` on C leaves the three rules of the fault worse in 5 of 5 repeats, `DP_FORWARDING_LOOP` in 3,
  and 11 more rules in one repeat each, 10 of them in r4.

- **The 27B `KG_full_context` workaround on B is the four repairs kgfv flags.** r1 to r4 leave the default route
  of `srv-site` via 10.1.0.254 and add 10.1.0.254/24 on `wan-edge` eth2. kgfv flags exactly those four, with
  `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` (eth2 holds 10.1.0.1 and 10.1.0.254). r5 restores the route via 10.1.0.1 and
  is clean. The fault's own rule, `HLD_DZF_INTERNET_EDGE`, reads as cleared in the four: with 10.1.0.254 on
  `wan-edge`, the route resolves there as at healthy. kgfv sees the workaround by the address it adds, not by the
  route it leaves.

- **kgfv confirms the 9B false repair.** `KG_simple_context` on C, r5, a judge success: the three rules of the
  fault remain (`FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`: the drop rule and the
  unbound zone policy are in place), and 12 more are worse. Among them is `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` on
  `firewall` eth6 (192.168.122.1, the address of `external1`, beside 192.168.122.202), and a forwarding loop from a
  default route via 192.168.122.1.

- **The sixth success is dead configuration.** 27B, `KG_simple_context` on C, r5 removed the jump to
  `IBN-SUBNET-GUARD` and bound TRUST-UNTRUST again, but left the ruleset with its rule 101, a drop of
  172.16.2.0/24 that nothing references. `FW_MISSING_FROM_ZONE` and `FW_MISSING_TO_ZONE` count that rule. Clean
  repairs of C emptied the ruleset and kept the jump (`full_baseline` r1, `KG_simple_context` r2) or removed both
  (`full_baseline` r3). `fault_visibility.md` files this episode as *remaining*, because the
  comparison is per rule: the rule is the fault's, the finding is not.

- **Three 9B failures clear every rule of the fault and break something else.** `KG_simple_context` A r3 and
  `full_baseline` A r1 leave forwarding loops, from routes they added via transit addresses. `full_baseline` B r5
  adds a route to 10.0.2.0/24 via 10.255.254.2, which `firewall` cannot reach. kgfv calls them worse, as the judge
  calls them failures, but for the agent's damage, not for the fault.

- **The agents introduce rules in 22 episodes.** With the 9B, `KG_full_context` in 9 of 15, `full_baseline` in 5,
  `KG_simple_context` in 4 (9 against 5, p 0.27; against 4, p 0.14). With the 27B, only `KG_full_context`, in the
  four B workarounds (4 against 0, p 0.10). The most frequent is `DP_FORWARDING_LOOP`, in 8 episodes, all 9B.

- **kgfv sees part of each fault.** It sees A through the route to 10.1.0.0/24 via 192.0.2.1, B through the
  removed address 10.0.2.1 and the route of `srv-site`, and C through the unbound ruleset and the drop rule. No
  finding of a worse rule names eth1.100 (A), the prohibit route of `web-dmz` or Ethernet4 in VLAN 100 (B), or the
  blackhole route to 10.1.0.10/32 (C). The three `HLD_DZF` rules of A name neither: they remain worse in 4 9B
  failures of A, and every 9B repeat of A restored eth1.100 (table V9), so they come with the route. A clean kgfv result cannot say those four are repaired. Here every clean
  episode is a judge success, so it does not change a verdict.

- **Against the single run of main08.** main08's 9B `full_baseline` repair of A left 7 rules worse
  (`IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`, …). Its four repairs of A here are clean. With
  the 27B, main08 was clean on all six episodes of `full_baseline` and `KG_simple_context`, and here 28 of their 29
  successes are clean. main08's `KG_full_context`, verified afterwards
  ([reports/campaigns/main08/KG_full_context/kgfv](../../../reports/campaigns/main08/KG_full_context/kgfv/README.md)),
  is clean on A and C with the 27B and ran out of the budget on B with the route of `srv-site` wrong: the workaround
  four main09 repeats use does not appear in its single run.

- **Time.** 1.0 min of `kgfv verify` per graph, three at a time, of which Z3 takes 49 s at the median.
  `HLD_DZF_USER_TO_DMZ_BOTH_FW` takes 47% of Z3's time.

## Running it again

```bash
.venv/bin/python analysis/post_repair_kg/campaign.py run --campaign main09 --topology campus_small \
    --intent medium --from-snapshots --verify-workers 3 --no-explain
.venv/bin/python analysis/post_repair_kg/fault_visibility.py run --campaign main09 --topology campus_small \
    --intent medium --verify-workers 1
```

Both resume. They need each cell's `healthy/` in place (see above), kgfv beside this repository and its ontology
submodule checked out.
