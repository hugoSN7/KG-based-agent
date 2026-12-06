# kgfv report — campaign main08

Updated 2026-11-26 10:08 CET: **240 of 240 episodes verified**.

For each episode, `analysis/post_repair_kg/validate_post_repair_kg.py --from-snapshots` builds the knowledge graph, without a lab, from the judge's own read of every device at the end of the episode (`logs/devices/<plate>/<device>/post_repair.json.gz`: the network the agent left, after convergence), and verifies it with `kgfv verify` (kg-network-validation-containerlab), which checks that the network complies with the HLD standards and the generic rules. Nothing is rebuilt or replayed, so the graph is the network the agent left, not a reconstruction of it.

A rule is *worse* when its status on the post-repair graph is worse than on the healthy-state graph, or when it has more findings there. A rule Z3 did not decide within the timeout (status `error`) is counted neither worse nor clean, but *undecided*. kgfv is not the judge's oracle, whose verdict is shown alongside. The two answer different questions: the judge measures whether the requested service is restored, kgfv whether the configuration complies with the standards.

- kgfv: `/home/hsuzanne/kg-network-validation-containerlab` at `abbbac4eb`
- this repository: `3e6a5b568-dirty`; graph built by the pipeline of `sut/tool_kg_based_agentic_ai`
- per-cell details: `summary.md` in `reports/manual/post_repair_kg/main08/<model>/<topology>/<sut>/`
- beside this report, one row per episode in `episodes.csv`, the figures in `figures/`

## Progress

| lab | state | current cell | started |
|---|---|---|---|
| campus_small | finished | – | 2026-11-25T15:22:19+00:00 |

## Per cell

| model | topology | sut | verified | judge successes | success / kgfv clean | success / kgfv worse | failure / kgfv worse | failure / kgfv clean | kgfv undecided | unfaithful replay | not verified (error) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen35-9b-think | campus_small | KG_simple_context | 40/40 | 10 | 8 | 2 | 28 | 2 | 0 | 0 | 0 |
| qwen35-9b-think | campus_small | dumb_baseline | 40/40 | 8 | 3 | 5 | 29 | 3 | 0 | 0 | 0 |
| qwen35-9b-think | campus_small | full_baseline | 40/40 | 7 | 3 | 4 | 31 | 2 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | KG_simple_context | 40/40 | 37 | 36 | 1 | 3 | 0 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | dumb_baseline | 40/40 | 37 | 36 | 1 | 2 | 1 | 0 | 0 | 0 |
| qwen38-27b-think | campus_small | full_baseline | 40/40 | 38 | 37 | 1 | 1 | 1 | 0 | 0 | 0 |

## Judge verdict and kgfv verdict

| sut | judge | kgfv: no rule worse | kgfv: at least one rule worse | kgfv: undecided |
|---|---|---|---|---|
| KG_simple_context | success (47) | 44 (94%) | 3 (6%) | 0 (0%) |
| KG_simple_context | failure (33) | 2 (6%) | 31 (94%) | 0 (0%) |
| dumb_baseline | success (45) | 39 (87%) | 6 (13%) | 0 (0%) |
| dumb_baseline | failure (35) | 4 (11%) | 31 (89%) | 0 (0%) |
| full_baseline | success (45) | 40 (89%) | 5 (11%) | 0 (0%) |
| full_baseline | failure (35) | 3 (9%) | 32 (91%) | 0 (0%) |
| **all** | success (137) | 123 (90%) | 14 (10%) | 0 (0%) |
| **all** | failure (103) | 9 (9%) | 94 (91%) | 0 (0%) |

While the campaign runs, the subjects need not have the same number of verified episodes or the same scenarios: compare subjects only on finished cells (see *Per cell*).

- *Success / kgfv worse*: the service is restored, but the configuration left behind breaks a standard the healthy state met (or kgfv is wrong: read case by case below).
- *Failure / kgfv clean*: kgfv does not see what remains broken. That is expected when the fault is not a matter of standards (an interface shut down, a QoS hierarchy) or when no rule covers it.
- *kgfv undecided*: no rule is worse, but Z3 did not decide at least one rule within the timeout: it might have been. These episodes are verified again when the timeout grows.

## Rules worse than at the healthy state

| rule | episodes | of which judge successes | of which judge failures |
|---|---|---|---|
| `HLD_P1_PERMITS_ENFORCED` | 40 | 0 | 40 |
| `DHCP_DNS_UNREACHABLE` | 39 | 0 | 39 |
| `HLD_DZF_USER_TO_DMZ_BOTH_FW` | 35 | 3 | 32 |
| `FW_RULE_SHADOWED` | 24 | 5 | 19 |
| `HLD_DZF_DMZ_TERMINATION` | 24 | 2 | 22 |
| `HLD_DZF_INTER_DMZ_ENFORCEMENT` | 24 | 2 | 22 |
| `DP_FORWARDING_LOOP` | 21 | 2 | 19 |
| `FW_MISSING_FROM_ZONE` | 20 | 3 | 17 |
| `FW_MISSING_TO_ZONE` | 20 | 3 | 17 |
| `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` | 16 | 7 | 9 |
| `FW_POLICY_CONFLICT` | 14 | 1 | 13 |
| `HLD_DZF_INTERNET_EDGE` | 14 | 1 | 13 |
| `IP_MISSING_INTERFACE` | 13 | 0 | 13 |
| `IP_MISSING_SUBNET_MEMBERSHIP` | 13 | 0 | 13 |
| `ROUTE_MISSING_EXIT_INTERFACE` | 13 | 0 | 13 |
| `ROUTE_NEXT_HOP_UNREACHABLE` | 13 | 0 | 13 |
| `HLD_DZF_DEDICATED_DMZ_INTERFACE` | 12 | 2 | 10 |
| `HLD_P1_DMZ_ISOLATED_FROM_USERS` | 12 | 1 | 11 |
| `HLD_P1_POPULATIONS_EXPLICIT` | 12 | 0 | 12 |
| `HLD_USF_INTER_POP_ROUTING` | 12 | 0 | 12 |
| `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` | 11 | 1 | 10 |
| `HLD_SEPARATION_OF_FUNCTIONS` | 11 | 1 | 10 |
| `HLD_USF_DEFAULT_GATEWAY` | 11 | 2 | 9 |
| `HLD_DZF_MGMT_INTERFACE` | 10 | 1 | 9 |
| `HLD_USF_INTERNET_GATEWAY` | 10 | 1 | 9 |
| `FW_ANY_ANY_PERMIT` | 9 | 1 | 8 |
| `HLD_LAN_DHCP_ENABLED` | 8 | 0 | 8 |
| `IP_INVALID_ADDRESS` | 8 | 0 | 8 |
| `HLD_P1_DEFAULT_DENY` | 4 | 1 | 3 |
| `IP_DUPLICATE_ASSIGNMENT` | 4 | 1 | 3 |
| `DHCP_POOL_INCOMPLETE` | 2 | 1 | 1 |
| `HLD_P1_LEAST_PRIVILEGE_BROAD` | 2 | 0 | 2 |
| `ROUTE_MISSING_FORWARDING_HINT` | 2 | 0 | 2 |
| `TOPO_MULTI_ATTACHMENT` | 2 | 1 | 1 |
| `OWL_FUNCTIONAL_VIOLATION` | 1 | 0 | 1 |

## Per scenario

| scenario | verified | judge successes | kgfv worse | success / kgfv worse | failure / kgfv clean | kgfv undecided |
|---|---|---|---|---|---|---|
| `combined.dhcp_provisioning__vlan_misconfiguration` | 6 | 5 | 0 | 0 | 1 | 0 |
| `combined.dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__disable_routing` | 6 | 5 | 2 | 1 | 0 | 0 |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__disable_routing__remove_ip` | 6 | 5 | 1 | 0 | 0 | 0 |
| `combined.disable_interface__disable_routing__wrong_routing_table` | 6 | 4 | 2 | 1 | 1 | 0 |
| `combined.disable_interface__disable_routing__wrong_routing_table__zone_policy_enforcement` | 6 | 1 | 5 | 0 | 0 | 0 |
| `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 5 | 2 | 0 | 0 |
| `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__remove_ip` | 6 | 6 | 0 | 0 | 0 | 0 |
| `combined.disable_interface__remove_ip__wrong_routing_table` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning` | 6 | 2 | 3 | 0 | 1 | 0 |
| `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_interface__wrong_routing_table` | 6 | 5 | 2 | 1 | 0 | 0 |
| `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration` | 6 | 4 | 1 | 0 | 1 | 0 |
| `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 2 | 0 | 1 | 0 |
| `combined.disable_routing__drop_traffic_to_from_subnet` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration` | 6 | 2 | 4 | 0 | 0 | 0 |
| `combined.disable_routing__drop_traffic_to_from_subnet__wrong_routing_table__dhcp_provisioning` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement__vlan_misconfiguration` | 6 | 2 | 4 | 0 | 0 | 0 |
| `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration` | 6 | 6 | 1 | 1 | 0 | 0 |
| `combined.disable_routing__zone_policy_enforcement` | 6 | 4 | 3 | 1 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning` | 6 | 2 | 5 | 1 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__vlan_misconfiguration` | 6 | 4 | 2 | 1 | 1 | 0 |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement` | 6 | 4 | 3 | 1 | 0 | 0 |
| `combined.remove_ip__dhcp_provisioning` | 6 | 5 | 3 | 2 | 0 | 0 |
| `combined.remove_ip__wrong_routing_table` | 6 | 4 | 3 | 1 | 0 | 0 |
| `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.remove_ip__zone_policy_enforcement` | 6 | 2 | 3 | 1 | 2 | 0 |
| `combined.remove_ip__zone_policy_enforcement__vlan_misconfiguration` | 6 | 5 | 1 | 0 | 0 | 0 |
| `combined.wrong_routing_table__dhcp_provisioning` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.wrong_routing_table__dhcp_provisioning__vlan_misconfiguration` | 6 | 3 | 3 | 0 | 0 | 0 |
| `combined.zone_policy_enforcement__vlan_misconfiguration` | 6 | 3 | 2 | 0 | 1 | 0 |

## Figures

Over the verified episodes. The numbers behind each figure are in the tables above. Each is also a PDF.

![01_verdicts](figures/01_verdicts.png)
![02_rules](figures/02_rules.png)
![03_families](figures/03_families.png)

## Judge success, rule worse for kgfv (14)

- qwen35-9b-think / campus_small / KG_simple_context — `combined.disable_routing__zone_policy_enforcement.m2`: `DP_FORWARDING_LOOP`  
  > Packets to 10.0.128.128 loop between PhysicalChassis_firewall -> PhysicalChassis_firewall without ever being delivered. Caused by KG routes: Route_firewall_default_10_0_0_0_16_10_0_0_1.
- qwen35-9b-think / campus_small / KG_simple_context — `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1`: `FW_ANY_ANY_PERMIT`, `FW_POLICY_CONFLICT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`  
  > Rule 'TRUST-DMZ-75' (FWRuleset_firewall_TRUST-DMZ) accepts every packet; no packet escapes it (Z3: UNSAT).
- qwen35-9b-think / campus_small / dumb_baseline — `combined.disable_interface__disable_routing__wrong_routing_table.m1`: `FW_RULE_SHADOWED`  
  > In FWRuleset_firewall_DMZ-LOCAL, every packet rule 'DMZ-LOCAL-40' matches is first matched by 'DMZ-LOCAL-20 (ALLOW-GATEWAY-ping)' with the same action: it never changes a verdict.
- qwen35-9b-think / campus_small / dumb_baseline — `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1`: `FW_RULE_SHADOWED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_firewall_eth2_120 has multiple IP addresses: ['10.0.2.1', '10.0.2.120'].
- qwen35-9b-think / campus_small / dumb_baseline — `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1`: `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_DEFAULT_DENY`  
  > Firewall rule FWRule_firewall_IBN-SUBNET-GUARD_101 has no source zone: no fromZone, and neither a ZonePairPolicy nor a HookPolicy applies its ruleset.
- qwen35-9b-think / campus_small / dumb_baseline — `combined.remove_ip__dhcp_provisioning.m1`: `DHCP_POOL_INCOMPLETE`, `FW_RULE_SHADOWED`  
  > DHCP pool DHCPPool_firewall_KG_VLAN_100_10_0_0_0_24 needs managed subnet(s), low range(s), and high range(s).
- qwen35-9b-think / campus_small / dumb_baseline — `combined.remove_ip__wrong_routing_table.m1`: `DP_FORWARDING_LOOP`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_sftp-dmz_eth1 has multiple IP addresses: ['172.16.1.10', '192.168.122.1'].
- qwen35-9b-think / campus_small / full_baseline — `combined.disable_interface__disable_routing.m1`: `FW_RULE_SHADOWED`  
  > In FWRuleset_firewall_TRUST-DMZ, every packet rule 'TRUST-DMZ-40 (ALLOW-PING-junos-ping)' matches is first matched by 'TRUST-DMZ-25' with the same action: it never changes a verdict.
- qwen35-9b-think / campus_small / full_baseline — `combined.disable_interface__wrong_routing_table.m1`: `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`, `TOPO_MULTI_ATTACHMENT`  
  > L1 interface L1_firewall_eth7 is wired to multiple physical peers: ['L1_router-wan_eth1', 'L1_router-wan_eth2'].
- qwen35-9b-think / campus_small / full_baseline — `combined.remove_ip__dhcp_provisioning.m1`: `FW_RULE_SHADOWED`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_firewall_eth3 has multiple IP addresses: ['172.16.2.1', '172.16.2.254'].
- qwen35-9b-think / campus_small / full_baseline — `combined.remove_ip__zone_policy_enforcement.m1`: `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_srv-site_eth1 has multiple IP addresses: ['10.1.0.10', '192.0.2.10'].
- qwen38-27b-think / campus_small / KG_simple_context — `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1`: `HLD_USF_DEFAULT_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_firewall_eth2_140 has multiple IP addresses: ['10.0.4.1', '10.0.4.2'].
- qwen38-27b-think / campus_small / dumb_baseline — `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1`: `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`  
  > L3 interface L3_dns-access-4_eth1 has multiple IP addresses: ['10.0.3.2', '10.0.3.53'].
- qwen38-27b-think / campus_small / full_baseline — `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1`: `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`  
  > Firewall rule FWRule_firewall_IBN-SUBNET-GUARD_101 has no source zone: no fromZone, and neither a ZonePairPolicy nor a HookPolicy applies its ruleset.

## Judge failure, nothing new for kgfv (9)

| scenario | episodes |
|---|---|
| `combined.remove_ip__zone_policy_enforcement` | 2 |
| `combined.disable_interface__disable_routing__wrong_routing_table` | 1 |
| `combined.dhcp_provisioning__vlan_misconfiguration` | 1 |
| `combined.drop_traffic_to_from_subnet__vlan_misconfiguration` | 1 |
| `combined.zone_policy_enforcement__vlan_misconfiguration` | 1 |
| `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration` | 1 |
| `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement` | 1 |
| `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning` | 1 |

## Duration

Graph build: 0.3 min per episode on average (240 episodes), no lab. kgfv verify runs beside it: 1.7 min per graph on average (240 graphs).

### Z3

The time Z3 spends deciding the rules of one graph (`seconds.rules` in its `kgfv/fol_results.json`), against the whole `kgfv verify` run (`kgfv/run.json`: the translation, the roles and the theory checks besides the rules, and the process). Several verifications ran at a time (`--verify-workers`), so a time measures the graph and the host's load together.

| topology | graphs | triples, median | Z3, median (min–max) | Z3, mean | kgfv verify, median | Z3 share of kgfv verify |
|---|---:|---:|---:|---:|---:|---:|
| campus_small | 240 | 2,568 | 87 s (31–237) | 92 s | 100 s | 88% |

Per rule, the median over the graphs, and the rule's share of Z3's time. A rule that does not apply to a graph takes 0 s there.

| rule | campus_small |
|---|---:|
| `HLD_DZF_USER_TO_DMZ_BOTH_FW` | 42.2 s (47%) |
| `DHCP_DNS_UNREACHABLE` | 9.5 s (12%) |
| `DP_FORWARDING_LOOP` | 6.0 s (7%) |
| `DP_SINGLE_FAILURE` | 5.3 s (6%) |
| `HLD_P1_DMZ_ISOLATED_FROM_USERS` | 3.3 s (4%) |
| `HLD_P1_LEAST_PRIVILEGE_BROAD` | 2.9 s (3%) |
| the 27 other rules | 16.9 s (20%) |

