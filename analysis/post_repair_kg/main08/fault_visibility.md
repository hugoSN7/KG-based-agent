# kgfv on the fault alone — campaign main08, campus_small

Updated 2026-11-25T11:33:28+00:00. Written by `analysis/post_repair_kg/fault_visibility.py`.

For every fault of the campaign, the knowledge graph of the judge's `before_sut` read (every device after the fault was injected, before the agent started) is built with the same pipeline as the post-repair graphs and verified with `kgfv verify`. Each episode is then read through three kgfv runs: the healthy baseline, the fault alone, and the network the agent left (the post-repair run of `bilan_kgfv.md`). A rule is *worse* than at healthy when its status is worse or it has more findings.

- The fault is **visible** to kgfv when at least one rule is worse with the fault than at healthy.
- A rule the fault made worse is **cleared** when it is no longer worse after the agent, **remaining** otherwise.
- A rule worse after the agent but not with the fault alone was **introduced** by the agent.

Rules are compared, not findings: an agent that cleared the fault and broke the same rule elsewhere reads as *remaining*. Every subject of a model received the same fault (same scenario seed), so one graph per fault is built, from the first cell's reads.

## Which faults kgfv sees

**72 of 80 faults are visible to kgfv** (0 not verified).

| scenario family | faults | visible | rules the faults make worse (faults) |
|---|---|---|---|
| `combined.dhcp_provisioning__vlan_misconfiguration` | 2 | 2 | `HLD_LAN_DHCP_ENABLED` (2) |
| `combined.dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2) |
| `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2) |
| `combined.disable_interface__disable_routing` | 2 | 0 | – |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration` | 2 | 2 | `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement` | 2 | 2 | `FW_POLICY_CONFLICT` (2), `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.disable_interface__disable_routing__remove_ip` | 2 | 0 | – |
| `combined.disable_interface__disable_routing__wrong_routing_table` | 2 | 0 | – |
| `combined.disable_interface__disable_routing__wrong_routing_table__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_INTER_POP_ROUTING` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2), `ROUTE_MISSING_EXIT_INTERFACE` (2), `ROUTE_NEXT_HOP_UNREACHABLE` (2) |
| `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2), `HLD_P1_PERMITS_ENFORCED` (2), `HLD_USF_DEFAULT_GATEWAY` (2), `IP_INVALID_ADDRESS` (2) |
| `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration` | 2 | 2 | `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration` | 2 | 2 | `HLD_DZF_INTERNET_EDGE` (2), `HLD_P1_PERMITS_ENFORCED` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2) |
| `combined.disable_interface__remove_ip` | 2 | 0 | – |
| `combined.disable_interface__remove_ip__wrong_routing_table` | 2 | 2 | `DP_FORWARDING_LOOP` (2) |
| `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_DEDICATED_DMZ_INTERFACE` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (2), `HLD_DZF_INTERNET_EDGE` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_MGMT_INTERFACE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_DMZ_ISOLATED_FROM_USERS` (2), `HLD_SEPARATION_OF_FUNCTIONS` (2), `HLD_USF_DEFAULT_GATEWAY` (2), `HLD_USF_INTERNET_GATEWAY` (2), `IP_INVALID_ADDRESS` (2) |
| `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration` | 2 | 2 | `FW_POLICY_CONFLICT` (2), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (2), `ROUTE_MISSING_EXIT_INTERFACE` (2), `ROUTE_NEXT_HOP_UNREACHABLE` (2) |
| `combined.disable_interface__wrong_routing_table` | 2 | 2 | `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2), `ROUTE_MISSING_EXIT_INTERFACE` (2), `ROUTE_NEXT_HOP_UNREACHABLE` (2) |
| `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration` | 2 | 2 | `HLD_LAN_DHCP_ENABLED` (2) |
| `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2), `HLD_USF_DEFAULT_GATEWAY` (2), `IP_INVALID_ADDRESS` (2) |
| `combined.disable_routing__drop_traffic_to_from_subnet` | 2 | 2 | `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.disable_routing__drop_traffic_to_from_subnet__wrong_routing_table__dhcp_provisioning` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_LAN_DHCP_ENABLED` (2), `HLD_P1_PERMITS_ENFORCED` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2), `ROUTE_MISSING_EXIT_INTERFACE` (2), `ROUTE_NEXT_HOP_UNREACHABLE` (2) |
| `combined.disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_PERMITS_ENFORCED` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_INTER_POP_ROUTING` (2) |
| `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `FW_POLICY_CONFLICT` (2) |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_INTERNET_EDGE` (2), `IP_INVALID_ADDRESS` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2) |
| `combined.disable_routing__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_INTER_POP_ROUTING` (2) |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_DEDICATED_DMZ_INTERFACE` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (2), `HLD_DZF_INTERNET_EDGE` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_MGMT_INTERFACE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_DMZ_ISOLATED_FROM_USERS` (2), `HLD_P1_PERMITS_ENFORCED` (2), `HLD_SEPARATION_OF_FUNCTIONS` (2), `HLD_USF_INTERNET_GATEWAY` (2) |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_LAN_DHCP_ENABLED` (2), `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_INTERNET_EDGE` (2), `HLD_P1_PERMITS_ENFORCED` (2), `IP_INVALID_ADDRESS` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2) |
| `combined.drop_traffic_to_from_subnet__vlan_misconfiguration` | 2 | 2 | `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `DP_FORWARDING_LOOP` (2), `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement` | 2 | 2 | `FW_MISSING_FROM_ZONE` (2), `FW_MISSING_TO_ZONE` (2), `HLD_P1_PERMITS_ENFORCED` (2) |
| `combined.remove_ip__dhcp_provisioning` | 2 | 2 | `HLD_DZF_INTERNET_EDGE` (2), `HLD_LAN_DHCP_ENABLED` (2), `IP_MISSING_INTERFACE` (2), `IP_MISSING_SUBNET_MEMBERSHIP` (2) |
| `combined.remove_ip__wrong_routing_table` | 2 | 2 | `HLD_DZF_DEDICATED_DMZ_INTERFACE` (2), `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (2), `HLD_DZF_INTERNET_EDGE` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_MGMT_INTERFACE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_DMZ_ISOLATED_FROM_USERS` (2), `HLD_SEPARATION_OF_FUNCTIONS` (2), `HLD_USF_INTERNET_GATEWAY` (2) |
| `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `DP_FORWARDING_LOOP` (2), `FW_POLICY_CONFLICT` (2), `HLD_USF_DEFAULT_GATEWAY` (2), `IP_INVALID_ADDRESS` (2) |
| `combined.remove_ip__zone_policy_enforcement` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_INTER_POP_ROUTING` (2) |
| `combined.remove_ip__zone_policy_enforcement__vlan_misconfiguration` | 2 | 2 | `DHCP_DNS_UNREACHABLE` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_P1_POPULATIONS_EXPLICIT` (2), `HLD_USF_INTER_POP_ROUTING` (2) |
| `combined.wrong_routing_table__dhcp_provisioning` | 2 | 2 | `DP_FORWARDING_LOOP` (2), `HLD_LAN_DHCP_ENABLED` (2) |
| `combined.wrong_routing_table__dhcp_provisioning__vlan_misconfiguration` | 2 | 2 | `HLD_DZF_DMZ_TERMINATION` (2), `HLD_DZF_INTER_DMZ_ENFORCEMENT` (2), `HLD_DZF_USER_TO_DMZ_BOTH_FW` (2), `HLD_LAN_DHCP_ENABLED` (2) |
| `combined.zone_policy_enforcement__vlan_misconfiguration` | 2 | 2 | `FW_POLICY_CONFLICT` (2) |

| fault | rules worse than at healthy | undecided |
|---|---|---|
| `combined.dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_LAN_DHCP_ENABLED` | – |
| `combined.dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_LAN_DHCP_ENABLED` | – |
| `combined.dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | – |
| `combined.dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | – |
| `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | – |
| `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | – |
| `combined.disable_interface__disable_routing.m1` | – | – |
| `combined.disable_interface__disable_routing.m1` | – | – |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | `FW_POLICY_CONFLICT`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | `FW_POLICY_CONFLICT`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__disable_routing__remove_ip.m1` | – | – |
| `combined.disable_interface__disable_routing__remove_ip.m1` | – | – |
| `combined.disable_interface__disable_routing__wrong_routing_table.m1` | – | – |
| `combined.disable_interface__disable_routing__wrong_routing_table.m1` | – | – |
| `combined.disable_interface__disable_routing__wrong_routing_table__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_interface__disable_routing__wrong_routing_table__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration.m1` | `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration.m1` | `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.disable_interface__remove_ip.m1` | – | – |
| `combined.disable_interface__remove_ip.m1` | – | – |
| `combined.disable_interface__remove_ip__wrong_routing_table.m1` | `DP_FORWARDING_LOOP` | – |
| `combined.disable_interface__remove_ip__wrong_routing_table.m1` | `DP_FORWARDING_LOOP` | – |
| `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | `FW_POLICY_CONFLICT`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | `FW_POLICY_CONFLICT`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_interface__wrong_routing_table.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_interface__wrong_routing_table.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_LAN_DHCP_ENABLED` | – |
| `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_LAN_DHCP_ENABLED` | – |
| `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | `DHCP_DNS_UNREACHABLE`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | `DHCP_DNS_UNREACHABLE`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__wrong_routing_table__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__wrong_routing_table__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement__vlan_misconfiguration.m3` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_PERMITS_ENFORCED`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement__vlan_misconfiguration.m3` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_PERMITS_ENFORCED`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_POLICY_CONFLICT` | – |
| `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `FW_POLICY_CONFLICT` | – |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.disable_routing__zone_policy_enforcement.m2` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.disable_routing__zone_policy_enforcement.m2` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table.m1` | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table.m1` | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | – |
| `combined.remove_ip__dhcp_provisioning.m1` | `HLD_DZF_INTERNET_EDGE`, `HLD_LAN_DHCP_ENABLED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.remove_ip__dhcp_provisioning.m1` | `HLD_DZF_INTERNET_EDGE`, `HLD_LAN_DHCP_ENABLED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | – |
| `combined.remove_ip__wrong_routing_table.m1` | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | – |
| `combined.remove_ip__wrong_routing_table.m1` | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | – |
| `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `FW_POLICY_CONFLICT`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `FW_POLICY_CONFLICT`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | – |
| `combined.remove_ip__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.remove_ip__zone_policy_enforcement.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | – |
| `combined.wrong_routing_table__dhcp_provisioning.m1` | `DP_FORWARDING_LOOP`, `HLD_LAN_DHCP_ENABLED` | – |
| `combined.wrong_routing_table__dhcp_provisioning.m1` | `DP_FORWARDING_LOOP`, `HLD_LAN_DHCP_ENABLED` | – |
| `combined.wrong_routing_table__dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_LAN_DHCP_ENABLED` | – |
| `combined.wrong_routing_table__dhcp_provisioning__vlan_misconfiguration.m1` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_LAN_DHCP_ENABLED` | – |
| `combined.zone_policy_enforcement__vlan_misconfiguration.m1` | `FW_POLICY_CONFLICT` | – |
| `combined.zone_policy_enforcement__vlan_misconfiguration.m1` | `FW_POLICY_CONFLICT` | – |

## What each agent did to what kgfv saw

| sut | judge | invisible_clean | invisible_introduced | cleared | cleared_introduced | remaining | undecided |
|---|---|---|---|---|---|---|---|
| qwen35-9b-think / KG_simple_context | success (10) | 3 | 0 | 5 | 2 | 0 | 0 |
| qwen35-9b-think / KG_simple_context | failure (30) | 1 | 0 | 1 | 3 | 25 | 0 |
| qwen35-9b-think / dumb_baseline | success (8) | 2 | 1 | 1 | 2 | 2 | 0 |
| qwen35-9b-think / dumb_baseline | failure (32) | 0 | 1 | 3 | 2 | 26 | 0 |
| qwen35-9b-think / full_baseline | success (7) | 1 | 1 | 2 | 2 | 1 | 0 |
| qwen35-9b-think / full_baseline | failure (33) | 0 | 2 | 2 | 1 | 28 | 0 |
| qwen38-27b-think / KG_simple_context | success (37) | 4 | 0 | 32 | 0 | 1 | 0 |
| qwen38-27b-think / KG_simple_context | failure (3) | 0 | 0 | 0 | 1 | 2 | 0 |
| qwen38-27b-think / dumb_baseline | success (37) | 4 | 0 | 32 | 1 | 0 | 0 |
| qwen38-27b-think / dumb_baseline | failure (3) | 0 | 0 | 1 | 0 | 2 | 0 |
| qwen38-27b-think / full_baseline | success (38) | 4 | 0 | 33 | 0 | 1 | 0 |
| qwen38-27b-think / full_baseline | failure (2) | 0 | 0 | 1 | 0 | 1 | 0 |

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
| qwen35-9b-think / KG_simple_context | 7 | 0 | 4 | 25 |
| qwen35-9b-think / dumb_baseline | 3 | 2 | 5 | 26 |
| qwen35-9b-think / full_baseline | 4 | 1 | 3 | 28 |
| qwen38-27b-think / KG_simple_context | 32 | 1 | 1 | 2 |
| qwen38-27b-think / dumb_baseline | 33 | 0 | 1 | 2 |
| qwen38-27b-think / full_baseline | 33 | 1 | 1 | 1 |

## Judge success, a fault rule remaining for kgfv (5)

| sut | scenario | judge | fault rules | remaining |
|---|---|---|---|---|
| KG_simple_context | `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | success | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `HLD_USF_DEFAULT_GATEWAY` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | success | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` |
| dumb_baseline | `combined.remove_ip__wrong_routing_table.m1` | success | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` |
| full_baseline | `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | success | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` |
| full_baseline | `combined.disable_interface__wrong_routing_table.m1` | success | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW` |

## Judge failure, the fault cleared for kgfv (15)

| sut | scenario | judge | fault rules | cleared |
|---|---|---|---|---|
| KG_simple_context | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | failure | `DP_FORWARDING_LOOP` | `DP_FORWARDING_LOOP` |
| KG_simple_context | `combined.disable_routing__drop_traffic_to_from_subnet.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `HLD_P1_PERMITS_ENFORCED` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table.m1` | failure | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `HLD_P1_PERMITS_ENFORCED` | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `HLD_P1_PERMITS_ENFORCED` |
| KG_simple_context | `combined.remove_ip__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` |
| dumb_baseline | `combined.dhcp_provisioning__vlan_misconfiguration.m1` | failure | `HLD_LAN_DHCP_ENABLED` | `HLD_LAN_DHCP_ENABLED` |
| dumb_baseline | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | failure | `DP_FORWARDING_LOOP` | `DP_FORWARDING_LOOP` |
| dumb_baseline | `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` |
| dumb_baseline | `combined.disable_routing__zone_policy_enforcement.m2` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `HLD_P1_PERMITS_ENFORCED` |
| dumb_baseline | `combined.zone_policy_enforcement__vlan_misconfiguration.m1` | failure | `FW_POLICY_CONFLICT` | `FW_POLICY_CONFLICT` |
| full_baseline | `combined.disable_routing__dhcp_provisioning__vlan_misconfiguration.m1` | failure | `HLD_LAN_DHCP_ENABLED` | `HLD_LAN_DHCP_ENABLED` |
| full_baseline | `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` |
| full_baseline | `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_P1_PERMITS_ENFORCED` | `DHCP_DNS_UNREACHABLE`, `HLD_P1_PERMITS_ENFORCED` |
| full_baseline | `combined.remove_ip__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` |

## Rules the agent introduced (56)

| sut | scenario | judge | fault rules | introduced |
|---|---|---|---|---|
| KG_simple_context | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `ROUTE_MISSING_FORWARDING_HINT` |
| KG_simple_context | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | failure | `FW_POLICY_CONFLICT`, `HLD_P1_PERMITS_ENFORCED` | `FW_ANY_ANY_PERMIT` |
| KG_simple_context | `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | success | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| KG_simple_context | `combined.disable_interface__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED`, `HLD_P1_DEFAULT_DENY`, `HLD_P1_DMZ_ISOLATED_FROM_USERS` |
| KG_simple_context | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | failure | `DP_FORWARDING_LOOP` | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`, `TOPO_MULTI_ATTACHMENT` |
| KG_simple_context | `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| KG_simple_context | `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | failure | `FW_POLICY_CONFLICT`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `DP_FORWARDING_LOOP` |
| KG_simple_context | `combined.disable_routing__drop_traffic_to_from_subnet.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY`, `IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| KG_simple_context | `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_POLICY_CONFLICT` | `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| KG_simple_context | `combined.disable_routing__zone_policy_enforcement.m2` | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `DP_FORWARDING_LOOP` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED` | `HLD_SEPARATION_OF_FUNCTIONS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | success | `HLD_P1_PERMITS_ENFORCED` | `FW_ANY_ANY_PERMIT`, `FW_POLICY_CONFLICT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table.m1` | failure | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `HLD_P1_PERMITS_ENFORCED` | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| KG_simple_context | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP` |
| KG_simple_context | `combined.remove_ip__wrong_routing_table.m1` | failure | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `DP_FORWARDING_LOOP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| KG_simple_context | `combined.wrong_routing_table__dhcp_provisioning.m1` | failure | `DP_FORWARDING_LOOP`, `HLD_LAN_DHCP_ENABLED` | `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_interface__disable_routing.m1` | failure | – | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `FW_RULE_SHADOWED`, `HLD_P1_LEAST_PRIVILEGE_BROAD` |
| dumb_baseline | `combined.disable_interface__disable_routing__wrong_routing_table.m1` | success | – | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_interface__drop_traffic_to_from_subnet__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_interface__drop_traffic_to_from_subnet__wrong_routing_table__vlan_misconfiguration.m1` | failure | `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `DP_FORWARDING_LOOP` |
| dumb_baseline | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | failure | `DP_FORWARDING_LOOP` | `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_routing__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `DP_FORWARDING_LOOP` |
| dumb_baseline | `combined.disable_routing__drop_traffic_to_from_subnet.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `DP_FORWARDING_LOOP`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement__vlan_misconfiguration.m3` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_PERMITS_ENFORCED`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_POLICY_CONFLICT` | `DP_FORWARDING_LOOP`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.disable_routing__remove_ip__wrong_routing_table__vlan_misconfiguration.m1` | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_RULE_SHADOWED`, `HLD_USF_DEFAULT_GATEWAY`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| dumb_baseline | `combined.disable_routing__zone_policy_enforcement.m2` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `DP_FORWARDING_LOOP`, `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning__vlan_misconfiguration.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_LAN_DHCP_ENABLED`, `HLD_P1_PERMITS_ENFORCED` | `DHCP_POOL_INCOMPLETE`, `FW_RULE_SHADOWED`, `HLD_USF_DEFAULT_GATEWAY` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__remove_ip__wrong_routing_table.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_INTERNET_EDGE`, `HLD_P1_PERMITS_ENFORCED`, `IP_INVALID_ADDRESS`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.drop_traffic_to_from_subnet__wrong_routing_table__zone_policy_enforcement.m1` | success | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_P1_PERMITS_ENFORCED` | `HLD_P1_DEFAULT_DENY` |
| dumb_baseline | `combined.remove_ip__dhcp_provisioning.m1` | success | `HLD_DZF_INTERNET_EDGE`, `HLD_LAN_DHCP_ENABLED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `DHCP_POOL_INCOMPLETE`, `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.remove_ip__wrong_routing_table.m1` | success | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `DP_FORWARDING_LOOP`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| dumb_baseline | `combined.remove_ip__wrong_routing_table__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `DP_FORWARDING_LOOP`, `FW_POLICY_CONFLICT`, `HLD_USF_DEFAULT_GATEWAY`, `IP_INVALID_ADDRESS` | `FW_RULE_SHADOWED` |
| dumb_baseline | `combined.remove_ip__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED`, `HLD_P1_LEAST_PRIVILEGE_BROAD` |
| full_baseline | `combined.disable_interface__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` | `ROUTE_MISSING_FORWARDING_HINT` |
| full_baseline | `combined.disable_interface__disable_routing.m1` | success | – | `FW_RULE_SHADOWED` |
| full_baseline | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m1` | failure | `HLD_P1_PERMITS_ENFORCED` | `HLD_DZF_INTERNET_EDGE`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` |
| full_baseline | `combined.disable_interface__disable_routing__drop_traffic_to_from_subnet__zone_policy_enforcement.m1` | failure | `FW_POLICY_CONFLICT`, `HLD_P1_PERMITS_ENFORCED` | `FW_RULE_SHADOWED` |
| full_baseline | `combined.disable_interface__disable_routing__remove_ip.m1` | failure | – | `HLD_DZF_INTERNET_EDGE`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` |
| full_baseline | `combined.disable_interface__disable_routing__wrong_routing_table.m1` | failure | – | `DP_FORWARDING_LOOP`, `IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| full_baseline | `combined.disable_interface__disable_routing__wrong_routing_table__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `FW_ANY_ANY_PERMIT`, `FW_RULE_SHADOWED`, `HLD_P1_DEFAULT_DENY`, `HLD_P1_DMZ_ISOLATED_FROM_USERS` |
| full_baseline | `combined.disable_interface__remove_ip__wrong_routing_table.m1` | failure | `DP_FORWARDING_LOOP` | `FW_RULE_SHADOWED`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| full_baseline | `combined.disable_interface__remove_ip__wrong_routing_table__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_DEFAULT_GATEWAY`, `HLD_USF_INTERNET_GATEWAY`, `IP_INVALID_ADDRESS` | `FW_ANY_ANY_PERMIT` |
| full_baseline | `combined.disable_interface__remove_ip__zone_policy_enforcement__vlan_misconfiguration.m1` | failure | `FW_POLICY_CONFLICT`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DEFAULT_DENY`, `OWL_FUNCTIONAL_VIOLATION` |
| full_baseline | `combined.disable_interface__wrong_routing_table.m1` | success | `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP`, `ROUTE_MISSING_EXIT_INTERFACE`, `ROUTE_NEXT_HOP_UNREACHABLE` | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `IP_DUPLICATE_ASSIGNMENT`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE`, `TOPO_MULTI_ATTACHMENT` |
| full_baseline | `combined.disable_routing__drop_traffic_to_from_subnet__vlan_misconfiguration.m2` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_P1_PERMITS_ENFORCED` | `FW_MISSING_FROM_ZONE`, `FW_MISSING_TO_ZONE` |
| full_baseline | `combined.disable_routing__remove_ip__dhcp_provisioning__zone_policy_enforcement.m1` | failure | `DHCP_DNS_UNREACHABLE`, `FW_POLICY_CONFLICT` | `DP_FORWARDING_LOOP` |
| full_baseline | `combined.drop_traffic_to_from_subnet__remove_ip__dhcp_provisioning.m1` | failure | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_P1_PERMITS_ENFORCED`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| full_baseline | `combined.remove_ip__dhcp_provisioning.m1` | success | `HLD_DZF_INTERNET_EDGE`, `HLD_LAN_DHCP_ENABLED`, `IP_MISSING_INTERFACE`, `IP_MISSING_SUBNET_MEMBERSHIP` | `FW_RULE_SHADOWED`, `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| full_baseline | `combined.remove_ip__wrong_routing_table.m1` | failure | `HLD_DZF_DEDICATED_DMZ_INTERFACE`, `HLD_DZF_DMZ_TERMINATION`, `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`, `HLD_DZF_INTERNET_EDGE`, `HLD_DZF_INTER_DMZ_ENFORCEMENT`, `HLD_DZF_MGMT_INTERFACE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_DMZ_ISOLATED_FROM_USERS`, `HLD_SEPARATION_OF_FUNCTIONS`, `HLD_USF_INTERNET_GATEWAY` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
| full_baseline | `combined.remove_ip__zone_policy_enforcement.m1` | success | `DHCP_DNS_UNREACHABLE`, `HLD_DZF_USER_TO_DMZ_BOTH_FW`, `HLD_P1_POPULATIONS_EXPLICIT`, `HLD_USF_INTER_POP_ROUTING` | `IP_MULTIPLE_ADDRESSES_ON_INTERFACE` |
