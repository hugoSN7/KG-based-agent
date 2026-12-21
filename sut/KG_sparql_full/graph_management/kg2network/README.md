# kg2network: the graph-to-network compiler of KG_sparql_full

The compiler turns an edit of the knowledge graph into native device commands. KG_sparql_full gives it two graphs:

- the **initial graph**, built from the network before the subject's first turn, which shows the injected fault;
- the **working graph**, after the subject's `execute_sparql_update` edits.

`prepare.compile_graphs(initial, working, kinds=..., device_data=...)` returns:

- the delta (`diff`);
- the evidence read from the device records (`native_evidence`);
- the ordered plan (`compile_delta`).

`plan.to_ani()` is the `update_config` payload: one entry per device, each with its commands and their rollback.

KG_sparql_full calls it from `apply_graph_to_network` (`graph_management/apply_graph.py`):
1. `prepare` reads the two graphs from their sealed Turtle;
2. it refreshes the device records (`apply_evidence.refresh_apply_evidence`);
3. it compiles the graphs and checks the payload;
4. `dispatch` sends the payload as one `update_config` and rolls back what landed if it failed.

A preview (`dry_run=true`) stops after `prepare`. A refusal is explained in the graph's terms by
`apply_feedback.explain_unrepresentable` and `explain_no_command`.

The package was ported from `ibn-agentic-ai-eval/sut/kg_constraint_agentic_ai/graph_management/kg2network`, which was
written against the base ontology. This copy reads **baseV2** only. `tests/test_kg2network_basev2_conformance.py`
holds it there: no code constant names a term baseV2 dropped, and every class and predicate the registry grants is
declared by `ontology/ontologyMultiLayers.ttl`.

## How it decides

- **Configuration facts only.** `diff` compares the individuals whose `:factKind` is `"configuration"`. Observed
  state (ARP and MAC tables, installed connected routes) never becomes a command.
- **Every edited fact is accounted for.** The registry (`registry.py`) says, for each class and predicate, whether the
  compiler writes it (`REPRESENTED`), checks it against what it writes (`DERIVED`), ignores it (`METADATA`), or
  refuses it (`UNSUPPORTED`). An edit nothing accounts for is refused by name, never dropped.
- **The device decides, not the graph alone.** Each reconciler compares the target graph with the live records, not
  with the initial graph. A repair already on the device compiles to nothing. A device that disagrees with the
  initial graph, or evidence that is missing, is a refusal. Missing evidence never counts as an empty seat.
- **Exact rollback or nothing.** Every forward command carries the command that undoes it, built from what the
  device held (including options the graph does not model). When no exact undo exists, the change is refused.
- **Refused means refused whole.** A plan with any refusal is not dispatched, and a port, rule or class whose change
  is half refused ships neither half.

## What compiles (campus_small, tested in `tests/test_graph_compile.py`)

| Family | Graph edit | Native |
|---|---|---|
| Interface admin | `:interfaceAdminStatus` on `:L1Interface` / `:L3Interface` | VyOS `disable`, Linux `ip link set`, EOS `shutdown` |
| Interface MTU | `:interfaceMtu` | `ip link set ... mtu`, VyOS `mtu` |
| Addresses | `:L3Interface :interfaceAddress "a.b.c.d/len"` (with `:interfaceInSubnet`) | VyOS `address`, `ip address replace/del` |
| Static routes | `:Route` (`:routeNextHop` literal, `:routeDiscard`) | VyOS `protocols static route`, `ip route replace` |
| VyOS forwarding | `:Device :ipForwarding` **and** the default table's `:routingAdminStatus` (they must agree) | `system ip disable-forwarding` |
| VLAN membership | `:L2Interface :accessVlan` / `:trunkAllowedVlan` | EOS `switchport access vlan`, `trunk allowed vlan add/remove`; VyOS `vif`. An EOS access port that names no VLAN is in VLAN 1 by the absence of a line, so no block leaves VLAN 1 (the join, or the trunk the port becomes, is the move) and none joins it after a leave: a block may be a session of its own, which EOS answers with no difference when it writes nothing |
| VLAN declaration | a port joining a VLAN its switch does not declare (an ADDED `:VLANid` included, when only such switches carry it) | EOS `vlan N`, ahead of the join; `no vlan N` only in the rollback |
| Port mode | `:L2Interface :interfaceMode` `"access"` ↔ `"trunk"`, its VLANs stated with the predicate of the new mode | EOS `switchport mode trunk/access`; a trunk made from a port with no allowed list is pinned to `allowed vlan none`, so it carries exactly the VLANs joined after it. On VyOS the mode restates the vifs (a trunk exactly when the port carries a VLAN): checked, nothing written |
| VyOS vif creation | an ADDED `:L3Interface` `eth8.200` (`:onVlan`, `:boundToL2` restating its name), with its port's `:trunkAllowedVlan` of the VLAN (an ADDED `:VLANid` included) | `set interfaces ethernet eth8 vif 200` as the membership, then its `address` and its zone like any interface's; the rollback deletes the vif whole. Its QoS class, which matches the VLAN tag, is left as it is |
| Zones | `:interfacePartOfZone`, `:ZonePairPolicy` (`:policyFromZone`, `:policyToZone`, `:policyUsesRuleset`) | VyOS `firewall zone ...` |
| Rulesets, rules | `:FirewallRuleset`, `:FirewallRule` (action, order, flow, ports, addresses, state) | VyOS `firewall ipv4 name ...`; a rule pointing at an `:AddressGroup` / `:NetworkGroup` names the group (`destination group address-group SRV-FTP`), as the device does |
| DHCP | `:DHCPPool` options, `:DHCPStaticMapping`, whole pools | VyOS `service dhcp-server ...` |
| QoS (Linux) | `:TransmitRate` / `:ShapingRate` `:rateValue` of an existing HTB hierarchy, `:Discriminant` filters | `tc class replace`, `tc filter add/del` |

## What is refused by name (`plan.unrepresentable`)

| Edit | Why |
|---|---|
| `:ipForwarding` of a Linux host | A host's forwarding follows its role in the lab, not a configuration leaf. |
| VyOS QoS (`qos policy shaper`) | Only Linux HTB classes are written. |
| A shaping class whose HTB root qdisc is not on the device (a policy the device lost whole) | The root qdisc/class lifecycle is outside graph ownership. |
| Renumbering a `:VLANid`; creating or deleting one that SR Linux carries, that no port carries, or that something still names | The shared node has no native seat; EOS declares a VLAN for the ports that join it, VyOS creates it as their vifs. A VLAN no port carries any more stays declared on the switch. |
| A port's VLANs moved between `:accessVlan` and `:trunkAllowedVlan` with its `:interfaceMode` unchanged, a mode change on SR Linux, or a VyOS mode its vifs do not give it | A mode change is a change of `:interfaceMode`, which only the EOS backend writes; a VyOS port has no mode of its own. |
| A VyOS vif with no `:trunkAllowedVlan` of its VLAN on its port, created `"down"`, or whose `:onVlan` / `:boundToL2` is not its name's | The vif is its port's membership of the VLAN; it comes up enabled; its VLAN is its number and its port its name's. |
| A port made a trunk that still states `:accessVlan` (or an access port that still states `:trunkAllowedVlan`) | A port states its VLANs with the predicate of its mode. |
| An EOS access port that drops `:accessVlan` VLAN 1 for no other VLAN, still an access port | An access port is always in a VLAN: VLAN 1 is the one it is in when it names none, and no command takes it out. |
| `:interfaceInSubnet` that is not the network of an `:interfaceAddress` | The two facts contradict each other, and the compiler does not pick one. |
| The same address on two interfaces | A duplicate-IP placement. |
| A scoped IPv6 address (`fe80::1%eth0`) | The interface carrying the address is its only scope. |
| Edits to predicates the registry does not grant (`:fromZone`, `:toZone`), or to a derived fact alone (a static route's `:routeMetric`, which the device assigns) | Not represented by this compiler. |
| Wiring, devices, MLAG, NAT, `dhcp_range_*`, zone renames | Out of scope. |

## Port notes (base → baseV2)

| Base | baseV2 | Where |
|---|---|---|
| `:VirtualMachine` | `:Device` (label = device name, `:hostedOn` the chassis) | `context`, registry |
| `:L3Address` + `:hasIpValue`, `:ipAttachedTo`, `:ipBelongsToSubnet` | `:L3Interface :interfaceAddress "a/len"`, `:interfaceInSubnet` (DERIVED) | `address_reconcile`, `context.interface_addresses`, `route_reconcile`, `dhcp_reconcile` |
| `:routeNextHop` object | literal | `emitters/route`, `context.next_hop_index` |
| `:assignsDefaultGateway`, `:reservesAddress`, `:listensOn` objects | literals | `dhcp_reconcile` |
| `:VLANid :taggedWith <port>` | `<port> :accessVlan` / `:trunkAllowedVlan` (the predicate is the mode) | `vlan_reconcile` |
| `:ForwardingL3` | `:Device :ipForwarding` | `routing_instance_reconcile` |

The legacy tests whose premise exists only in the base ontology were rewritten for baseV2 or dropped:

- identity of an address individual (re-keying, aliases, an address attached to nothing, a bare `"eth1"` attachment);
- an address individual moved by editing its value;
- the one-context `render` of addresses, which had an emitter of its own.
