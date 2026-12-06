# kgfv on the fault alone — campaign main09, campus_small

Updated 2026-11-28T17:16:51+00:00. Written by `analysis/post_repair_kg/fault_visibility.py`.

For every fault of the campaign, the knowledge graph of the judge's `before_sut` read (every device after the fault was injected, before the agent started) is built with the same pipeline as the post-repair graphs and verified with `kgfv verify`. Each episode is then read through three kgfv runs: the healthy baseline, the fault alone, and the network the agent left (the post-repair run of `bilan_kgfv.md`). A rule is *worse* than at healthy when its status is worse or it has more findings.

- The fault is **visible** to kgfv when at least one rule is worse with the fault than at healthy.
- A rule the fault made worse is **cleared** when it is no longer worse after the agent, **remaining** otherwise.
- A rule worse after the agent but not with the fault alone was **introduced** by the agent.

Rules are compared, not findings: an agent that cleared the fault and broke the same rule elsewhere reads as *remaining*. Every subject of a model received the same fault (same scenario seed), so one graph per fault is built, from the first cell's reads.

## Which faults kgfv sees

**6 of 6 faults are visible to kgfv** (0 not verified).

| scenario family | faults | visible | rules the faults make worse (faults) |
|---|---|---|---|
| `combined.disable_interface__wrong_routing_table` | 2 | 2 | `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2), `ROUTE_MISSING_EXIT_INTERFACE` (2), `ROUTE_NEXT_HOP_UNREACHABLE` (2) |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_INTERNET_EDGE` (2), `IP_INVALID_ADDRESS` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2) |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement` | 2 | 2 | `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2), `HLD_P1_PERMITS_ENFORCED` (2) |

| model | fault | rules worse than at healthy | undecided |
|---|---|---|---|
| qwen35-9b-think | `combined.disable_interface__wrong_routing_table.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| qwen35-9b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| qwen35-9b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | – |
| qwen38-27b-think | `combined.disable_interface__wrong_routing_table.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| qwen38-27b-think | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| qwen38-27b-think | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | – |

## What each agent did to what kgfv saw

| sut | judge | invisible_clean | invisible_introduced | cleared | cleared_introduced | remaining | undecided |
|---|---|---|---|---|---|---|---|
| qwen35-9b-think / KG_full_context | success (2) | 0 | 0 | 2 | 0 | 0 | 0 |
| qwen35-9b-think / KG_full_context | failure (13) | 0 | 0 | 0 | 0 | 13 | 0 |
| qwen35-9b-think / KG_simple_context | success (4) | 0 | 0 | 3 | 0 | 1 | 0 |
| qwen35-9b-think / KG_simple_context | failure (11) | 0 | 0 | 0 | 1 | 10 | 0 |
| qwen35-9b-think / full_baseline | success (5) | 0 | 0 | 5 | 0 | 0 | 0 |
| qwen35-9b-think / full_baseline | failure (10) | 0 | 0 | 0 | 2 | 8 | 0 |
| qwen38-27b-think / KG_full_context | success (10) | 0 | 0 | 6 | 4 | 0 | 0 |
| qwen38-27b-think / KG_full_context | failure (5) | 0 | 0 | 0 | 0 | 5 | 0 |
| qwen38-27b-think / KG_simple_context | success (14) | 0 | 0 | 13 | 0 | 1 | 0 |
| qwen38-27b-think / KG_simple_context | failure (1) | 0 | 0 | 0 | 0 | 1 | 0 |
| qwen38-27b-think / full_baseline | success (15) | 0 | 0 | 15 | 0 | 0 | 0 |
| qwen38-27b-think / full_baseline | failure (0) | 0 | 0 | 0 | 0 | 0 | 0 |

- `invisible_clean`: fault invisible to kgfv, nothing worse after the agent.
- `invisible_introduced`: fault invisible to kgfv, the agent made a rule worse.
- `cleared`: fault visible, every rule it made worse cleared, nothing introduced.
- `cleared_introduced`: fault visible and cleared, but the agent made another rule worse.
- `remaining`: fault visible, at least one of its rules still worse.
- `undecided`: a rule Z3 did not decide on one of the three graphs, nothing else to say.

## Where kgfv and the judge agree on the faults kgfv sees

Only the episodes whose fault is visible to kgfv: there, kgfv can say whether the fault is gone.

| sut | judge success, kgfv: cleared | judge success, kgfv: remaining | judge failure, kgfv: cleared | judge failure, kgfv: remaining |
|---|---|---|---|---|
| qwen35-9b-think / KG_full_context | 2 | 0 | 0 | 13 |
| qwen35-9b-think / KG_simple_context | 3 | 1 | 1 | 10 |
| qwen35-9b-think / full_baseline | 5 | 0 | 2 | 8 |
| qwen38-27b-think / KG_full_context | 10 | 0 | 0 | 5 |
| qwen38-27b-think / KG_simple_context | 13 | 1 | 0 | 1 |
| qwen38-27b-think / full_baseline | 15 | 0 | 0 | 0 |

## Judge success, a fault rule remaining for kgfv (2)

| model | sut | scenario | judge | fault rules | remaining |
|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5) | success | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` |
| qwen38-27b-think | KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5) | success | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` |

## Judge failure, the fault cleared for kgfv (3)

| model | sut | scenario | judge | fault rules | cleared |
|---|---|---|---|---|---|
| qwen35-9b-think | KG_simple_context | `combined.disable_interface__wrong_routing_table.m1` (r3) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| qwen35-9b-think | full_baseline | `combined.disable_interface__wrong_routing_table.m1` (r1) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| qwen35-9b-think | full_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r5) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` |

## Rules the agent introduced (22)

| model | sut | scenario | judge | fault rules | introduced |
|---|---|---|---|---|---|
| qwen35-9b-think | KG_full_context | `combined.disable_interface__wrong_routing_table.m1` (r1) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_USF_INTERNET_GATEWAY` |
| qwen35-9b-think | KG_full_context | `combined.disable_interface__wrong_routing_table.m1` (r2) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `FW_ANY_ANY_PERMIT` |
| qwen35-9b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r2) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTER_POP_ROUTING` |
| qwen35-9b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r3) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_ANY_ANY_PERMIT`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `FW_RULE_SHADOWED`, `HLD_DZF_USER_TO_DMZ_BOTH_FW` |
| qwen35-9b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r4) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW` |
| qwen35-9b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r5) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTER_POP_ROUTING`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| qwen35-9b-think | KG_full_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r2) | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP`, `FW_ANY_ANY_PERMIT` |
| qwen35-9b-think | KG_full_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r4) | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` |
| qwen35-9b-think | KG_full_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5) | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP` |
| qwen35-9b-think | KG_simple_context | `combined.disable_interface__wrong_routing_table.m1` (r3) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `DP_FORWARDING_LOOP` |
| qwen35-9b-think | KG_simple_context | `combined.disable_interface__wrong_routing_table.m1` (r4) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `DP_FORWARDING_LOOP` |
| qwen35-9b-think | KG_simple_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r2) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `HLD_SEPARATION_OF_FUNCTIONS` |
| qwen35-9b-think | KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` (r5) | success | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| qwen35-9b-think | full_baseline | `combined.disable_interface__wrong_routing_table.m1` (r1) | failure | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `DP_FORWARDING_LOOP` |
| qwen35-9b-think | full_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r1) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `DP_FORWARDING_LOOP` |
| qwen35-9b-think | full_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r2) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_RULE_SHADOWED` |
| qwen35-9b-think | full_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r3) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_RULE_SHADOWED` |
| qwen35-9b-think | full_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r5) | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| qwen38-27b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r1) | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| qwen38-27b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r2) | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| qwen38-27b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r3) | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| qwen38-27b-think | KG_full_context | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` (r4) | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
