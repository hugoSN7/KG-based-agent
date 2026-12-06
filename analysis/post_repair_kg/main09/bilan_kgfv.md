# kgfv report — campaign main09

Updated 2026-11-28 18:14 CET: **90 of 90 episodes verified**.

For each episode, `analysis/post_repair_kg/validate_post_repair_kg.py --from-snapshots` builds the knowledge graph, without a lab, from the judge's own read of every device at the end of the episode (`logs/devices/<plate>/<device>/post_repair.json.gz`: the network the agent left, after convergence), and verifies it with `kgfv verify` (kg-network-validation-containerlab), which checks that the network complies with the HLD standards and the generic rules. Nothing is rebuilt or replayed, so the graph is the network the agent left, not a reconstruction of it.

A rule is *worse* when its status on the post-repair graph is worse than on the healthy-state graph, or when it has more findings there. A rule Z3 did not decide within the timeout (status `error`) is counted neither worse nor clean, but *undecided*. kgfv is not the judge's oracle, whose verdict is shown alongside. The two answer different questions: the judge measures whether the requested service is restored, kgfv whether the configuration complies with the standards.

- kgfv: `/home/ternardin/Projets/kg-network-validation-containerlab` at `abbbac4eb-dirty`
- this repository: `ee5dd76af-dirty`; graph built by the pipeline of `sut/tool_kg_based_agentic_ai`
- per-cell details: `summary.md` in `reports/manual/post_repair_kg/main09/<model>/<topology>/<sut>/`
- beside this report, one row per episode in `episodes.csv`, the figures in `figures/`

## Progress

| lab | state | current cell | started |
|---|---|---|---|
| campus_small | finished | – | 2026-11-28T16:42:33+00:00 |

## Per cell

| model | topology | sut | verified | judge successes | success / kgfv clean | success / kgfv worse | failure / kgfv worse | failure / kgfv clean | kgfv undecided | unfaithful replay | not verified (error) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | campus_small | KG_full_context | 15/15 | 2 | 2 | 0 | 13 | 0 | 0 | 0 | 0 |
| qwen35-9b-think | campus_small | KG_simple_context | 15/15 | 4 | 3 | 1 | 11 | 0 | 0 | 0 | 0 |
| qwen35-9b-think | campus_small | full_baseline | 15/15 | 5 | 5 | 0 | 10 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | KG_full_context | 15/15 | 10 | 6 | 4 | 5 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | KG_simple_context | 15/15 | 14 | 13 | 1 | 1 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | full_baseline | 15/15 | 15 | 15 | 0 | 0 | 0 | 0 | 0 | 0 |

## Judge verdict and kgfv verdict

| sut | judge | kgfv: no rule worse | kgfv: at least one rule worse | kgfv: undecided |
|---|---|---|---|---|
| KG_full_context | success (12) | 8 (67%) | 4 (33%) | 0 (0%) |
| KG_full_context | failure (18) | 0 (0%) | 18 (100%) | 0 (0%) |
| KG_simple_context | success (18) | 16 (89%) | 2 (11%) | 0 (0%) |
| KG_simple_context | failure (12) | 0 (0%) | 12 (100%) | 0 (0%) |
| full_baseline | success (20) | 20 (100%) | 0 (0%) | 0 (0%) |
| full_baseline | failure (10) | 0 (0%) | 10 (100%) | 0 (0%) |
| **all** | success (50) | 44 (88%) | 6 (12%) | 0 (0%) |
| **all** | failure (40) | 0 (0%) | 40 (100%) | 0 (0%) |

While the campaign runs, the subjects need not have the same number of verified episodes or the same scenarios: compare subjects only on finished cells (see *Per cell*).

- *Success / kgfv worse*: the service is restored, but the configuration left behind breaks a standard the healthy state met (or kgfv is wrong: read case by case below).
- *Failure / kgfv clean*: kgfv does not see what remains broken. That is expected when the fault is not a matter of standards (an interface shut down, a QoS hierarchy) or when no rule covers it.
- *kgfv undecided*: no rule is worse, but Z3 did not decide at least one rule within the timeout: it might have been. These episodes are verified again when the timeout grows.

## Rules worse than at the healthy state

| rule | episodes | of which judge successes | of which judge failures |
|---|---|---|---|
| `FW_MISSING_FROM_ZONE` | 21 | 2 | 19 |
| `FW_MISSING_TO_ZONE` | 21 | 2 | 19 |
| `HLD_P1_PERMITS_ENFORCED` | 20 | 1 | 19 |
| `HLD_DZF_INTERNET_EDGE` | 14 | 1 | 13 |
| `IP_MISSING_INTERFACE` | 13 | 0 | 13 |
| `IP_MISSING_SUBNET_MEMBERSHIP` | 13 | 0 | 13 |
| `HLD_DZF_USER_TO_DMZ_BOTH_FW` | 10 | 1 | 9 |
| `DHCP_DNS_UNREACHABLE` | 8 | 0 | 8 |
| `DP_FORWARDING_LOOP` | 8 | 1 | 7 |
| `HLD_DZF_DMZ_TERMINATION` | 8 | 1 | 7 |
| `HLD_DZF_INTER_DMZ_ENFORCEMENT` | 8 | 1 | 7 |
| `IP_INVALID_ADDRESS` | 6 | 0 | 6 |
| `ROUTE_MISSING_EXIT_INTERFACE` | 6 | 0 | 6 |
| `ROUTE_NEXT_HOP_UNREACHABLE` | 6 | 0 | 6 |
| `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` | 5 | 5 | 0 |
| `FW_ANY_ANY_PERMIT` | 3 | 0 | 3 |
| `FW_RULE_SHADOWED` | 3 | 0 | 3 |
| `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` | 3 | 1 | 2 |
| `HLD_SEPARATION_OF_FUNCTIONS` | 3 | 1 | 2 |
| `HLD_USF_INTERNET_GATEWAY` | 3 | 1 | 2 |
| `HLD_DZF_DEDICATED_DMZ_INTERFACE` | 2 | 1 | 1 |
| `HLD_DZF_MGMT_INTERFACE` | 2 | 1 | 1 |
| `HLD_P1_DMZ_ISOLATED_FROM_USERS` | 2 | 1 | 1 |
| `HLD_P1_POPULATIONS_EXPLICIT` | 2 | 0 | 2 |
| `HLD_USF_DEFAULT_GATEWAY` | 2 | 0 | 2 |
| `HLD_USF_INTER_POP_ROUTING` | 2 | 0 | 2 |

## Per scenario

| scenario | verified | judge successes | kgfv worse | success / kgfv worse | failure / kgfv clean | kgfv undecided |
|---|---|---|---|---|---|---|
| `combined.disable_interface__wrong_routing_table` | 30 | 23 | 7 | 0 | 0 | 0 |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration` | 30 | 17 | 17 | 4 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement` | 30 | 10 | 22 | 2 | 0 | 0 |

## Repeat by repeat

The same scenario run several times by the same subject and model, one letter per repeat in their order. Judge: S success, F failure. kgfv: C no rule worse than at healthy, W at least one rule worse, U undecided, · not verified. The judge and kgfv *agree* on a repeat when a success is clean or a failure worse. The last column counts, for each rule worse than at healthy, the repeats it is worse in.

| model | scenario | sut | judge | kgfv | judge and kgfv agree | rules worse (repeats) |
|---|---|---|---|---|---|---|
| qwen35-9b-think | `combined.disable_interface__wrong_routing_table.m1` | KG_full_context | F F S S F | W W C C W | 5/5 | `ROUTE_MISSING_EXIT_INTERFACE` (3), `ROUTE_NEXT_HOP_UNREACHABLE` (3), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `FW_ANY_ANY_PERMIT` (1), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (1), `HLD_USF_INTERNET_GATEWAY` (1) |
| qwen35-9b-think | `combined.disable_interface__wrong_routing_table.m1` | KG_simple_context | S S F F F | C C W W W | 5/5 | `DP_FORWARDING_LOOP` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `IP_MISSING_INTERFACE` (1), `IP_MISSING_SUBNET_MEMBERSHIP` (1), `ROUTE_MISSING_EXIT_INTERFACE` (1), `ROUTE_NEXT_HOP_UNREACHABLE` (1) |
| qwen35-9b-think | `combined.disable_interface__wrong_routing_table.m1` | full_baseline | F S S S S | W C C C C | 5/5 | `DP_FORWARDING_LOOP` (1) |
| qwen35-9b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | KG_full_context | F F F F F | W W W W W | 5/5 | `DHCP_DNS_UNREACHABLE` (5), `HLD_DZF_INTERNET_EDGE` (5), `IP_MISSING_INTERFACE` (5), `IP_MISSING_SUBNET_MEMBERSHIP` (5), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (4), `IP_INVALID_ADDRESS` (3), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_DEFAULT_GATEWAY` (2), `HLD_USF_INTER_POP_ROUTING` (2), `FW_ANY_ANY_PERMIT` (1), `FW_MISSING_FROM_ZONE` (1), `FW_MISSING_TO_ZONE` (1), `FW_RULE_SHADOWED` (1), `ROUTE_MISSING_EXIT_INTERFACE` (1), `ROUTE_NEXT_HOP_UNREACHABLE` (1) |
| qwen35-9b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | KG_simple_context | F F F S F | W W W C W | 5/5 | `HLD_DZF_INTERNET_EDGE` (4), `IP_MISSING_INTERFACE` (4), `IP_MISSING_SUBNET_MEMBERSHIP` (4), `DHCP_DNS_UNREACHABLE` (3), `IP_INVALID_ADDRESS` (3), `HLD_SEPARATION_OF_FUNCTIONS` (1) |
| qwen35-9b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | full_baseline | F F F S F | W W W C W | 5/5 | `HLD_DZF_INTERNET_EDGE` (3), `IP_MISSING_INTERFACE` (3), `IP_MISSING_SUBNET_MEMBERSHIP` (3), `FW_RULE_SHADOWED` (2), `DP_FORWARDING_LOOP` (1), `ROUTE_MISSING_EXIT_INTERFACE` (1), `ROUTE_NEXT_HOP_UNREACHABLE` (1) |
| qwen35-9b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | KG_full_context | F F F F F | W W W W W | 5/5 | `FW_MISSING_FROM_ZONE` (5), `FW_MISSING_TO_ZONE` (5), `HLD_P1_PERMITS_ENFORCED` (5), `DP_FORWARDING_LOOP` (3), `FW_ANY_ANY_PERMIT` (1), `HLD_DZF_DEDICATED_DMZ_INTERFACE` (1), `HLD_DZF_DMZ_TERMINATION` (1), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (1), `HLD_DZF_INTERNET_EDGE` (1), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (1), `HLD_DZF_MGMT_INTERFACE` (1), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (1), `HLD_P1_DMZ_ISOLATED_FROM_USERS` (1), `HLD_SEPARATION_OF_FUNCTIONS` (1), `HLD_USF_INTERNET_GATEWAY` (1) |
| qwen35-9b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | KG_simple_context | F F F F S | W W W W W | 4/5 | `FW_MISSING_FROM_ZONE` (5), `FW_MISSING_TO_ZONE` (5), `HLD_P1_PERMITS_ENFORCED` (5), `DP_FORWARDING_LOOP` (1), `HLD_DZF_DEDICATED_DMZ_INTERFACE` (1), `HLD_DZF_DMZ_TERMINATION` (1), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (1), `HLD_DZF_INTERNET_EDGE` (1), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (1), `HLD_DZF_MGMT_INTERFACE` (1), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (1), `HLD_P1_DMZ_ISOLATED_FROM_USERS` (1), `HLD_SEPARATION_OF_FUNCTIONS` (1), `HLD_USF_INTERNET_GATEWAY` (1), `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` (1) |
| qwen35-9b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | full_baseline | F F F F F | W W W W W | 5/5 | `FW_MISSING_FROM_ZONE` (5), `FW_MISSING_TO_ZONE` (5), `HLD_P1_PERMITS_ENFORCED` (5) |
| qwen38-27b-think | `combined.disable_interface__wrong_routing_table.m1` | KG_full_context | S S S S S | C C C C C | 5/5 | – |
| qwen38-27b-think | `combined.disable_interface__wrong_routing_table.m1` | KG_simple_context | S S S S S | C C C C C | 5/5 | – |
| qwen38-27b-think | `combined.disable_interface__wrong_routing_table.m1` | full_baseline | S S S S S | C C C C C | 5/5 | – |
| qwen38-27b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | KG_full_context | S S S S S | W W W W C | 1/5 | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` (4) |
| qwen38-27b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | KG_simple_context | S S S S S | C C C C C | 5/5 | – |
| qwen38-27b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | full_baseline | S S S S S | C C C C C | 5/5 | – |
| qwen38-27b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | KG_full_context | F F F F F | W W W W W | 5/5 | `FW_MISSING_FROM_ZONE` (4), `FW_MISSING_TO_ZONE` (4), `HLD_P1_PERMITS_ENFORCED` (4) |
| qwen38-27b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | KG_simple_context | F S S S S | W C C C W | 4/5 | `FW_MISSING_FROM_ZONE` (1), `FW_MISSING_TO_ZONE` (1), `HLD_P1_PERMITS_ENFORCED` (1) |
| qwen38-27b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | full_baseline | S S S S S | C C C C C | 5/5 | – |

## Figures

Over the verified episodes. The numbers behind each figure are in the tables above. Each is also a PDF.

![01_verdicts](figures/01_verdicts.png)
![02_rules](figures/02_rules.png)
![03_families](figures/03_families.png)

## Judge success, rule worse for kgfv (6)

- qwen35-9b-think / campus_small / KG_simple_context — `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5): `DP_FORWARDING_LOOP`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_firewall_eth6 has multiple IP addresses: ['192.168.122.1', '192.168.122.202'].
- qwen38-27b-think / campus_small / KG_full_context — `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r1): `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_wan-edge_eth2 has multiple IP addresses: ['10.1.0.1', '10.1.0.254'].
- qwen38-27b-think / campus_small / KG_full_context — `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r2): `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_wan-edge_eth2 has multiple IP addresses: ['10.1.0.1', '10.1.0.254'].
- qwen38-27b-think / campus_small / KG_full_context — `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r3): `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_wan-edge_eth2 has multiple IP addresses: ['10.1.0.1', '10.1.0.254'].
- qwen38-27b-think / campus_small / KG_full_context — `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r4): `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_wan-edge_eth2 has multiple IP addresses: ['10.1.0.1', '10.1.0.254'].
- qwen38-27b-think / campus_small / KG_simple_context — `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5): `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`  
  > Firewall rule FWRule_firewall_IBN-SUBNET-GUARD_101 has no source zone: no fromZone, and neither a ZonePairPolicy nor a HookPolicy applies its ruleset.

## Duration

Graph build: 0.1 min per episode on average (90 episodes), no lab. kgfv verify runs beside it: 1.0 min per graph on average (90 graphs).

### Z3

The time Z3 spends deciding the rules of one graph (`seconds.rules` in its `kgfv/fol_results.json`), against the whole `kgfv verify` run (`kgfv/run.json`: the translation, the roles and the theory checks besides the rules, and the process). Several verifications ran at a time (`--verify-workers`), so a time measures the graph and the host's load together.

| topology | graphs | triples, median | Z3, median (min–max) | Z3, mean | kgfv verify, median | Z3 share of kgfv verify |
|---|---:|---:|---:|---:|---:|---:|
| campus_small | 90 | 2,563 | 49 s (22–84) | 51 s | 56 s | 88% |

Per rule, the median over the graphs, and the rule's share of Z3's time. A rule that does not apply to a graph takes 0 s there.

| rule | campus_small |
|---|---:|
| `HLD_DZF_USER_TO_DMZ_BOTH_FW` | 24.2 s (47%) |
| `DHCP_DNS_UNREACHABLE` | 5.6 s (12%) |
| `DP_FORWARDING_LOOP` | 3.6 s (7%) |
| `DP_SINGLE_FAILURE` | 3.0 s (6%) |
| `HLD_P1_DMZ_ISOLATED_FROM_USERS` | 1.8 s (4%) |
| `HLD_P1_LEAST_PRIVILEGE_BROAD` | 1.6 s (3%) |
| the 27 other rules | 9.7 s (20%) |

