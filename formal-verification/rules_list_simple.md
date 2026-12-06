# The rules written over the simple ontology

Each of the 34 rules of `rules_list.md`, written directly over the vocabulary of NetworkManagementOntology's simple ontology (`data/ontology/simple`, the KG_simple_context ontology), to measure how much harder the rules are to state there. kgfv does not run these formulas: it lifts a simple KG to the base ontology (`kgfv lift-simple`, README) and decides the rules of `rules_list.md`.

The base formulas are the ones kgfv prints (`fol/formulas.md`) on the compliant campus of `tests/test_hld_compliance.py`, the fixture on which all 34 rules apply. They comprise 65 clauses and 145 definitions. The simple versions were rewritten from them by hand, under two rules:

- a definition whose structure does not change is only renamed: `isWiredTo` → `cabled_to`, `PhysicalChassis` → `Device`, `policyUsesRuleset(p, rs)` → `applied(rs, p)`;
- a definition whose structure changes is rewritten, keeping the base formula's quantifier guards. The changes are a value in place of a node, a value domain, interface layers, and two-sorted FIB entries.

Every symbol of the rewritten formulas was checked to be a term of the simple ontology or one of the literal readers listed below, and the appendix lists every definition on both sides, so each count can be checked by hand. The rewriting follows the mapping that `kgfv/simple_lift.py` implements, which the round trip on the three campus labs validates (README). The formulas themselves are not executed.

## How to read the numbers

- **Atoms**: applications of a KG term (a class, a property) or of a literal reader, counted over a rule's clauses and over every definition the rule reaches, each definition once. The K unrolled steps of a forwarding path count once. Definitions, comparisons and `rank` are not atoms.
- **Readers**: the distinct literal interpretations a rule relies on. In the base these are `hasIpValue`, the `subnetPrefix` of a label, `addr_prefix`, `port_spec`, `fw_flow`, the actions…; in the simple ontology, the ones in the table below.
- **Sorts.** `Ind` covers the individuals; `BV32` an IPv4 value; `Pfx` a prefix ⟨lo, hi, len⟩, written σ, with `x ∈ σ` for `lo ≤ x ≤ hi`; `Entry` a FIB entry, `route(r)` or `conn(i, x)`.

## Summary

Over the 34 rules the simple versions have **1485 atoms against 1762** (-16 %). 29 rules are shorter, 2 the same length and 3 longer (median -16 %).

| Rule | Severity | Atoms base → simple | Δ | Readers base → simple | What the simple version needs |
|---|---|---|---|---|---|
| [`DP_EXPLICIT_TOPOLOGY_INCOMPLETE`](#dp_explicit_topology_incomplete) | WARN | 8 → 32 | +300 % | 0 → 1 | layer conventions |
| [`DP_SINGLE_FAILURE`](#dp_single_failure) | WARN | 23 → 23 | +0 % | 0 → 0 | — |
| [`DP_VLAN_DISCONTINUITY`](#dp_vlan_discontinuity) | WARN | 17 → 17 | +0 % | 0 → 0 | value domains, layer conventions |
| [`DP_FORWARDING_LOOP`](#dp_forwarding_loop) | FAIL | 38 → 21 | -45 % | 2 → 3 | value joins, two-sorted entries |
| [`DHCP_DNS_UNREACHABLE`](#dhcp_dns_unreachable) | FAIL | 179 → 143 | -20 % | 13 → 14 | value joins, value domains, two-sorted entries, parts as individuals |
| [`FW_ANY_ANY_PERMIT`](#fw_any_any_permit) | WARN | 21 → 19 | -10 % | 5 → 6 | value joins, parts as individuals |
| [`FW_POLICY_CONFLICT`](#fw_policy_conflict) | FAIL | 26 → 24 | -8 % | 5 → 6 | value joins, parts as individuals |
| [`FW_RULE_SHADOWED`](#fw_rule_shadowed) | WARN | 26 → 24 | -8 % | 5 → 6 | value joins, parts as individuals |
| [`FW_FIRST_MATCH_CONFLICT`](#fw_first_match_conflict) | WARN | 26 → 24 | -8 % | 5 → 6 | value joins, parts as individuals |
| [`FW_ORDER_DEPENDENT`](#fw_order_dependent) | WARN | 26 → 24 | -8 % | 5 → 6 | value joins, parts as individuals |
| [`IP_DUPLICATE_ASSIGNMENT`](#ip_duplicate_assignment) | FAIL | 12 → 35 | +192 % | 1 → 1 | value joins, layer conventions |
| [`HLD_SEPARATION_OF_FUNCTIONS`](#hld_separation_of_functions) | FAIL | 74 → 59 | -20 % | 2 → 8 | value joins, value domains, parts as individuals |
| [`HLD_RAT_SECURITY_ISOLATION`](#hld_rat_security_isolation) | FAIL | 42 → 34 | -19 % | 2 → 4 | value joins, value domains, parts as individuals |
| [`HLD_P1_DEFAULT_DENY`](#hld_p1_default_deny) | FAIL | 45 → 33 | -27 % | 4 → 5 | value joins, value domains, parts as individuals |
| [`HLD_P1_POPULATIONS_EXPLICIT`](#hld_p1_populations_explicit) | FAIL | 23 → 21 | -9 % | 2 → 3 | value joins, value domains, parts as individuals |
| [`HLD_P1_LEAST_PRIVILEGE_BROAD`](#hld_p1_least_privilege_broad) | WARN | 54 → 47 | -13 % | 7 → 9 | value joins, value domains, parts as individuals |
| [`HLD_P1_PERMITS_ENFORCED`](#hld_p1_permits_enforced) | FAIL | 103 → 87 | -16 % | 6 → 7 | value joins, parts as individuals |
| [`HLD_P1_DMZ_ISOLATED_FROM_USERS`](#hld_p1_dmz_isolated_from_users) | FAIL | 206 → 166 | -19 % | 12 → 12 | value joins, value domains, two-sorted entries, parts as individuals |
| [`HLD_P1_MGMT_CONTROLLED`](#hld_p1_mgmt_controlled) | FAIL | 61 → 49 | -20 % | 5 → 6 | value joins, value domains, parts as individuals |
| [`HLD_USF_DEFAULT_GATEWAY`](#hld_usf_default_gateway) | FAIL | 33 → 32 | -3 % | 2 → 8 | value joins, value domains, parts as individuals |
| [`HLD_USF_INTER_POP_ROUTING`](#hld_usf_inter_pop_routing) | FAIL | 67 → 42 | -37 % | 2 → 4 | value joins, value domains, two-sorted entries, parts as individuals |
| [`HLD_USF_INTERNET_GATEWAY`](#hld_usf_internet_gateway) | FAIL | 89 → 67 | -25 % | 7 → 9 | value joins, value domains, two-sorted entries, parts as individuals |
| [`HLD_USF_QOS`](#hld_usf_qos) | FAIL | 6 → 3 | -50 % | 0 → 0 | — |
| [`HLD_USF_NAT`](#hld_usf_nat) | FAIL | 18 → 16 | -11 % | 3 → 4 | value joins, value domains, parts as individuals |
| [`HLD_DZF_DMZ_TERMINATION`](#hld_dzf_dmz_termination) | FAIL | 60 → 46 | -23 % | 2 → 4 | value joins, value domains, parts as individuals |
| [`HLD_DZF_INTERNET_EDGE`](#hld_dzf_internet_edge) | FAIL | 14 → 9 | -36 % | 0 → 2 | value joins |
| [`HLD_DZF_INTER_DMZ_ENFORCEMENT`](#hld_dzf_inter_dmz_enforcement) | FAIL | 50 → 41 | -18 % | 2 → 4 | value joins, value domains, parts as individuals |
| [`HLD_DZF_DEDICATED_DMZ_INTERFACE`](#hld_dzf_dedicated_dmz_interface) | FAIL | 53 → 42 | -21 % | 2 → 4 | value joins, value domains, parts as individuals |
| [`HLD_DZF_INTER_FW_LINK`](#hld_dzf_inter_fw_link) | FAIL | 66 → 69 | +5 % | 2 → 4 | value joins, value domains, two-sorted entries, parts as individuals, layer conventions |
| [`HLD_DZF_MGMT_INTERFACE`](#hld_dzf_mgmt_interface) | FAIL | 34 → 27 | -21 % | 2 → 4 | value joins, value domains |
| [`HLD_DZF_USER_TO_DMZ_BOTH_FW`](#hld_dzf_user_to_dmz_both_fw) | FAIL | 162 → 123 | -24 % | 12 → 12 | value joins, value domains, two-sorted entries, parts as individuals |
| [`HLD_DZF_DMZ_TO_INTERNET_EXPLICIT`](#hld_dzf_dmz_to_internet_explicit) | FAIL | 54 → 45 | -17 % | 3 → 5 | value joins, value domains, parts as individuals |
| [`HLD_LAN_DNS_PRESENT`](#hld_lan_dns_present) | FAIL | 19 → 17 | -11 % | 4 → 5 | value joins, value domains, parts as individuals |
| [`HLD_LAN_DHCP_ENABLED`](#hld_lan_dhcp_enabled) | FAIL | 27 → 24 | -11 % | 2 → 3 | value joins, value domains, parts as individuals |

**What this shows**

1. **Most formulas get shorter.** The simple ontology writes in one literal what the base spreads over several nodes. `addr(i, x, σ)`, read off `addresses "10.0.0.1/24"`, stands for `ipAttachedTo`, `hasIpValue`, `ipBelongsToSubnet` and `subnetPrefix`. `device` stands for `l3ManagedBy ∘ hostedOn`, and for the three hops of `RouteDev`. A matcher is the rule's own text, with no address-object node.
2. **The rules that need interface layers get longer**: `DP_EXPLICIT_TOPOLOGY_INCOMPLETE` (+300 %), `IP_DUPLICATE_ASSIGNMENT` (+192 %) and `HLD_DZF_INTER_FW_LINK` (+5 %). The simple ontology merges the L1, L2 and L3 interfaces of one name into one Interface. The layers must therefore be inferred (`L1`, `L2`, `L3`), and those conventions are not stated by the ontology.
3. **Complexity the atom count does not show.** It moves out of the formulas, into:
   - **the literal readers**: 18 instead of 14. Several parse compound text: an address with its prefix length, from which the subnet is computed; a matcher `NAME (p₁, …)`. Several depend on the subject's class: `destination` is a prefix on a Route and a matcher on a Rule; `ip` belongs to an ARP entry or to a reservation. The HLD rules read up to 4 times as many kinds of literal;
   - **quantifiers over values**: subnets, addresses and VLANs are no individuals, so their domains `Σ`, `𝒜`, `𝒱` are unions of the places they are written. Identity becomes equality of values: two subnets with the same prefix are one subnet;
   - **FIB entries of two sorts** (`route(r)` / `conn(i, x)`), with an order on both for tie-breaks;
   - **parts as individuals**: rules, applications, services and ARP entries are blank nodes. They must be named to be quantified over, and ordered to break ties;
   - **conventions**: interface layers, and a DHCP pool named by a name two pools share.
4. **The logic is unchanged.** Every simple version is a first-order formula over finite domains with bit-vectors, as in the base. The simple ontology makes the formulas shorter and pushes the work into reading literals and into conventions. This is why kgfv lifts a simple KG rather than keeping a second set of rules.

## What the simple versions add

**Literal readers.** Each reads one key's text, as `datatypes.py` does for the base:

| Reader | Reads |
|---|---|
| `addr` | addresses "x/len" (or "x (subnet S)"): interface i has address x in subnet σ |
| `nh` | next_hop "x" of a route |
| `dst` | destination "cidr" of a Route (a prefix) |
| `pool_net` | subnet "cidr" of a DHCP pool |
| `gw` | gateway "x" of a pool |
| `dns` | dns_servers "x" of a pool |
| `arp_ip` | ip "x" of an ARP entry |
| `map_ip` | ip "x" of a static mapping |
| `peer_ip` | peer_address of an MLAG |
| `listens_ip` | listens_on "x" of a service |
| `src_rng` | source "NAME (p₁, …)" or "p" of a Rule or NATRule: one prefix per tuple |
| `dst_rng` | destination of a Rule or NATRule, read the same way (a Route's destination is dst) |
| `dport` | destination_port "80" / "0-65535" |
| `oport` | original_port of a NAT rule |
| `proto` | protocol of a Rule or NATRule as an IANA number |
| `proto_any` | protocol "any" |
| `act` | action of a Rule (accept / drop / other) |
| `dflt` | default_action of a Zone or a Ruleset |

**New definitions.** They replace classes and nodes the simple ontology does not have:

- `Σ(σ)` := `(∃i:Ind, x:BV32. addr(i, x, σ)) ∨ (∃r:Ind. dst(r, σ)) ∨ (∃p:Ind. pool_net(p, σ))`<br>The subnets: no Subnet individual; the prefixes an address, a route or a pool writes.
- `𝒜(x)` := `(∃i:Ind, σ:Pfx. addr(i, x, σ)) ∨ (∃r:Ind. nh(r, x)) ∨ (∃p:Ind. gw(p, x)) ∨ (∃m:Ind. map_ip(m, x)) ∨ (∃m:Ind. peer_ip(m, x)) ∨ (∃v:Ind. listens_ip(v, x))`<br>The addresses: no L3Address individual; the IPv4 values written anywhere.
- `𝒱(n)` := `(∃i:Ind. vlan(i, n)) ∨ (∃i:Ind. vlans(i, n))`<br>The VLANs: no VLANid individual; the numbers written.
- `Hook(a)` := `Application(a) ∧ (∃h:String. chain(a, h))`<br>An application is a hook when it names a chain (no HookPolicy class).
- `ZonePair(a)` := `Application(a) ∧ (∃z:Ind. from_zone(a, z))`<br>An application is a zone pair when it names zones (no ZonePairPolicy class).
- `Port(p)` := `L1(p)`<br>A physical port (no L1Interface class).
- `L1(i)` := `Interface(i) ∧ (¬(∃j:Ind. bound_to(i, j)) ∨ (∃j:Ind. cabled_to(i, j)))`<br>Convention: an Interface has an L1 side when it is bound to nothing, or cabled.
- `OwnL2(i)` := `(∃m:String. mode(i, m)) ∨ (∃n:Int. vlans(i, n)) ∨ (∃x:String. mac(i, x)) ∨ (∃k:String. mlag_id(i, k)) ∨ (∃u:Int. mtu_L2(i, u)) ∨ (∃u:String. admin_status_L2(i, u))`<br>A key only an L2 side has.
- `L3(i)` := `(∃x:BV32, σ:Pfx. addr(i, x, σ)) ∨ (∃n:Int. vlan(i, n)) ∨ (∃z:Ind. zone(i, z)) ∨ (∃v:String. vrf(i, v)) ∨ (∃u:Int. mtu_L3(i, u)) ∨ (∃u:String. admin_status_L3(i, u)) ∨ (∃r:Ind. Route(r) ∧ interface(r, i)) ∨ (∃n:Ind. inbound_interface(n, i)) ∨ (∃n:Ind. outbound_interface(n, i)) ∨ (∃c:Ind, m:Ind. mlag(c, m) ∧ local_interface(m, i))`<br>Convention: an Interface has an L3 side when it has an L3-only key or an L3-only reference.
- `L2(i)` := `OwnL2(i) ∨ (∃c:Ind, m:Ind. mlag(c, m) ∧ peer_link(m, i)) ∨ (∃j:Ind. bound_to(j, i) ∧ ¬OwnL2(j) ∧ L3(j)) ∨ L1(i) ∧ L3(i) ∨ L1(i) ∧ ¬(∃j:Ind. bound_to(j, i) ∧ OwnL2(j))`<br>Convention: an L2 key, the MLAG peer link, under an L3-only interface, a port that is also L3, or a port that is no port channel's member.
- `Conn(ε)` := `∃i:Ind, x:BV32. ε = conn(i, x)`<br>A FIB entry is a route or a connected (interface, address) pair.
- `PortOf(i, p)` := `∃q:Ind. (q = i ∧ L2(i) ∨ bound_to(i, q) ∧ ¬L2(i) ∧ L3(i)) ∧ (p = q ∧ L1(q) ∧ L2(q) ∨ bound_to(q, p) ∧ L2(q))`<br>The port under interface i: its L2 side (its own, or the one it is bound to), then that side's port.

## Rule by rule

Each rule shows its formula in `rules_list.md`, its simple version at the same level of detail, and what changes underneath. The definitions are in the appendix.

### DP_EXPLICIT_TOPOLOGY_INCOMPLETE

WARN · atoms **8 → 32** (+300 %) · definitions 2 → 7 · readers 0 → 1 · needs: layer conventions

- **Base**: every port in use is cabled. `¬∃p. ActiveL1(p) ∧ ¬∃q. Wire0(p, q)`, with `ActiveL1(p)` = bound to an L2 interface that carries a VLAN or an L3 interface.
- **Simple**: `¬∃p. Port(p) ∧ ActiveL1(p) ∧ ¬∃q. Wire0(p, q)`, with `Port(p) = Interface(p) ∧ (¬∃j. bound_to(p, j) ∨ ∃j. cabled_to(p, j))` and `ActiveL1(p) = ∃q. (q = p ∧ L2(p) ∨ bound_to(q, p) ∧ L2(q)) ∧ (∃n. vlans(q, n) ∨ L3(q) ∨ ∃j. bound_to(j, q) ∧ ¬L2(j) ∧ L3(j))`.
- The rule looks for ports that have no cable, so a cable cannot tell which Interface is a port. Its L1 side must be inferred (`Port`, a convention).
- Being in use means having an L2 side that carries a VLAN or that an L3 side sits on. That brings in the L2 and L3 conventions, and their 23 atoms enter the formula: 8 atoms become 32.
- A loopback or a tunnel (L3 only, bound to nothing) would be read as an uncabled port in use. None of the three labs has one.

### DP_SINGLE_FAILURE

WARN · atoms **23 → 23** (+0 %) · definitions 13 → 13 · readers 0 → 0 · needs: nothing new

- **Base**: no single cable or device failure disconnects two connected devices, and the cables connect every pair. `¬∃p,q,c₁,c₂. Wire(p,q) ∧ Reach(c₁,c₂) ∧ ¬ReachMinusWire(c₁,c₂,p,q)`; `¬∃d,c₁,c₂. c₁,c₂ ≠ d ∧ Reach(c₁,c₂) ∧ ¬ReachMinusDev(c₁,c₂,d)`; `∀c₁,c₂. Reach(c₁,c₂)`.
- **Simple**: the same three formulas, with `Wire(p, q) = cabled_to(p, q) ∧ p ≠ q ∧ ∃c, c′. device(p, c) ∧ device(q, c′) ∧ c ≠ c′`.
- A renaming: `isWiredTo` → `cabled_to`, `belongsTo` → `device`. A cable has a port at each end, so the rule needs no layer convention.

### DP_VLAN_DISCONTINUITY

WARN · atoms **17 → 17** (+0 %) · definitions 8 → 9 · readers 0 → 0 · needs: value domains, layer conventions

- **Base**: two devices of a numbered VLAN are joined by cables carrying it. `¬∃vl,c₁,c₂. VlanMember(vl,c₁) ∧ VlanMember(vl,c₂) ∧ ¬ReachVlan(c₁,c₂,vl)`.
- **Simple**: `¬∃n, c₁, c₂. 𝒱(n) ∧ VlanMember(n, c₁) ∧ VlanMember(n, c₂) ∧ ¬ReachVlan(c₁, c₂, n)`, with `L1Vlan(p, n) = vlans(p, n) ∨ ∃q. bound_to(q, p) ∧ vlans(q, n)`.
- A VLAN is a number, not an individual. Its domain `𝒱` is the numbers written in `vlan` and `vlans`.
- The VLANs a port carries are its own (its L2 side is merged into it) or those of a port channel bound to it. This is one atom more than `logicallyBoundTo ∘ taggedWith`, and one atom less elsewhere.

### DP_FORWARDING_LOOP

FAIL · atoms **38 → 21** (-45 %) · definitions 17 → 16 · readers 2 → 3 · needs: value joins, two-sorted entries

- **Base**: no destination is forwarded in a cycle. `¬∃x, c₀…c_K, r₀…r_{K-1}. ⋀ᵢ LPM(cᵢ,x,rᵢ) ∧ ¬Discard(rᵢ) ∧ NHDev(rᵢ,cᵢ₊₁)`, K one more than the number of forwarding devices (pigeonhole).
- **Simple**: `¬∃x, c₀…c_K, r₀…r_{K-1}. ⋀ᵢ LPM(cᵢ, x, route(rᵢ)) ∧ ¬Discard(rᵢ) ∧ NHDev(rᵢ, cᵢ₊₁)`, with `NHDev(r, c) = ∃x. nh(r, x) ∧ ∃i. Owner(x, i) ∧ device(i, c)`.
- Shorter (38 → 21 atoms). A route's device is one key (`device` instead of `routePartOfTable ∘ routingConfiguredOn ∘ hostedOn`), and an address is written with its subnet (`addr(i, x, σ)` instead of `ipAttachedTo`, `hasIpValue`, `ipBelongsToSubnet`, `subnetPrefix`).
- A FIB entry now has two sorts, `route(r)` or `conn(i, x)`, because a connected address is no individual. The next hop's device is found through its value: the join is on `x`, not on a node.

### DHCP_DNS_UNREACHABLE

FAIL · atoms **179 → 143** (-20 %) · definitions 67 → 65 · readers 13 → 14 · needs: value joins, value domains, two-sorted entries, parts as individuals

- **Base**: a DNS server handed out to a subnet it is not in is reached on udp/53. `∀pool,s,x. managesSubnet(pool,s) ∧ dhcp_dns_server(pool,x) ∧ ¬InSubnet(x,s) → ∃g,i,c,h,π. assignsDefaultGateway(pool,g) ∧ Ip(g)∈s ∧ Owner(g,i) ∧ DevL3(i,c) ∧ HostIn(src(h),s) ∧ dst(h)=x ∧ udp/53 ∧ Path_K(π,c,i,h) ∧ (Delivered(π) ∨ Exits(π)) ∧ AcceptedAll(π)`.
- **Simple**: `∀pool, σ, x. pool_net(pool, σ) ∧ dns(pool, x) ∧ x ∉ σ → ∃g, i, c, h, π. gw(pool, g) ∧ g ∈ σ ∧ Owner(g, i) ∧ device(i, c) ∧ HostIn(src(h), σ) ∧ dst(h) = x ∧ udp/53 ∧ Path_K(π, c, i, h) ∧ (Delivered(π) ∨ Exits(π)) ∧ AcceptedAll(π)`.
- The pool's subnet and gateway are text. The subnet is a prefix value σ (domain `Σ`). The gateway is an address value, found on its interface by equality (`Owner`).
- The path is the base path over two-sorted entries. It reads 14 kinds of literal, against 13.

### FW_ANY_ANY_PERMIT

WARN · atoms **21 → 19** (-10 %) · definitions 9 → 9 · readers 5 → 6 · needs: value joins, parts as individuals

- **Base**: `¬∃r,rs. Listed(r,rs) ∧ Accepting(r) ∧ ∀h. Match(r,h)`.
- **Simple**: the base formula unchanged; the definitions under it change as follows.
- `Listed(r, rs) = Rule(r) ∧ rules(rs, r) ∧ Applied(rs)`. A rule is a part of its ruleset, written in place: a blank node, which must be given a name to be quantified over and ranked (first match breaks equal `order`s by name).
- `Match` reads the matcher's text: `SrcOK(r, x) = ¬∃t. source(r, t) ∨ ∃σ. src_rng(r, σ) ∧ x ∈ σ`, where `src_rng` parses `NAME (p₁, …)`. There is no address-object node, so each matcher is one atom shorter.
- A matcher the reader cannot parse must still count as present, and so match nothing. Otherwise a restrictive rule silently becomes any-to-any.

### FW_POLICY_CONFLICT

FAIL · atoms **26 → 24** (-8 %) · definitions 11 → 11 · readers 5 → 6 · needs: value joins, parts as individuals

- **Base**: `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ Dead(a,b) ∧ ¬SameAction(a,b)`.
- **Simple**: the base formula unchanged; the definitions under it change as follows.
- As for `FW_ANY_ANY_PERMIT`: rules are parts to be named and ranked; `Match` reads the matcher's text.

### FW_RULE_SHADOWED

WARN · atoms **26 → 24** (-8 %) · definitions 11 → 11 · readers 5 → 6 · needs: value joins, parts as individuals

- **Base**: `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ Dead(a,b) ∧ SameAction(a,b)`.
- **Simple**: the base formula unchanged; the definitions under it change as follows.
- As for `FW_ANY_ANY_PERMIT`: rules are parts to be named and ranked; `Match` reads the matcher's text.

### FW_FIRST_MATCH_CONFLICT

WARN · atoms **26 → 24** (-8 %) · definitions 11 → 11 · readers 5 → 6 · needs: value joins, parts as individuals

- **Base**: `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ ¬Dead(a,b) ∧ ¬SameAction(a,b) ∧ Ordered(a) ∧ Ordered(b)`.
- **Simple**: the base formula unchanged; the definitions under it change as follows.
- As for `FW_ANY_ANY_PERMIT`: rules are parts to be named and ranked; `Match` reads the matcher's text.

### FW_ORDER_DEPENDENT

WARN · atoms **26 → 24** (-8 %) · definitions 11 → 11 · readers 5 → 6 · needs: value joins, parts as individuals

- **Base**: the same with an `fw_order` missing.
- **Simple**: the base formula unchanged; the definitions under it change as follows.
- As for `FW_ANY_ANY_PERMIT`: rules are parts to be named and ranked; `Match` reads the matcher's text.

### IP_DUPLICATE_ASSIGNMENT

FAIL · atoms **12 → 35** (+192 %) · definitions 3 → 7 · readers 1 → 1 · needs: value joins, layer conventions

- **Base**: no IPv4 address is held by two L3 interfaces that are not MLAG peers. `¬∃x,i,j. rank(i) < rank(j) ∧ IpOn(i,x) ∧ IpOn(j,x) ∧ ¬MlagPeers(i,j)`, with `MlagPeers(i,j)` = a common MlagId through `boundToL2 ∘ interfaceTaggedWithMlag`, on two different OSes.
- **Simple**: `¬∃x, i, j. Interface(i) ∧ Interface(j) ∧ rank(i) < rank(j) ∧ IpOn(i, x) ∧ IpOn(j, x) ∧ ¬MlagPeers(i, j)`, with `IpOn(i, x) = ∃σ. addr(i, x, σ)` and `MlagPeers(i, j) = (∃d, k. MlagOf(i, d, k) ∧ MlagOf(j, d, k)) ∧ ∃c, c′. device(i, c) ∧ device(j, c′) ∧ c ≠ c′`.
- The address side gets shorter: `addr` is one atom for `ipAttachedTo` and `hasIpValue`. Both versions join on the value x, not on an L3Address node, so two address nodes of one value are one duplicate.
- The MLAG side gets longer, and the rule with it (12 → 35 atoms). `mlag_id` is an L2 key and `addresses` an L3 key, of one Interface or of an L3-only Interface bound to it. Finding the L2 side of i (`q = i ∧ L2(i) ∨ bound_to(i, q) ∧ ¬L2(i) ∧ L3(i)`, as in `PortOf`) brings in the layer conventions and their atoms.
- An MLAG ID is no individual: it is the pair (domain of the device's MLAG, `mlag_id`), so two MLAG pairs that reuse a number stay apart. "Two different OSes" becomes "two different devices": `device` is functional, and a device has one OS.

### HLD_SEPARATION_OF_FUNCTIONS

FAIL · atoms **74 → 59** (-20 %) · definitions 35 → 36 · readers 2 → 8 · needs: value joins, value domains, parts as individuals

- **Base**: domains (population, DMZ, management, internet subnets) do not overlap; the DMZ/Internet firewall has no population address; a device in several domains is a firewall whose zones do not mix them. `¬∃s₁,s₂. Domᵢ(s₁) ∧ Domⱼ(s₂) ∧ Overlap(s₁,s₂)` (i ≠ j); `¬∃c. SeveralDomains(c) ∧ L3Device(c) ∧ ¬Firewall(c)`; `¬∃c,z. SeveralDomains(c) ∧ Firewall(c) ∧ ZoneInDomᵢ(c,z) ∧ ZoneInDomⱼ(c,z)`.
- **Simple**: `¬∃σ₁, σ₂. Σ(σ₁) ∧ Σ(σ₂) ∧ Domᵢ(σ₁) ∧ Domⱼ(σ₂) ∧ Overlap(σ₁, σ₂)`; `¬∃x. 𝒜(x) ∧ (∃i, σ′. addr(i, x, σ′) ∧ device(i, dzf)) ∧ (∃i, σ. addr(i, x, σ) ∧ Pop(σ))`; `¬∃c. SeveralDomains(c) ∧ L3Device(c) ∧ ¬Firewall(c)`; `¬∃c, z. SeveralDomains(c) ∧ Firewall(c) ∧ ZoneInDomᵢ(c, z) ∧ ZoneInDomⱼ(c, z)`, with `InDom(c) = ∃i, x, σ. addr(i, x, σ) ∧ device(i, c) ∧ Dom(σ)`.
- A domain is a set of prefix values. `Overlap` becomes interval arithmetic on two values, with no `subnetPrefix` atom.
- Quantifying over subnets and addresses needs their domains `Σ` and `𝒜`, the union of every place a prefix or an address is written. That is why the rule reads 8 kinds of literal, against 2.

### HLD_RAT_SECURITY_ISOLATION

FAIL · atoms **42 → 34** (-19 %) · definitions 24 → 24 · readers 2 → 4 · needs: value joins, value domains, parts as individuals

- **Base**: `¬∃d. Dmz(d) ∧ DevIn(usf,d)`.
- **Simple**: `¬∃σ. Σ(σ) ∧ Dmz(σ) ∧ DevIn(usf, σ)`.
- The DMZ subnets are prefix values (see `HLD_SEPARATION_OF_FUNCTIONS`); `DevIn(c, σ) = ∃i, x. addr(i, x, σ) ∧ device(i, c)`.

### HLD_P1_DEFAULT_DENY

FAIL · atoms **45 → 33** (-27 %) · definitions 18 → 17 · readers 4 → 5 · needs: value joins, value domains, parts as individuals

- **Base**: `∀p. ZonePairPolicy(p) on a firewall, not from its own zone → ∃rs. policyUsesRuleset(p,rs) ∧ rulesetDefaultAction(rs) = drop`; `¬∃z. z on a firewall ∧ zoneDefaultAction(z) ≠ drop`. With usf ≠ dzf, a policy of usf toward a zone holding an inter-firewall link interface is not judged: dzf, the exit, polices what it passes, and its own policies are. The only rule that judges default actions.
- **Simple**: `∀a. ZonePair(a) on a firewall, not from its own zone → ∃rs. applied(rs, a) ∧ dflt(rs, drop)`; `¬∃z. Zone(z) on a firewall ∧ ∃v. dflt(z, v) ∧ v ≠ drop`.
- A zone pair is an Application part, told from a hook by its keys: `ZonePair(a) = Application(a) ∧ ∃z. from_zone(a, z)`.
- `default_action` is one key for zones and rulesets, read by one reader (`dflt`). The zone's device is written (`device`), with no `zoneOnDevice ∘ hostedOn`: 45 atoms become 33.

### HLD_P1_POPULATIONS_EXPLICIT

FAIL · atoms **23 → 21** (-9 %) · definitions 14 → 13 · readers 2 → 3 · needs: value joins, value domains, parts as individuals

- **Base**: `∀a,b. Pop(a) ∧ Pop(b) ∧ a ≠ b → ∃za,zb. PopZone(a,za) ∧ PopZone(b,zb) ∧ HasPolicy(za,zb)`.
- **Simple**: `∀σa, σb. Σ(σa) ∧ Σ(σb) ∧ Pop(σa) ∧ Pop(σb) ∧ σa ≠ σb → PopPolicy(σa, σb)`, with `Pop(σ) = ∃i, x. addr(i, x, σ) ∧ PopIface(i)`.
- The population subnets are prefix values, and `σa ≠ σb` compares values. Two subnets with the same prefix (in two VRFs) become one.

### HLD_P1_LEAST_PRIVILEGE_BROAD

WARN · atoms **54 → 47** (-13 %) · definitions 27 → 27 · readers 7 → 9 · needs: value joins, value domains, parts as individuals

- **Base**: `¬∃r,p,s₁,s₂,h. InterPopPolicy(p) ∧ r ∈ p ∧ Accepting(r) ∧ ¬∀h'.Match(r,h') ∧ (ProtoAny(r) ∨ SrcAny(r) ∧ DstAny(r)) ∧ Pop(s₁) ∧ Pop(s₂) ∧ s₁ ≠ s₂ ∧ HostIn(src(h),s₁) ∧ HostIn(dst(h),s₂) ∧ Match(r,h)`.
- **Simple**: As in the base, over `Σ` and `ZonePair`, with `SrcAny(r) = ¬∃t. source(r, t) ∨ ∃l. src_rng(r, ⟨0, 2³²−1, l⟩)`.
- The `any` tests read the matcher's text, with no address-object node; the population pairs are prefix values.

### HLD_P1_PERMITS_ENFORCED

FAIL · atoms **103 → 87** (-16 %) · definitions 33 → 33 · readers 6 → 7 · needs: value joins, parts as individuals

- **Base**: `¬∃c,p,r,z₁,z₂,k,i,o,h. Firewall(c) ∧ Policy(p,z₁,z₂) on c ∧ r ∈ p ∧ Accepting(r) ∧ FirstMatch(r,h) ∧ From(c,z₁,i) ∧ To(c,z₂,o) ∧ Meets(k,c,i,o) ∧ HookRefuses(k,h)`: no hook a firewall consults on the traffic of one of its zone pairs (a base chain, an interface binding) drops a packet an explicit permit of that pair accepts. `From(c,z,i)`: an interface i of c in z, or c itself for its local zone. Default actions are `HLD_P1_DEFAULT_DENY`'s.
- **Simple**: The base formula, with `Hook(k) = Application(k) ∧ ∃h. chain(k, h)` and `DevHook(k, c) = at(k, c)`.
- A hook is an Application part that names a chain. A base chain applies at the device itself, not at an OS hosted on it (one atom less).
- `HookRefuses` quantifies over the ruleset's rule parts and the chain's hooks: both must be named and ranked.

### HLD_P1_DMZ_ISOLATED_FROM_USERS

FAIL · atoms **206 → 166** (-19 %) · definitions 86 → 85 · readers 12 → 12 · needs: value joins, value domains, two-sorted entries, parts as individuals

- **Base**: `¬∃d,u,i,h,π. Dmz(d) ∧ Pop(u) ∧ Svi(i,dzf,d) ∧ HostIn(src(h),d) ∧ Path_K(π,dzf,i,h) ∧ DeliveredTo(π,u) ∧ AcceptedAll(π)`.
- **Simple**: `¬∃σd, σu, i, h, π. Σ(σd) ∧ Σ(σu) ∧ Dmz(σd) ∧ Pop(σu) ∧ Svi(i, dzf, σd) ∧ HostIn(src(h), σd) ∧ Path_K(π, dzf, i, h) ∧ DeliveredTo(π, σu) ∧ AcceptedAll(π)`.
- The largest closure (85 definitions): every step runs a longest-prefix match over two-sorted entries and finds next hops by value. It is shorter all the same (206 → 166 atoms).

### HLD_P1_MGMT_CONTROLLED

FAIL · atoms **61 → 49** (-20 %) · definitions 22 → 21 · readers 5 → 6 · needs: value joins, value domains, parts as individuals

- **Base**: for each firewall, management -> own zone has no accept-all default without policy and no accept rule with source any; no production zone enters the management zone by a rule or a default; every device on the management network is a firewall (closed world: no other device has a represented access control).
- **Simple**: The base clauses over `Zone`, `ZonePair` and `Σ`, with `Mgmt(σ) = Σ(σ) ∧ ∀c. Device(c) → DevIn(c, σ)`.
- The management network is a prefix value that every device has an address in: a quantifier over values guarded by `Σ`.

### HLD_USF_DEFAULT_GATEWAY

FAIL · atoms **33 → 32** (-3 %) · definitions 9 → 10 · readers 2 → 8 · needs: value joins, value domains, parts as individuals

- **Base**: `∀vl. PopVlan(vl) → ∃i,a. onVlan(i,vl) ∧ Addr(a,i,usf)`; every pool of that subnet assigns that address; no other L3 device in the subnet.
- **Simple**: `∀n. 𝒱(n) ∧ PopVlan(n) → ∃i, x. vlan(i, n) ∧ addr(i, x, _) ∧ device(i, usf)`; `¬∃pool, x, n, i, σ. … ∧ pool_net(pool, σ) ∧ ¬gw(pool, x)`; and no other gateway in the subnet.
- VLANs, addresses and subnets are all values here, which takes three domains (`𝒱`, `𝒜`, `Σ`) and 8 kinds of literal, against 2. The pool's gateway is compared to the firewall's address by value.

### HLD_USF_INTER_POP_ROUTING

FAIL · atoms **67 → 42** (-37 %) · definitions 29 → 29 · readers 2 → 4 · needs: value joins, value domains, two-sorted entries, parts as individuals

- **Base**: `L3Device(usf)`; `¬∃b,e,x. Pop(b) ∧ HostIn(x,b) ∧ LPM(usf,x,e) ∧ Route(e)` and `¬∃b,x. Pop(b) ∧ HostIn(x,b) ∧ ¬Routed(usf,x)` (every host delivered by a connected route); a policy per population pair; no other L3 device joins two populations.
- **Simple**: `L3Device(usf)`; `¬∃σb, e, x. Pop(σb) ∧ HostIn(x, σb) ∧ LPM(usf, x, route(e))`; `¬∃σb, x. Pop(σb) ∧ HostIn(x, σb) ∧ ¬Routed(usf, x)`; a policy per pair; no other router joins two populations.
- "Delivered by a connected route" becomes "won by a `conn(i, x)` entry". Connected is a constructor of the entry sort, where the base used a class (`L3Address`). 67 atoms become 42.

### HLD_USF_INTERNET_GATEWAY

FAIL · atoms **89 → 67** (-25 %) · definitions 37 → 35 · readers 7 → 9 · needs: value joins, value domains, two-sorted entries, parts as individuals

- **Base**: `¬∃s,i,h,π. Pop(s) ∧ Svi(i,usf,s) ∧ HostIn(src(h),s) ∧ Internet(dst(h)) ∧ Path_K(π,usf,i,h) ∧ ¬ExitsExternal(π)`.
- **Simple**: `¬∃σ, i, h, π. Pop(σ) ∧ Svi(i, usf, σ) ∧ HostIn(src(h), σ) ∧ ¬(∃σ′. Σ(σ′) ∧ len(σ′) > 0 ∧ dst(h) ∈ σ′) ∧ Path_K(π, usf, i, h) ∧ ¬ExitsExternal(π)`, with `ExitsExternal(π) = ⋁ₖ outₖ = 2 ∧ ∃r, x. eₖ = route(r) ∧ nh(r, x) ∧ ¬∃j, σ. addr(j, x, σ)`.
- "The internet" is every address outside every prefix the KG names. In the base, that is one atom on the Subnet individuals. In simple, it is `Σ`, the union of every place a prefix is written.
- An external next hop is a value that no interface address equals: an anti-join on values.

### HLD_USF_QOS

FAIL · atoms **6 → 3** (-50 %) · definitions 2 → 1 · readers 0 → 0 · needs: nothing new

- **Base**: one `activatedOnL2/L3` target is on usf; a target elsewhere is part of the design (HLD Principle 3) and not reported.
- **Simple**: `∃q, i. QoSRule(q) ∧ interface(q, i) ∧ device(i, usf)`.
- Shorter (6 → 3 atoms): one `interface` key stands for `activatedOnL2` and `activatedOnL3`, because the layers are one Interface. One `device` stands for `l2/l3ManagedBy ∘ hostedOn`.

### HLD_USF_NAT

FAIL · atoms **18 → 16** (-11 %) · definitions 10 → 9 · readers 3 → 4 · needs: value joins, value domains, parts as individuals

- **Base**: `∀s. Pop(s) → ∃n,i. SnatCovers(n,s) ∧ natOutboundInterface(n,i) ∧ (DevL3(i,usf) ∨ DevL3(i,dzf))`: translated by the user firewall or at the exit.
- **Simple**: `∀σ. Σ(σ) ∧ Pop(σ) → ∃n, o. outbound_interface(n, o) ∧ SnatCovers(n, σ) ∧ (device(o, usf) ∨ device(o, dzf))`, with `SnatCovers(n, σ) = nat_type(n, "source") ∧ ∃σ′. src_rng(n, σ′) ∧ σ ⊆ σ′`.
- The NAT rule's source is text (`10.0.0.0/8`), with no address object. Coverage compares two prefix values.

### HLD_DZF_DMZ_TERMINATION

FAIL · atoms **60 → 46** (-23 %) · definitions 27 → 27 · readers 2 → 4 · needs: value joins, value domains, parts as individuals

- **Base**: `¬∃d,c. Dmz(d) ∧ DevIn(c,d) ∧ L3Device(c) ∧ c ≠ dzf`; every DMZ interface of dzf is in a zone, and that zone holds no inter-firewall link interface.
- **Simple**: The base clauses over `Σ` and `Interface`: no other L3 device in a DMZ, every DMZ interface of dzf in a zone, and no inter-firewall link interface in that zone (`LinkIface(i) = ∃x, σ. addr(i, x, σ) ∧ InterFw(σ)`).
- The interfaces are those with an address in the DMZ prefix. `L3Interface` becomes `Interface`, since having an address implies the L3 side.

### HLD_DZF_INTERNET_EDGE

FAIL · atoms **14 → 9** (-36 %) · definitions 5 → 5 · readers 0 → 2 · needs: value joins

- **Base**: `∀r. ExtRoute(r) → ∃c. RouteDev(r,c) ∧ InternetFw(c) ∧ ¬∃c' ≠ c. InternetFw(c')`.
- **Simple**: `∀r. ExtRoute(r) → ∃c. device(r, c) ∧ InternetFw(c) ∧ ¬∃c′ ≠ c. InternetFw(c′)`, with `ExtRoute(r) = Route(r) ∧ ∃x. nh(r, x) ∧ ¬∃i, σ. addr(i, x, σ)`.
- An external next hop is a value that no interface address equals. The route's device is one key: 14 atoms become 9.

### HLD_DZF_INTER_DMZ_ENFORCEMENT

FAIL · atoms **50 → 41** (-18 %) · definitions 29 → 29 · readers 2 → 4 · needs: value joins, value domains, parts as individuals

- **Base**: `∀d₁,d₂. Dmz(d₁) ∧ Dmz(d₂) ∧ d₁ ≠ d₂ → ∃z₁,z₂. DmzZone(d₁,z₁) ∧ DmzZone(d₂,z₂) ∧ HasPolicy(z₁,z₂)`.
- **Simple**: `∀σ₁, σ₂. Σ(σ₁) ∧ Σ(σ₂) ∧ Dmz(σ₁) ∧ Dmz(σ₂) ∧ σ₁ ≠ σ₂ → ∃z₁, z₂. DmzZone(σ₁, z₁) ∧ DmzZone(σ₂, z₂) ∧ HasPolicy(z₁, z₂)`.
- The DMZ pairs are pairs of prefix values; the zones and their policies are renamed.

### HLD_DZF_DEDICATED_DMZ_INTERFACE

FAIL · atoms **53 → 42** (-21 %) · definitions 25 → 25 · readers 2 → 4 · needs: value joins, value domains, parts as individuals

- **Base**: `∀d. Dmz(d) → ∃!i. IfaceIn(i,dzf,d)`; that interface carries no other subnet and is in at most one zone.
- **Simple**: `∀σ. Σ(σ) ∧ Dmz(σ) → ∃!i. IfaceIn(i, dzf, σ)`; `¬∃σ, i, σ′. … ∧ (∃x. addr(i, x, σ′)) ∧ σ′ ≠ σ`; `¬∃σ, i, z₁ ≠ z₂. … ∧ zone(i, z₁) ∧ zone(i, z₂)`.
- "Another subnet on the same interface" is another prefix value in that interface's `addresses`.

### HLD_DZF_INTER_FW_LINK

FAIL · atoms **66 → 69** (+5 %) · definitions 30 → 36 · readers 2 → 4 · needs: value joins, value domains, two-sorted entries, parts as individuals, layer conventions

- **Base**: an inter-firewall subnet exists; `¬∃s,x,e. Pop(s) ∧ HostIn(x,s) ∧ LPM(dzf,x,e) ∧ ¬(Route(e) ∧ ¬Discard(e) ∧ NHDev(e,usf))` (and every such host is routed); the link's ports are joined by `isWiredTo`.
- **Simple**: the link subnet exists; `¬∃σ, ε, x. Pop(σ) ∧ HostIn(x, σ) ∧ LPM(dzf, x, ε) ∧ ¬∃e. ε = route(e) ∧ ¬Discard(e) ∧ NHDev(e, usf)`; `∀σ. InterFw(σ) → ∃i, p, q, j. IfaceIn(i, usf, σ) ∧ PortOf(i, p) ∧ cabled_to(p, q) ∧ PortOf(j, q) ∧ IfaceIn(j, dzf, σ)`.
- The base goes down from the link's L3 interface to its port by `boundToL2` then `logicallyBoundTo`. In simple, there is one Interface per name and a `bound_to` without a layer: `PortOf` needs the L2 and L3 conventions (66 → 69 atoms, 6 more definitions).
- The routes-back clause works over two-sorted entries: an entry that is no route fails it.

### HLD_DZF_MGMT_INTERFACE

FAIL · atoms **34 → 27** (-21 %) · definitions 15 → 14 · readers 2 → 4 · needs: value joins, value domains

- **Base**: each firewall has a management interface, in a zone, holding no inter-firewall link interface.
- **Simple**: `∀f ∈ {usf, dzf}. ∃i. Interface(i) ∧ MgmtIface(f, i)`, in a zone that holds no link interface, with `MgmtIface(f, i) = ∃σ. Σ(σ) ∧ Mgmt(σ) ∧ IfaceIn(i, f, σ)`.
- The management network is a prefix value; the interface is the one with an address in it.

### HLD_DZF_USER_TO_DMZ_BOTH_FW

FAIL · atoms **162 → 123** (-24 %) · definitions 69 → 68 · readers 12 → 12 · needs: value joins, value domains, two-sorted entries, parts as individuals

- **Base**: for every population subnet u and DMZ subnet d, some user packet is delivered to d; every delivered path crosses usf and dzf; each of them has a policy for the zones crossed; and dzf, the exit, refuses some packet it sees (`∃h,π,k. … ∧ hop k on dzf ∧ HasPolicy(z₁,z₂) ∧ ¬PairAccepts(z₁,z₂,header seen at k)`); usf may only relay. With usf = dzf the clauses read for the one firewall.
- **Simple**: As in the base, for every pair of prefix values `Σ(σu) ∧ Σ(σd) ∧ Pop(σu) ∧ Dmz(σd)`: a delivered path exists, every delivered path crosses usf and dzf, each has a policy for the zones crossed, and dzf refuses some packet it sees.
- The four flow clauses keep their structure. Their entries are two-sorted and their addresses are found by value.

### HLD_DZF_DMZ_TO_INTERNET_EXPLICIT

FAIL · atoms **54 → 45** (-17 %) · definitions 29 → 29 · readers 3 → 5 · needs: value joins, value domains, parts as individuals

- **Base**: `¬∃dz,iz. DmzZone(dz) ∧ InternetZone(iz) ∧ ¬HasPolicy(dz,iz) ∧ dz ≠ iz ∧ zoneDefaultAction(iz) = accept`.
- **Simple**: `¬∃dz, iz. DmzZoneOfFirewall(dz) ∧ InternetZone(iz) ∧ ¬HasPolicy(dz, iz) ∧ dz ≠ iz ∧ dflt(iz, accept)`.
- The zones are renamed; `DmzZoneOfFirewall` quantifies over prefix values (`Σ`).

### HLD_LAN_DNS_PRESENT

FAIL · atoms **19 → 17** (-11 %) · definitions 10 → 9 · readers 4 → 5 · needs: value joins, value domains, parts as individuals

- **Base**: `∃pool,s,x. managesSubnet(pool,s) ∧ Pop(s) ∧ dhcp_dns_server(pool,x) ∧ InPopulation(x) ∧ Present(x)`, `Present(x)` = an attached address or an ARP entry of a device's table.
- **Simple**: `∃pool, σ, x. pool_net(pool, σ) ∧ Pop(σ) ∧ dns(pool, x) ∧ InPopulation(x) ∧ Present(x)`, with `Present(x) = (∃i, σ. addr(i, x, σ)) ∨ ∃c, e. arp_table(c, e) ∧ arp_ip(e, x)`.
- An ARP entry is a part of its device, with no ARPTable hop. A present address is a value that is written.

### HLD_LAN_DHCP_ENABLED

FAIL · atoms **27 → 24** (-11 %) · definitions 10 → 9 · readers 2 → 3 · needs: value joins, value domains, parts as individuals

- **Base**: `∀s. Pop(s) ∧ ¬ServerSubnet(s) → ∃pool,svc. managesSubnet(pool,s) ∧ managesPool(svc,pool) ∧ ∃v. runsNetworkService(v,svc)`; the same for a `ServerSubnet` (no pool, and a device that is no firewall has an address in it: a resolver, an application server) is a WARN.
- **Simple**: `∀σ. Σ(σ) ∧ Pop(σ) ∧ ¬ServerSubnet(σ) → ∃pool, v, c. pool_net(pool, σ) ∧ pools(v, pool) ∧ services(c, v)`.
- A DHCP service is a part of its device (`services`), and it names its pools by name: two pools that share a name are one reference. Lifting the simple KG has to apply the same convention.

## Appendix: every definition, base and simple

Kinds of change:

- *renamed*: same structure, simple terms;
- *shorter*: a chain of base nodes becomes one key;
- *value*: a node becomes a value (an address, a prefix) and joins are made on it;
- *domain*: quantifies over a value domain;
- *sum*: two-sorted FIB entries;
- *part*: quantifies over parts written in place;
- *layers*: interface-layer conventions;
- *eliminated*: the simple form has no counterpart;
- *same*: unchanged.

- `DevL2(i, c)`: *shorter*
  - base: `∃y₁:Ind. l2ManagedBy(i, y₁) ∧ hostedOn(y₁, c)`
  - simple: `DevL2(i, c)` := `device(i, c)`
- `DevL3(i, c)`: *shorter*
  - base: `∃y₁:Ind. l3ManagedBy(i, y₁) ∧ hostedOn(y₁, c)`
  - simple: `DevL3(i, c)` := `device(i, c)`
- `Firewall(c)`: *shorter*
  - base: `PhysicalChassis(c) ∧ (∃y₀:Ind. hostedOn(y₀, c) ∧ (∃y₁:Ind. runsNetworkProcess(y₀, y₁) ∧ TrafficFiltering(y₁)))`
  - simple: `Firewall(c)` := `Device(c) ∧ processes(c, "TrafficFiltering")`
- `L3Device(c)`: *shorter*
  - base: `PhysicalChassis(c) ∧ (∃y₀:Ind. hostedOn(y₀, c) ∧ (∃y₁:Ind. runsNetworkProcess(y₀, y₁) ∧ ForwardingL3(y₁)))`
  - simple: `L3Device(c)` := `Device(c) ∧ processes(c, "ForwardingL3")`
- `ZoneOnDev(z, c)`: *shorter*
  - base: `∃y₁:Ind. zoneOnDevice(z, y₁) ∧ hostedOn(y₁, c)`
  - simple: `ZoneOnDev(z, c)` := `device(z, c)`
- `ZoneDev(z, c)`: *shorter*
  - base: `ZoneOnDev(z, c) ∨ ¬(∃y₁:Ind. zoneOnDevice(z, y₁) ∧ (∃y₁′:Ind. hostedOn(y₁, y₁′))) ∧ (∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ DevL3(y₀, c))`
  - simple: `ZoneDev(z, c)` := `device(z, c)`
- `LocalZone(z)`: *renamed*
  - base: `SecurityZone(z) ∧ ¬(∃y₀:Ind. interfacePartOfZone(y₀, z)) ∧ (∃c:Ind. PhysicalChassis(c) ∧ ZoneDev(z, c))`
  - simple: `LocalZone(z)` := `Zone(z) ∧ ¬(∃y₀:Ind. zone(y₀, z)) ∧ (∃c:Ind. Device(c) ∧ ZoneDev(z, c))`
- `OwnZone(c, z)`: *renamed*
  - base: `LocalZone(z) ∧ ZoneDev(z, c) ∧ ¬(∃z₂:Ind. SecurityZone(z₂) ∧ (LocalZone(z₂) ∧ ZoneDev(z₂, c) ∧ rank(z₂) < rank(z)))`
  - simple: `OwnZone(c, z)` := `LocalZone(z) ∧ ZoneDev(z, c) ∧ ¬(∃z₂:Ind. Zone(z₂) ∧ (LocalZone(z₂) ∧ ZoneDev(z₂, c) ∧ rank(z₂) < rank(z)))`
- `Ip(a, x)`: *eliminated*
  - base: `hasIpValue_ipv4(a, x)`
  - simple: `Ip(x, x)` := `⊤`
- `HasIp(a)`: *eliminated*
  - base: `∃y₁:BV32. hasIpValue_ipv4(a, y₁)`
  - simple: `HasIp(x)` := `⊤`
- `HasPrefix(s)`: *eliminated*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. subnetPrefix(s, y₁, y₂, y₃)`
  - simple: `HasPrefix(σ)` := `⊤`
- `InSubnet(x, s)`: *value*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. subnetPrefix(s, y₁, y₂, y₃) ∧ (y₁ ≤ᵤ x ∧ x ≤ᵤ y₂)`
  - simple: `InSubnet(x, σ)` := `lo(σ) ≤ᵤ x ∧ x ≤ᵤ hi(σ)`
- `HostIn(x, s)`: *value*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. subnetPrefix(s, y₁, y₂, y₃) ∧ (y₃ ≥ 31 ∧ y₁ ≤ᵤ x ∧ x ≤ᵤ y₂ ∨ y₃ < 31 ∧ y₁ <ᵤ x ∧ x <ᵤ y₂)`
  - simple: `HostIn(x, σ)` := `len(σ) ≥ 31 ∧ lo(σ) ≤ᵤ x ∧ x ≤ᵤ hi(σ) ∨ len(σ) < 31 ∧ lo(σ) <ᵤ x ∧ x <ᵤ hi(σ)`
- `Overlap(s₁, s₂)`: *value*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. subnetPrefix(s₁, y₁, y₂, y₃) ∧ (∃y₁′:BV32, y₂′:BV32, y₃′:Int. subnetPrefix(s₂, y₁′, y₂′, y₃′) ∧ (y₁ ≤ᵤ y₂′ ∧ y₁′ ≤ᵤ y₂))`
  - simple: `Overlap(σ₁, σ₂)` := `lo(σ₁) ≤ᵤ hi(σ₂) ∧ lo(σ₂) ≤ᵤ hi(σ₁)`
- `SubnetOf(a, s)`: *value*
  - base: `ipBelongsToSubnet(a, s) ∧ HasPrefix(s)`
  - simple: `SubnetOf(x, σ)` := `∃i:Ind. addr(i, x, σ)`
- `Addr(a, i, c)`: *value*
  - base: `ipAttachedTo(a, i) ∧ HasIp(a) ∧ DevL3(i, c)`
  - simple: `Addr(x, i, c)` := `(∃σ:Pfx. addr(i, x, σ)) ∧ DevL3(i, c)`
- `DevIn(c, s)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ SubnetOf(y₀, s))`
  - simple: `DevIn(c, σ)` := `∃i:Ind, x:BV32. addr(i, x, σ) ∧ DevL3(i, c)`
- `IfaceIn(i, c, s)`: *value*
  - base: `∃y₀:Ind. ipAttachedTo(y₀, i) ∧ (HasIp(y₀) ∧ DevL3(i, c) ∧ SubnetOf(y₀, s))`
  - simple: `IfaceIn(i, c, σ)` := `(∃x:BV32. addr(i, x, σ)) ∧ DevL3(i, c)`
- `Svi(i, c, s)`: *value*
  - base: `IfaceIn(i, c, s) ∧ ¬(∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (rank(y₁) < rank(i) ∧ HasIp(y₀) ∧ DevL3(y₁, c) ∧ SubnetOf(y₀, s)))`
  - simple: `Svi(i, c, σ)` := `IfaceIn(i, c, σ) ∧ ¬(∃j:Ind, x:BV32. addr(j, x, σ) ∧ (rank(j) < rank(i) ∧ DevL3(j, c)))`
- `Owner(a, i)`: *value*
  - base: `ipAttachedTo(a, i) ∧ ¬(∃y₁:Ind. ipAttachedTo(a, y₁) ∧ rank(y₁) < rank(i))`
  - simple: `Owner(x, i)` := `(∃σ:Pfx. addr(i, x, σ)) ∧ ¬(∃j:Ind, σ′:Pfx. addr(j, x, σ′) ∧ rank(j) < rank(i))`
- `ExtNH(a)`: *value*
  - base: `L3Address(a) ∧ ¬(∃y₁:Ind. ipAttachedTo(a, y₁))`
  - simple: `ExtNH(x)` := `¬(∃i:Ind, σ:Pfx. addr(i, x, σ))`
- `RouteDev(r, c)`: *shorter*
  - base: `∃y₁:Ind. routePartOfTable(r, y₁) ∧ (∃y₁′:Ind. routingConfiguredOn(y₁, y₁′) ∧ hostedOn(y₁′, c))`
  - simple: `RouteDev(r, c)` := `device(r, c)`
- `ExtRoute(r)`: *value*
  - base: `Route(r) ∧ (∃y₁:Ind. routeNextHop(r, y₁) ∧ ExtNH(y₁))`
  - simple: `ExtRoute(r)` := `Route(r) ∧ (∃x:BV32. nh(r, x) ∧ ExtNH(x))`
- `InternetFw(c)`: *same*
  - base: `Firewall(c) ∧ (∃r:Ind. Route(r) ∧ (ExtRoute(r) ∧ RouteDev(r, c)))`
- `MlagVlan(vl)`: *part*
  - base: `∃y₀:Ind, y₁:Ind. mlagLocalInterface(y₀, y₁) ∧ onVlan(y₁, vl)`
  - simple: `MlagVlan(n)` := `∃c:Ind, m:Ind, i:Ind. mlag(c, m) ∧ local_interface(m, i) ∧ vlan(i, n)`
- `PopVlan(vl)`: *domain*
  - base: `VLANid(vl) ∧ ¬MlagVlan(vl) ∧ (∃y₀:Ind. onVlan(y₀, vl) ∧ (∃y₀′:Ind. ipAttachedTo(y₀′, y₀) ∧ HasIp(y₀′)))`
  - simple: `PopVlan(n)` := `𝒱(n) ∧ ¬MlagVlan(n) ∧ (∃i:Ind. vlan(i, n) ∧ (∃x:BV32, σ:Pfx. addr(i, x, σ)))`
- `PopIface(i)`: *renamed*
  - base: `∃y₁:Ind. onVlan(i, y₁) ∧ PopVlan(y₁)`
  - simple: `PopIface(i)` := `∃y₁:Ind. vlan(i, y₁) ∧ PopVlan(y₁)`
- `Pop(s)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ PopIface(y₁) ∧ SubnetOf(y₀, s))`
  - simple: `Pop(σ)` := `∃i:Ind, x:BV32. addr(i, x, σ) ∧ PopIface(i)`
- `UserFw(c)`: *value*
  - base: `Firewall(c) ∧ (∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ PopIface(y₁)))`
  - simple: `UserFw(c)` := `Firewall(c) ∧ (∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ PopIface(i)))`
- `Mgmt(s)`: *domain*
  - base: `Subnet(s) ∧ HasPrefix(s) ∧ (∃c₁:Ind, c₂:Ind. PhysicalChassis(c₁) ∧ PhysicalChassis(c₂) ∧ c₁ ≠ c₂) ∧ (∀c:Ind. PhysicalChassis(c) → DevIn(c, s))`
  - simple: `Mgmt(σ)` := `Σ(σ) ∧ (∃c₁:Ind, c₂:Ind. Device(c₁) ∧ Device(c₂) ∧ c₁ ≠ c₂) ∧ (∀c:Ind. Device(c) → DevIn(c, σ))`
- `IpOwnerDev(a, c)`: *value*
  - base: `∃y₁:Ind. ipAttachedTo(a, y₁) ∧ (Owner(a, y₁) ∧ DevL3(y₁, c))`
  - simple: `IpOwnerDev(x, c)` := `∃i:Ind, σ:Pfx. addr(i, x, σ) ∧ (Owner(x, i) ∧ DevL3(i, c))`
- `Shared(s)`: *same*
  - base: `usf ≠ dzf ∧ ¬Mgmt(s) ∧ DevIn(usf, s) ∧ DevIn(dzf, s)`
- `Crossing(s)`: *value*
  - base: `Shared(s) ∧ (∃y₀:Ind, y₁:Ind. routeNextHop(y₀, y₁) ∧ (ipBelongsToSubnet(y₁, s) ∧ (RouteDev(y₀, usf) ∧ IpOwnerDev(y₁, dzf) ∨ RouteDev(y₀, dzf) ∧ IpOwnerDev(y₁, usf))))`
  - simple: `Crossing(σ)` := `Shared(σ) ∧ (∃r:Ind, x:BV32. nh(r, x) ∧ (SubnetOf(x, σ) ∧ (RouteDev(r, usf) ∧ IpOwnerDev(x, dzf) ∨ RouteDev(r, dzf) ∧ IpOwnerDev(x, usf))))`
- `InterFw(s)`: *domain*
  - base: `Crossing(s) ∨ Shared(s) ∧ ¬(∃s₂:Ind. Subnet(s₂) ∧ Crossing(s₂))`
  - simple: `InterFw(s)` := `Crossing(s) ∨ Shared(s) ∧ ¬(∃s₂:Ind. Σ(s₂) ∧ Crossing(s₂))`
- `InternetIface(i)`: *renamed*
  - base: `∃y₀:Ind. routeExitInterface(y₀, i) ∧ (ExtRoute(y₀) ∧ (∃c:Ind. PhysicalChassis(c) ∧ (RouteDev(y₀, c) ∧ InternetFw(c))))`
  - simple: `InternetIface(i)` := `∃y₀:Ind. interface(y₀, i) ∧ (ExtRoute(y₀) ∧ (∃c:Ind. Device(c) ∧ (RouteDev(y₀, c) ∧ InternetFw(c))))`
- `InternetZone(z)`: *renamed*
  - base: `∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ InternetIface(y₀)`
  - simple: `InternetZone(z)` := `∃y₀:Ind. zone(y₀, z) ∧ InternetIface(y₀)`
- `InternetSubnet(s)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ InternetIface(y₁) ∧ SubnetOf(y₀, s))`
  - simple: `InternetSubnet(σ)` := `∃i:Ind, x:BV32. addr(i, x, σ) ∧ InternetIface(i)`
- `Transit(s)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. routeNextHop(y₀, y₁) ∧ (RouteDev(y₀, dzf) ∧ ¬routeDiscard(y₀, ⊤) ∧ ¬ExtNH(y₁) ∧ ipBelongsToSubnet(y₁, s))`
  - simple: `Transit(σ)` := `∃r:Ind, x:BV32. nh(r, x) ∧ (RouteDev(r, dzf) ∧ ¬discard(r, ⊤) ∧ ¬ExtNH(x) ∧ SubnetOf(x, σ))`
- `Dmz(s)`: *same*
  - base: `DevIn(dzf, s) ∧ ¬Mgmt(s) ∧ ¬InterFw(s) ∧ ¬Transit(s) ∧ ¬InternetSubnet(s) ∧ ¬Pop(s)`
- `PopZone(s, z)`: *renamed*
  - base: `∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ Svi(y₀, usf, s)`
  - simple: `PopZone(s, z)` := `∃y₀:Ind. zone(y₀, z) ∧ Svi(y₀, usf, s)`
- `DmzZone(s, z)`: *renamed*
  - base: `∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ Svi(y₀, dzf, s)`
  - simple: `DmzZone(s, z)` := `∃y₀:Ind. zone(y₀, z) ∧ Svi(y₀, dzf, s)`
- `LinkIface(i)`: *value*
  - base: `∃y₀:Ind. ipAttachedTo(y₀, i) ∧ (∃y₁:Ind. ipBelongsToSubnet(y₀, y₁) ∧ (HasIp(y₀) ∧ HasPrefix(y₁) ∧ InterFw(y₁)))`
  - simple: `LinkIface(i)` := `∃x:BV32, σ:Pfx. addr(i, x, σ) ∧ InterFw(σ)`
- `Discard(r)`: *renamed*
  - base: `routeDiscard(r, ⊤)`
  - simple: `Discard(r)` := `discard(r, ⊤)`
- `StaticEntry(c, r)`: *value*
  - base: `Route(r) ∧ RouteDev(r, c) ∧ (∃y₁:Ind. routeTargetSubnet(r, y₁) ∧ HasPrefix(y₁)) ∧ (Discard(r) ∨ (∃y₁:Ind. routeNextHop(r, y₁) ∧ HasIp(y₁)))`
  - simple: `StaticEntry(c, r)` := `Route(r) ∧ RouteDev(r, c) ∧ (∃σ:Pfx. dst(r, σ)) ∧ (Discard(r) ∨ (∃x:BV32. nh(r, x)))`
- `ConnEntry(c, a, i)`: *value*
  - base: `L3Address(a) ∧ Addr(a, i, c) ∧ (∃y₁:Ind. ipBelongsToSubnet(a, y₁) ∧ HasPrefix(y₁))`
  - simple: `ConnEntry(c, x, i)` := `Addr(x, i, c)`
- `Entry(c, e)`: *sum*
  - base: `StaticEntry(c, e) ∨ (∃y₁:Ind. ipAttachedTo(e, y₁) ∧ ConnEntry(c, e, y₁))`
  - simple: `Entry(c, ε)` := `(∃r:Ind. ε = route(r) ∧ StaticEntry(c, r)) ∨ (∃i:Ind, x:BV32. ε = conn(i, x) ∧ ConnEntry(c, x, i))`
- `EntryLen(e, n)`: *sum*
  - base: `Route(e) ∧ (∃y₁:Ind. routeTargetSubnet(e, y₁) ∧ (∃y₁′:BV32, y₂:BV32, y₃:Int. subnetPrefix(y₁, y₁′, y₂, y₃) ∧ y₃ = n)) ∨ L3Address(e) ∧ (∃y₁:Ind. ipBelongsToSubnet(e, y₁) ∧ (∃y₁′:BV32, y₂:BV32, y₃:Int. subnetPrefix(y₁, y₁′, y₂, y₃) ∧ y₃ = n))`
  - simple: `EntryLen(ε, n)` := `(∃r:Ind. ε = route(r) ∧ Route(r) ∧ (∃σ:Pfx. dst(r, σ) ∧ len(σ) = n)) ∨ (∃i:Ind, x:BV32. ε = conn(i, x) ∧ (∃σ:Pfx. addr(i, x, σ) ∧ len(σ) = n))`
- `Covers(e, x)`: *sum*
  - base: `Route(e) ∧ (∃y₁:Ind. routeTargetSubnet(e, y₁) ∧ InSubnet(x, y₁)) ∨ L3Address(e) ∧ (∃y₁:Ind. ipBelongsToSubnet(e, y₁) ∧ InSubnet(x, y₁))`
  - simple: `Covers(ε, y)` := `(∃r:Ind. ε = route(r) ∧ Route(r) ∧ (∃σ:Pfx. dst(r, σ) ∧ InSubnet(y, σ))) ∨ (∃i:Ind, x:BV32. ε = conn(i, x) ∧ (∃σ:Pfx. addr(i, x, σ) ∧ InSubnet(y, σ)))`
- `Better(e₁, e₂)`: *sum*
  - base: `∃n₁:Int, n₂:Int. (EntryLen(e₁, n₁) ∧ EntryLen(e₂, n₂) ∧ (n₁ > n₂ ∨ n₁ = n₂ ∧ (L3Address(e₁) ∧ ¬L3Address(e₂) ∨ (L3Address(e₁) ↔ L3Address(e₂)) ∧ rank(e₁) < rank(e₂))))`
  - simple: `Better(ε₁, ε₂)` := `∃n₁:Int, n₂:Int. (EntryLen(ε₁, n₁) ∧ EntryLen(ε₂, n₂) ∧ (n₁ > n₂ ∨ n₁ = n₂ ∧ (Conn(ε₁) ∧ ¬Conn(ε₂) ∨ (Conn(ε₁) ↔ Conn(ε₂)) ∧ rank(ε₁) < rank(ε₂))))`
- `LPM(c, x, e)`: *sum*
  - base: `Entry(c, e) ∧ Covers(e, x) ∧ ¬((∃y₀:Ind, y₁:Ind. routePartOfTable(y₀, y₁) ∧ (StaticEntry(c, y₀) ∧ (Covers(y₀, x) ∧ Better(y₀, e)))) ∨ (∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (ConnEntry(c, y₀, y₁) ∧ (Covers(y₀, x) ∧ Better(y₀, e)))))`
  - simple: `LPM(c, y, ε)` := `Entry(c, ε) ∧ Covers(ε, y) ∧ ¬((∃r:Ind, v:String. vrf(r, v) ∧ (StaticEntry(c, r) ∧ (Covers(route(r), y) ∧ Better(route(r), ε)))) ∨ (∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (ConnEntry(c, x, i) ∧ (Covers(conn(i, x), y) ∧ Better(conn(i, x), ε)))))`
- `Routed(c, x)`: *sum*
  - base: `(∃y₀:Ind, y₁:Ind. routePartOfTable(y₀, y₁) ∧ (StaticEntry(c, y₀) ∧ Covers(y₀, x))) ∨ (∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (ConnEntry(c, y₀, y₁) ∧ Covers(y₀, x)))`
  - simple: `Routed(c, y)` := `(∃r:Ind, v:String. vrf(r, v) ∧ (StaticEntry(c, r) ∧ Covers(route(r), y))) ∨ (∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (ConnEntry(c, x, i) ∧ Covers(conn(i, x), y)))`
- `NHDev(r, c)`: *value*
  - base: `∃y₁:Ind. routeNextHop(r, y₁) ∧ IpOwnerDev(y₁, c)`
  - simple: `NHDev(r, c)` := `∃x:BV32. nh(r, x) ∧ IpOwnerDev(x, c)`
- `NHIngress(r, i)`: *value*
  - base: `∃y₁:Ind. routeNextHop(r, y₁) ∧ Owner(y₁, i)`
  - simple: `NHIngress(r, i)` := `∃x:BV32. nh(r, x) ∧ Owner(x, i)`
- `Fwd(c, x, c₂)`: *sum*
  - base: `∃r:Ind. Route(r) ∧ (LPM(c, x, r) ∧ ¬Discard(r) ∧ NHDev(r, c₂))`
  - simple: `Fwd(c, y, c₂)` := `∃r:Ind. Route(r) ∧ (LPM(c, y, route(r)) ∧ ¬Discard(r) ∧ NHDev(r, c₂))`
- `Egress(r, c, i)`: *value*
  - base: `routeExitInterface(r, i) ∨ ¬(∃y₁:Ind. routeExitInterface(r, y₁)) ∧ (∃y₁:Ind. routeNextHop(r, y₁) ∧ (∃y₁′:BV32. hasIpValue_ipv4(y₁, y₁′) ∧ (∃y₀:Ind. ipAttachedTo(y₀, i) ∧ (ConnEntry(c, y₀, i) ∧ Covers(y₀, y₁′)))))`
  - simple: `Egress(r, c, i)` := `interface(r, i) ∨ ¬(∃j:Ind. interface(r, j)) ∧ (∃x:BV32. nh(r, x) ∧ (∃y:BV32, σ:Pfx. addr(i, y, σ) ∧ (ConnEntry(c, y, i) ∧ Covers(conn(i, y), x))))`
- `Applied(rs)`: *part*
  - base: `∃y₀:Ind. policyUsesRuleset(y₀, rs) ∧ (ZonePairPolicy(y₀) ∧ (∃y₁:Ind. policyFromZone(y₀, y₁)) ∧ (∃y₁:Ind. policyToZone(y₀, y₁)) ∨ HookPolicy(y₀))`
  - simple: `Applied(rs)` := `∃a:Ind. applied(rs, a) ∧ ((∃z:Ind. from_zone(a, z)) ∧ (∃z:Ind. to_zone(a, z)) ∨ Hook(a))`
- `Listed(r, rs)`: *part*
  - base: `FirewallRule(r) ∧ ruleInRuleset(r, rs) ∧ Applied(rs)`
  - simple: `Listed(r, rs)` := `Rule(r) ∧ rules(rs, r) ∧ Applied(rs)`
- `Ordered(r)`: *renamed*
  - base: `∃y₁:Int. fw_order(r, y₁)`
  - simple: `Ordered(r)` := `∃y₁:Int. order(r, y₁)`
- `Before(r₁, r₂)`: *part*
  - base: `Ordered(r₁) ∧ ¬Ordered(r₂) ∨ (∃y₁:Int. fw_order(r₁, y₁) ∧ (∃y₁′:Int. fw_order(r₂, y₁′) ∧ (y₁ < y₁′ ∨ y₁ = y₁′ ∧ rank(r₁) < rank(r₂)))) ∨ ¬Ordered(r₁) ∧ ¬Ordered(r₂) ∧ rank(r₁) < rank(r₂)`
  - simple: `Before(r₁, r₂)` := `Ordered(r₁) ∧ ¬Ordered(r₂) ∨ (∃y₁:Int. order(r₁, y₁) ∧ (∃y₁′:Int. order(r₂, y₁′) ∧ (y₁ < y₁′ ∨ y₁ = y₁′ ∧ rank(r₁) < rank(r₂)))) ∨ ¬Ordered(r₁) ∧ ¬Ordered(r₂) ∧ rank(r₁) < rank(r₂)`
- `AddrMatch(o, x)`: *eliminated*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. addr_prefix_range(o, y₁, y₂, y₃) ∧ (y₁ ≤ᵤ x ∧ x ≤ᵤ y₂)`
  - simple: `AddrMatch(t, x)` := `⊤`
- `SrcOK(r, x)`: *value*
  - base: `¬(∃y₁:Ind. fwSourceAddress(r, y₁)) ∨ (∃y₁:Ind. fwSourceAddress(r, y₁) ∧ AddrMatch(y₁, x))`
  - simple: `SrcOK(r, x)` := `¬(∃t:String. source(r, t)) ∨ (∃σ:Pfx. src_rng(r, σ) ∧ x ∈ σ)`
- `DstOK(r, x)`: *value*
  - base: `¬(∃y₁:Ind. fwDestinationAddress(r, y₁)) ∨ (∃y₁:Ind. fwDestinationAddress(r, y₁) ∧ AddrMatch(y₁, x))`
  - simple: `DstOK(r, x)` := `¬(∃t:String. destination(r, t)) ∨ (∃σ:Pfx. dst_rng(r, σ) ∧ x ∈ σ)`
- `ProtoOK(r, p)`: *renamed*
  - base: `fw_flow_any(r) ∨ ¬(∃y₁:String. fw_flow(r, y₁)) ∨ fw_flow_proto(r, p)`
  - simple: `ProtoOK(r, p)` := `proto_any(r) ∨ ¬(∃y₁:String. protocol(r, y₁)) ∨ proto(r, p)`
- `PortOK(r, q)`: *value*
  - base: `¬(∃y₁:Ind. fwDestinationPort(r, y₁)) ∨ (∃y₁:Ind. fwDestinationPort(r, y₁) ∧ (∃y₁′:Int, y₂:Int. port_spec_range(y₁, y₁′, y₂) ∧ (y₁′ ≤ q ∧ q ≤ y₂)))`
  - simple: `PortOK(r, q)` := `¬(∃t:String. destination_port(r, t)) ∨ (∃lo:Int, hi:Int. dport(r, lo, hi) ∧ (lo ≤ q ∧ q ≤ hi))`
- `Match(r, s, d, p, q)`: *same*
  - base: `SrcOK(r, s) ∧ DstOK(r, d) ∧ ProtoOK(r, p) ∧ PortOK(r, q)`
- `FirstMatch(r, rs, s, d, p, q)`: *part*
  - base: `Listed(r, rs) ∧ Match(r, s, d, p, q) ∧ ¬(∃y₀:Ind. ruleInRuleset(y₀, rs) ∧ (Listed(y₀, rs) ∧ Before(y₀, r) ∧ Match(y₀, s, d, p, q)))`
  - simple: `FirstMatch(r, rs, s, d, p, q)` := `Listed(r, rs) ∧ Match(r, s, d, p, q) ∧ ¬(∃y₀:Ind. rules(rs, y₀) ∧ (Listed(y₀, rs) ∧ Before(y₀, r) ∧ Match(y₀, s, d, p, q)))`
- `Accepting(r)`: *renamed*
  - base: `fw_action_value(r, accept)`
  - simple: `Accepting(r)` := `act(r, accept)`
- `SameAction(r₁, r₂)`: *renamed*
  - base: `∃y₁:Action. fw_action_value(r₁, y₁) ∧ fw_action_value(r₂, y₁)`
  - simple: `SameAction(r₁, r₂)` := `∃y₁:Action. act(r₁, y₁) ∧ act(r₂, y₁)`
- `Accepts(rs, s, d, p, q)`: *part*
  - base: `(∃y₀:Ind. ruleInRuleset(y₀, rs) ∧ (FirstMatch(y₀, rs, s, d, p, q) ∧ Accepting(y₀))) ∨ ¬(∃y₀:Ind. ruleInRuleset(y₀, rs) ∧ (Listed(y₀, rs) ∧ Match(y₀, s, d, p, q))) ∧ rulesetDefaultAction_value(rs, accept)`
  - simple: `Accepts(rs, s, d, p, q)` := `(∃y₀:Ind. rules(rs, y₀) ∧ (FirstMatch(y₀, rs, s, d, p, q) ∧ Accepting(y₀))) ∨ ¬(∃y₀:Ind. rules(rs, y₀) ∧ (Listed(y₀, rs) ∧ Match(y₀, s, d, p, q))) ∧ dflt(rs, accept)`
- `Refuses(rs, s, d, p, q)`: *part*
  - base: `(∃y₀:Ind. ruleInRuleset(y₀, rs) ∧ (FirstMatch(y₀, rs, s, d, p, q) ∧ fw_action_value(y₀, drop))) ∨ ¬(∃y₀:Ind. ruleInRuleset(y₀, rs) ∧ (Listed(y₀, rs) ∧ Match(y₀, s, d, p, q))) ∧ rulesetDefaultAction_value(rs, drop)`
  - simple: `Refuses(rs, s, d, p, q)` := `(∃y₀:Ind. rules(rs, y₀) ∧ (FirstMatch(y₀, rs, s, d, p, q) ∧ act(y₀, drop))) ∨ ¬(∃y₀:Ind. rules(rs, y₀) ∧ (Listed(y₀, rs) ∧ Match(y₀, s, d, p, q))) ∧ dflt(rs, drop)`
- `Decides(rs, s, d, p, q)`: *same*
  - base: `Accepts(rs, s, d, p, q) ∨ Refuses(rs, s, d, p, q)`
- `HookOrdered(k)`: *renamed*
  - base: `∃y₁:Int. hookOrder(k, y₁)`
  - simple: `HookOrdered(k)` := `∃y₁:Int. order(k, y₁)`
- `SameChain(k₁, k₂)`: *renamed*
  - base: `(∃y₁:Ind. policyAppliesAt(k₁, y₁) ∧ policyAppliesAt(k₂, y₁)) ∧ (∃y₁:String. hookChain(k₁, y₁) ∧ hookChain(k₂, y₁)) ∧ ((∃y₁:String. hookTable(k₁, y₁) ∧ hookTable(k₂, y₁)) ∨ ¬(∃y₁:String. hookTable(k₁, y₁)) ∧ ¬(∃y₁:String. hookTable(k₂, y₁)))`
  - simple: `SameChain(k₁, k₂)` := `(∃y₁:Ind. at(k₁, y₁) ∧ at(k₂, y₁)) ∧ (∃y₁:String. chain(k₁, y₁) ∧ chain(k₂, y₁)) ∧ ((∃y₁:String. table(k₁, y₁) ∧ table(k₂, y₁)) ∨ ¬(∃y₁:String. table(k₁, y₁)) ∧ ¬(∃y₁:String. table(k₂, y₁)))`
- `HookBefore(k₁, k₂)`: *renamed*
  - base: `SameChain(k₁, k₂) ∧ (HookOrdered(k₁) ∧ ¬HookOrdered(k₂) ∨ (∃y₁:Int. hookOrder(k₁, y₁) ∧ (∃y₁′:Int. hookOrder(k₂, y₁′) ∧ (y₁ < y₁′ ∨ y₁ = y₁′ ∧ rank(k₁) < rank(k₂)))) ∨ ¬HookOrdered(k₁) ∧ ¬HookOrdered(k₂) ∧ rank(k₁) < rank(k₂))`
  - simple: `HookBefore(k₁, k₂)` := `SameChain(k₁, k₂) ∧ (HookOrdered(k₁) ∧ ¬HookOrdered(k₂) ∨ (∃y₁:Int. order(k₁, y₁) ∧ (∃y₁′:Int. order(k₂, y₁′) ∧ (y₁ < y₁′ ∨ y₁ = y₁′ ∧ rank(k₁) < rank(k₂)))) ∨ ¬HookOrdered(k₁) ∧ ¬HookOrdered(k₂) ∧ rank(k₁) < rank(k₂))`
- `Decisive(r)`: *renamed*
  - base: `fw_action_value(r, accept) ∨ fw_action_value(r, drop)`
  - simple: `Decisive(r)` := `act(r, accept) ∨ act(r, drop)`
- `JumpBeforeRule(j, r)`: *renamed*
  - base: `HookOrdered(j) ∧ (¬Ordered(r) ∨ (∃y₁:Int. hookOrder(j, y₁) ∧ (∃y₁′:Int. fw_order(r, y₁′) ∧ y₁ < y₁′)))`
  - simple: `JumpBeforeRule(j, r)` := `HookOrdered(j) ∧ (¬Ordered(r) ∨ (∃y₁:Int. order(j, y₁) ∧ (∃y₁′:Int. order(r, y₁′) ∧ y₁ < y₁′)))`
- `RuleBeforeJump(r, j)`: *renamed*
  - base: `∃y₁:Int. fw_order(r, y₁) ∧ (∃y₁′:Int. hookOrder(j, y₁′) ∧ y₁ < y₁′)`
  - simple: `RuleBeforeJump(r, j)` := `∃y₁:Int. order(r, y₁) ∧ (∃y₁′:Int. order(j, y₁′) ∧ y₁ < y₁′)`
- `HookDecidesBefore(k, s, d, p, q)`: *part*
  - base: `∃k₂:Ind. HookPolicy(k₂) ∧ (HookBefore(k₂, k) ∧ (∃y₁:Ind. policyUsesRuleset(k₂, y₁) ∧ Decides(y₁, s, d, p, q)))`
  - simple: `HookDecidesBefore(k, s, d, p, q)` := `∃k₂:Ind. Hook(k₂) ∧ (HookBefore(k₂, k) ∧ (∃y₁:Ind. applied(y₁, k₂) ∧ Decides(y₁, s, d, p, q)))`
- `ChainRuleBefore(j, s, d, p, q)`: *part*
  - base: `∃b:Ind. HookPolicy(b) ∧ (¬HookOrdered(b) ∧ SameChain(b, j) ∧ (∃y₁:Ind. policyUsesRuleset(b, y₁) ∧ (∃y₀:Ind. ruleInRuleset(y₀, y₁) ∧ (Listed(y₀, y₁) ∧ Decisive(y₀) ∧ RuleBeforeJump(y₀, j) ∧ Match(y₀, s, d, p, q)))))`
  - simple: `ChainRuleBefore(j, s, d, p, q)` := `∃b:Ind. Hook(b) ∧ (¬HookOrdered(b) ∧ SameChain(b, j) ∧ (∃y₁:Ind. applied(y₁, b) ∧ (∃y₀:Ind. rules(y₁, y₀) ∧ (Listed(y₀, y₁) ∧ Decisive(y₀) ∧ RuleBeforeJump(y₀, j) ∧ Match(y₀, s, d, p, q)))))`
- `JumpDecidesBefore(k, r, s, d, p, q)`: *part*
  - base: `∃j:Ind. HookPolicy(j) ∧ (SameChain(j, k) ∧ JumpBeforeRule(j, r) ∧ (∃y₁:Ind. policyUsesRuleset(j, y₁) ∧ Decides(y₁, s, d, p, q)))`
  - simple: `JumpDecidesBefore(k, r, s, d, p, q)` := `∃j:Ind. Hook(j) ∧ (SameChain(j, k) ∧ JumpBeforeRule(j, r) ∧ (∃y₁:Ind. applied(y₁, j) ∧ Decides(y₁, s, d, p, q)))`
- `HookRefuses(k, s, d, p, q)`: *part*
  - base: `∃y₁:Ind. policyUsesRuleset(k, y₁) ∧ (HookOrdered(k) ∧ Refuses(y₁, s, d, p, q) ∧ ¬HookDecidesBefore(k, s, d, p, q) ∧ ¬ChainRuleBefore(k, s, d, p, q) ∨ ¬HookOrdered(k) ∧ (∃y₀:Ind. ruleInRuleset(y₀, y₁) ∧ (FirstMatch(y₀, y₁, s, d, p, q) ∧ fw_action_value(y₀, drop) ∧ ¬JumpDecidesBefore(k, y₀, s, d, p, q) ∧ ¬(∃k₂:Ind. HookPolicy(k₂) ∧ (¬HookOrdered(k₂) ∧ HookBefore(k₂, k) ∧ (∃y₁′:Ind. policyUsesRuleset(k₂, y₁′) ∧ Decides(y₁′, s, d, p, q)))))) ∨ ¬HookOrdered(k) ∧ ¬(∃y₀:Ind. ruleInRuleset(y₀, y₁) ∧ (Listed(y₀, y₁) ∧ Match(y₀, s, d, p, q))) ∧ rulesetDefaultAction_value(y₁, drop) ∧ ¬HookDecidesBefore(k, s, d, p, q))`
  - simple: `HookRefuses(k, s, d, p, q)` := `∃y₁:Ind. applied(y₁, k) ∧ (HookOrdered(k) ∧ Refuses(y₁, s, d, p, q) ∧ ¬HookDecidesBefore(k, s, d, p, q) ∧ ¬ChainRuleBefore(k, s, d, p, q) ∨ ¬HookOrdered(k) ∧ (∃y₀:Ind. rules(y₁, y₀) ∧ (FirstMatch(y₀, y₁, s, d, p, q) ∧ act(y₀, drop) ∧ ¬JumpDecidesBefore(k, y₀, s, d, p, q) ∧ ¬(∃k₂:Ind. Hook(k₂) ∧ (¬HookOrdered(k₂) ∧ HookBefore(k₂, k) ∧ (∃y₁′:Ind. applied(y₁′, k₂) ∧ Decides(y₁′, s, d, p, q)))))) ∨ ¬HookOrdered(k) ∧ ¬(∃y₀:Ind. rules(y₁, y₀) ∧ (Listed(y₀, y₁) ∧ Match(y₀, s, d, p, q))) ∧ dflt(y₁, drop) ∧ ¬HookDecidesBefore(k, s, d, p, q))`
- `Ipv4Hook(k)`: *part*
  - base: `HookPolicy(k) ∧ ¬(hookTable(k, "mac") ∨ hookTable(k, "ipv6"))`
  - simple: `Ipv4Hook(k)` := `Hook(k) ∧ ¬(table(k, "mac") ∨ table(k, "ipv6"))`
- `DevHook(k, c)`: *shorter*
  - base: `∃y₁:Ind. policyAppliesAt(k, y₁) ∧ (y₁ = c ∨ hostedOn(y₁, c))`
  - simple: `DevHook(k, c)` := `at(k, c)`
- `Meets(k, c, hin, i, hout, o)`: *renamed*
  - base: `Ipv4Hook(k) ∧ (DevHook(k, c) ∧ (hin ∧ hookChain(k, "prerouting") ∨ hin ∧ hout ∧ hookChain(k, "forward") ∨ hin ∧ ¬hout ∧ hookChain(k, "input") ∨ ¬hin ∧ hookChain(k, "output") ∨ hout ∧ hookChain(k, "postrouting")) ∨ hin ∧ policyAppliesAt(k, i) ∧ hookChain(k, "input") ∨ hout ∧ policyAppliesAt(k, o) ∧ hookChain(k, "output"))`
  - simple: `Meets(k, c, hin, i, hout, o)` := `Ipv4Hook(k) ∧ (DevHook(k, c) ∧ (hin ∧ chain(k, "prerouting") ∨ hin ∧ hout ∧ chain(k, "forward") ∨ hin ∧ ¬hout ∧ chain(k, "input") ∨ ¬hin ∧ chain(k, "output") ∨ hout ∧ chain(k, "postrouting")) ∨ hin ∧ at(k, i) ∧ chain(k, "input") ∨ hout ∧ at(k, o) ∧ chain(k, "output"))`
- `HopRefused(c, hin, i, hout, o, s, d, p, q)`: *part*
  - base: `∃k:Ind. HookPolicy(k) ∧ (Meets(k, c, hin, i, hout, o) ∧ HookRefuses(k, s, d, p, q))`
  - simple: `HopRefused(c, hin, i, hout, o, s, d, p, q)` := `∃k:Ind. Hook(k) ∧ (Meets(k, c, hin, i, hout, o) ∧ HookRefuses(k, s, d, p, q))`
- `Hooked(c)`: *part*
  - base: `PhysicalChassis(c) ∧ (∃k:Ind. HookPolicy(k) ∧ (DevHook(k, c) ∨ (∃y₁:Ind. policyAppliesAt(k, y₁) ∧ DevL3(y₁, c))))`
  - simple: `Hooked(c)` := `Device(c) ∧ (∃k:Ind. Hook(k) ∧ (DevHook(k, c) ∨ (∃i:Ind. at(k, i) ∧ DevL3(i, c))))`
- `Policy(p, z₁, z₂)`: *shorter*
  - base: `ZonePairPolicy(p) ∧ policyFromZone(p, z₁) ∧ policyToZone(p, z₂)`
  - simple: `Policy(a, z₁, z₂)` := `from_zone(a, z₁) ∧ to_zone(a, z₂)`
- `HasPolicy(z₁, z₂)`: *part*
  - base: `∃y₀:Ind. policyFromZone(y₀, z₁) ∧ Policy(y₀, z₁, z₂)`
  - simple: `HasPolicy(z₁, z₂)` := `∃y₀:Ind. from_zone(y₀, z₁) ∧ Policy(y₀, z₁, z₂)`
- `PairAccepts(z₁, z₂, s, d, p, q)`: *part*
  - base: `(∃y₀:Ind. policyFromZone(y₀, z₁) ∧ (Policy(y₀, z₁, z₂) ∧ (∃y₁:Ind. policyUsesRuleset(y₀, y₁) ∧ Accepts(y₁, s, d, p, q)))) ∨ ¬HasPolicy(z₁, z₂) ∧ z₁ ≠ z₂ ∧ zoneDefaultAction_value(z₂, accept)`
  - simple: `PairAccepts(z₁, z₂, s, d, p, q)` := `(∃y₀:Ind. from_zone(y₀, z₁) ∧ (Policy(y₀, z₁, z₂) ∧ (∃y₁:Ind. applied(y₁, y₀) ∧ Accepts(y₁, s, d, p, q)))) ∨ ¬HasPolicy(z₁, z₂) ∧ z₁ ≠ z₂ ∧ dflt(z₂, accept)`
- `ZoneIn(c, hin, i, z)`: *renamed*
  - base: `hin ∧ interfacePartOfZone(i, z) ∨ ¬hin ∧ OwnZone(c, z)`
  - simple: `ZoneIn(c, hin, i, z)` := `hin ∧ zone(i, z) ∨ ¬hin ∧ OwnZone(c, z)`
- `HopAccepts(c, hin, i, o, s, d, p, q)`: *renamed*
  - base: `¬HopRefused(c, hin, i, ⊤, o, s, d, p, q) ∧ (¬Firewall(c) ∨ (∃z₁:Ind. SecurityZone(z₁) ∧ (ZoneIn(c, hin, i, z₁) ∧ (∃y₁:Ind. interfacePartOfZone(o, y₁) ∧ PairAccepts(z₁, y₁, s, d, p, q)))) ∨ ¬(∃z₁:Ind. SecurityZone(z₁) ∧ ZoneIn(c, hin, i, z₁)) ∧ (∃y₁:Ind. interfacePartOfZone(o, y₁) ∧ zoneDefaultAction_value(y₁, accept)))`
  - simple: `HopAccepts(c, hin, i, o, s, d, p, q)` := `¬HopRefused(c, hin, i, ⊤, o, s, d, p, q) ∧ (¬Firewall(c) ∨ (∃z₁:Ind. Zone(z₁) ∧ (ZoneIn(c, hin, i, z₁) ∧ (∃y₁:Ind. zone(o, y₁) ∧ PairAccepts(z₁, y₁, s, d, p, q)))) ∨ ¬(∃z₁:Ind. Zone(z₁) ∧ ZoneIn(c, hin, i, z₁)) ∧ (∃y₁:Ind. zone(o, y₁) ∧ dflt(y₁, accept)))`
- `Masquerade(n)`: *shorter*
  - base: `(∃y₁:Ind. hasNATAction(n, y₁) ∧ (natActionLabel(y₁, "masquerade") ∨ natActionLabel(y₁, "interface"))) ∨ nat_action(n, "masquerade")`
  - simple: `Masquerade(n)` := `translation(n, "masquerade") ∨ translation(n, "interface") ∨ nat_action(n, "masquerade")`
- `NatMatch(n, s, d, p, q)`: *value*
  - base: `(¬(∃y₁:Ind. natSourceAddress(n, y₁)) ∨ (∃y₁:Ind. natSourceAddress(n, y₁) ∧ AddrMatch(y₁, s))) ∧ (¬(∃y₁:Ind. natDestinationAddress(n, y₁)) ∨ (∃y₁:Ind. natDestinationAddress(n, y₁) ∧ AddrMatch(y₁, d))) ∧ (nat_protocol_any(n) ∨ ¬(∃y₁:String. nat_protocol(n, y₁)) ∨ nat_protocol_proto(n, p)) ∧ (¬(∃y₁:Ind. natOriginalPort(n, y₁)) ∨ (∃y₁:Ind. natOriginalPort(n, y₁) ∧ (∃y₁′:Int, y₂:Int. port_spec_range(y₁, y₁′, y₂) ∧ (y₁′ ≤ q ∧ q ≤ y₂))))`
  - simple: `NatMatch(n, s, d, p, q)` := `(¬(∃t:String. source(n, t)) ∨ (∃σ:Pfx. src_rng(n, σ) ∧ s ∈ σ)) ∧ (¬(∃t:String. destination(n, t)) ∨ (∃σ:Pfx. dst_rng(n, σ) ∧ d ∈ σ)) ∧ (proto_any(n) ∨ ¬(∃t:String. protocol(n, t)) ∨ proto(n, p)) ∧ (¬(∃t:String. original_port(n, t)) ∨ (∃lo:Int, hi:Int. oport(n, lo, hi) ∧ (lo ≤ q ∧ q ≤ hi)))`
- `SnatTo(c, o, s, d, p, q, t)`: *value*
  - base: `∃y₀:Ind. natOutboundInterface(y₀, o) ∧ (nat_type(y₀, "source") ∧ DevL3(o, c) ∧ Masquerade(y₀) ∧ NatMatch(y₀, s, d, p, q) ∧ (∃y₀′:Ind. ipAttachedTo(y₀′, o) ∧ Ip(y₀′, t)))`
  - simple: `SnatTo(c, o, s, d, p, q, t)` := `∃n:Ind. outbound_interface(n, o) ∧ (nat_type(n, "source") ∧ DevL3(o, c) ∧ Masquerade(n) ∧ NatMatch(n, s, d, p, q) ∧ (∃σ:Pfx. addr(o, t, σ)))`
- `Translated(c, o, s, d, p, q)`: *value*
  - base: `∃y₀:Ind. natOutboundInterface(y₀, o) ∧ (nat_type(y₀, "source") ∧ DevL3(o, c) ∧ Masquerade(y₀) ∧ NatMatch(y₀, s, d, p, q) ∧ (∃y₀′:Ind. ipAttachedTo(y₀′, o) ∧ HasIp(y₀′)))`
  - simple: `Translated(c, o, s, d, p, q)` := `∃n:Ind. outbound_interface(n, o) ∧ (nat_type(n, "source") ∧ DevL3(o, c) ∧ Masquerade(n) ∧ NatMatch(n, s, d, p, q) ∧ (∃x:BV32, σ:Pfx. addr(o, x, σ)))`
- `SnatStep(c, o, s, d, p, q, s₂)`: *same*
  - base: `SnatTo(c, o, s, d, p, q, s₂) ∨ ¬Translated(c, o, s, d, p, q) ∧ s₂ = s`
- `Step(c, hin, i, s, d, p, q, e, out, hout, o, c₂, hin₂, i₂, s₂)`: *sum*
  - base: `out = 3 ∧ (¬Routed(c, d) ∨ LPM(c, d, e) ∧ Route(e) ∧ Discard(e)) ∨ out = 1 ∧ LPM(c, d, e) ∧ hout ∧ ConnEntry(c, e, o) ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ out = 0 ∧ (LPM(c, d, e) ∧ Route(e) ∧ ¬Discard(e)) ∧ NHDev(e, c₂) ∧ (hout ∧ Egress(e, c, o) ∨ ¬hout ∧ ¬(∃j:Ind. L3Interface(j) ∧ Egress(e, c, j))) ∧ hin₂ ∧ NHIngress(e, i₂) ∧ (hout ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ ¬hout ∧ s₂ = s) ∨ out = 2 ∧ (LPM(c, d, e) ∧ Route(e) ∧ ¬Discard(e)) ∧ ¬(∃c₃:Ind. PhysicalChassis(c₃) ∧ NHDev(e, c₃)) ∧ (hout ∧ Egress(e, c, o) ∨ ¬hout ∧ ¬(∃j:Ind. L3Interface(j) ∧ Egress(e, c, j))) ∧ (hout ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ ¬hout ∧ s₂ = s)`
  - simple: `Step(c, hin, i, s, d, p, q, ε, out, hout, o, c₂, hin₂, i₂, s₂)` := `out = 3 ∧ (¬Routed(c, d) ∨ (∃r:Ind. ε = route(r) ∧ LPM(c, d, ε) ∧ Route(r) ∧ Discard(r))) ∨ out = 1 ∧ (∃x:BV32. ε = conn(o, x) ∧ LPM(c, d, ε) ∧ hout ∧ ConnEntry(c, x, o)) ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ out = 0 ∧ (∃r:Ind. ε = route(r) ∧ (LPM(c, d, ε) ∧ Route(r) ∧ ¬Discard(r)) ∧ NHDev(r, c₂) ∧ (hout ∧ Egress(r, c, o) ∨ ¬hout ∧ ¬(∃j:Ind. Interface(j) ∧ Egress(r, c, j))) ∧ hin₂ ∧ NHIngress(r, i₂)) ∧ (hout ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ ¬hout ∧ s₂ = s) ∨ out = 2 ∧ (∃r:Ind. ε = route(r) ∧ (LPM(c, d, ε) ∧ Route(r) ∧ ¬Discard(r)) ∧ ¬(∃c₃:Ind. Device(c₃) ∧ NHDev(r, c₃)) ∧ (hout ∧ Egress(r, c, o) ∨ ¬hout ∧ ¬(∃j:Ind. Interface(j) ∧ Egress(r, c, j)))) ∧ (hout ∧ SnatStep(c, o, s, d, p, q, s₂) ∨ ¬hout ∧ s₂ = s)`
- `Wire0(p, q)`: *renamed*
  - base: `isWiredTo(p, q) ∧ p ≠ q ∧ (∃y₁:Ind. belongsTo(p, y₁)) ∧ (∃y₁:Ind. belongsTo(q, y₁))`
  - simple: `Wire0(p, q)` := `cabled_to(p, q) ∧ p ≠ q ∧ (∃y₁:Ind. device(p, y₁)) ∧ (∃y₁:Ind. device(q, y₁))`
- `Wire(p, q)`: *renamed*
  - base: `Wire0(p, q) ∧ (∃y₁:Ind. belongsTo(p, y₁) ∧ (∃y₁′:Ind. belongsTo(q, y₁′) ∧ y₁ ≠ y₁′))`
  - simple: `Wire(p, q)` := `Wire0(p, q) ∧ (∃y₁:Ind. device(p, y₁) ∧ (∃y₁′:Ind. device(q, y₁′) ∧ y₁ ≠ y₁′))`
- `Link(c₁, c₂)`: *renamed*
  - base: `∃y₀:Ind, y₁:Ind. isWiredTo(y₀, y₁) ∧ (Wire(y₀, y₁) ∧ belongsTo(y₀, c₁) ∧ belongsTo(y₁, c₂))`
  - simple: `Link(c₁, c₂)` := `∃y₀:Ind, y₁:Ind. cabled_to(y₀, y₁) ∧ (Wire(y₀, y₁) ∧ device(y₀, c₁) ∧ device(y₁, c₂))`
- `LinkMinusWire(c₁, c₂, p₀, q₀)`: *renamed*
  - base: `∃y₀:Ind, y₁:Ind. isWiredTo(y₀, y₁) ∧ (Wire(y₀, y₁) ∧ belongsTo(y₀, c₁) ∧ belongsTo(y₁, c₂) ∧ ¬(y₀ = p₀ ∧ y₁ = q₀ ∨ y₀ = q₀ ∧ y₁ = p₀))`
  - simple: `LinkMinusWire(c₁, c₂, p₀, q₀)` := `∃y₀:Ind, y₁:Ind. cabled_to(y₀, y₁) ∧ (Wire(y₀, y₁) ∧ device(y₀, c₁) ∧ device(y₁, c₂) ∧ ¬(y₀ = p₀ ∧ y₁ = q₀ ∨ y₀ = q₀ ∧ y₁ = p₀))`
- `L1Vlan(p, vl)`: *layers*
  - base: `∃y₀:Ind. logicallyBoundTo(y₀, p) ∧ taggedWith(vl, y₀)`
  - simple: `L1Vlan(p, n)` := `vlans(p, n) ∨ (∃q:Ind. bound_to(q, p) ∧ vlans(q, n))`
- `LinkVlan(c₁, c₂, vl)`: *renamed*
  - base: `∃y₀:Ind, y₁:Ind. isWiredTo(y₀, y₁) ∧ (Wire0(y₀, y₁) ∧ belongsTo(y₀, c₁) ∧ belongsTo(y₁, c₂) ∧ (L1Vlan(y₀, vl) ∨ L1Vlan(y₁, vl)))`
  - simple: `LinkVlan(c₁, c₂, vl)` := `∃y₀:Ind, y₁:Ind. cabled_to(y₀, y₁) ∧ (Wire0(y₀, y₁) ∧ device(y₀, c₁) ∧ device(y₁, c₂) ∧ (L1Vlan(y₀, vl) ∨ L1Vlan(y₁, vl)))`
- `VlanMember(vl, c)`: *renamed*
  - base: `(∃c₂:Ind. PhysicalChassis(c₂) ∧ (LinkVlan(c, c₂, vl) ∨ LinkVlan(c₂, c, vl))) ∨ (∃y₀:Ind. onVlan(y₀, vl) ∧ DevL3(y₀, c))`
  - simple: `VlanMember(vl, c)` := `(∃c₂:Ind. Device(c₂) ∧ (LinkVlan(c, c₂, vl) ∨ LinkVlan(c₂, c, vl))) ∨ (∃y₀:Ind. vlan(y₀, vl) ∧ DevL3(y₀, c))`
- `ActiveL1(p)`: *layers*
  - base: `∃y₀:Ind. logicallyBoundTo(y₀, p) ∧ ((∃y₀′:Ind. taggedWith(y₀′, y₀)) ∨ (∃y₀′:Ind. boundToL2(y₀′, y₀)))`
  - simple: `ActiveL1(p)` := `∃q:Ind. (q = p ∧ L2(p) ∨ bound_to(q, p) ∧ L2(q)) ∧ ((∃n:Int. vlans(q, n)) ∨ L3(q) ∨ (∃j:Ind. bound_to(j, q) ∧ ¬L2(j) ∧ L3(j)))`
- `Reach0(x, y)`: *same*
  - base: `x = y ∨ Link(x, y)`
- `Reach1(x, y)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (Reach0(x, z) ∧ Reach0(z, y))`
  - simple: `Reach1(x, y)` := `∃z:Ind. Device(z) ∧ (Reach0(x, z) ∧ Reach0(z, y))`
- `Reach2(x, y)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (Reach1(x, z) ∧ Reach1(z, y))`
  - simple: `Reach2(x, y)` := `∃z:Ind. Device(z) ∧ (Reach1(x, z) ∧ Reach1(z, y))`
- `ReachMinusWire0(x, y, p₀, q₀)`: *same*
  - base: `x = y ∨ LinkMinusWire(x, y, p₀, q₀)`
- `ReachMinusWire1(x, y, p₀, q₀)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachMinusWire0(x, z, p₀, q₀) ∧ ReachMinusWire0(z, y, p₀, q₀))`
  - simple: `ReachMinusWire1(x, y, p₀, q₀)` := `∃z:Ind. Device(z) ∧ (ReachMinusWire0(x, z, p₀, q₀) ∧ ReachMinusWire0(z, y, p₀, q₀))`
- `ReachMinusWire2(x, y, p₀, q₀)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachMinusWire1(x, z, p₀, q₀) ∧ ReachMinusWire1(z, y, p₀, q₀))`
  - simple: `ReachMinusWire2(x, y, p₀, q₀)` := `∃z:Ind. Device(z) ∧ (ReachMinusWire1(x, z, p₀, q₀) ∧ ReachMinusWire1(z, y, p₀, q₀))`
- `ReachMinusDev0(x, y, d)`: *same*
  - base: `x = y ∨ Link(x, y) ∧ x ≠ d ∧ y ≠ d`
- `ReachMinusDev1(x, y, d)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachMinusDev0(x, z, d) ∧ ReachMinusDev0(z, y, d))`
  - simple: `ReachMinusDev1(x, y, d)` := `∃z:Ind. Device(z) ∧ (ReachMinusDev0(x, z, d) ∧ ReachMinusDev0(z, y, d))`
- `ReachMinusDev2(x, y, d)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachMinusDev1(x, z, d) ∧ ReachMinusDev1(z, y, d))`
  - simple: `ReachMinusDev2(x, y, d)` := `∃z:Ind. Device(z) ∧ (ReachMinusDev1(x, z, d) ∧ ReachMinusDev1(z, y, d))`
- `ReachVlan0(x, y, vl)`: *same*
  - base: `x = y ∨ LinkVlan(x, y, vl)`
- `ReachVlan1(x, y, vl)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachVlan0(x, z, vl) ∧ ReachVlan0(z, y, vl))`
  - simple: `ReachVlan1(x, y, vl)` := `∃z:Ind. Device(z) ∧ (ReachVlan0(x, z, vl) ∧ ReachVlan0(z, y, vl))`
- `ReachVlan2(x, y, vl)`: *renamed*
  - base: `∃z:Ind. PhysicalChassis(z) ∧ (ReachVlan1(x, z, vl) ∧ ReachVlan1(z, y, vl))`
  - simple: `ReachVlan2(x, y, vl)` := `∃z:Ind. Device(z) ∧ (ReachVlan1(x, z, vl) ∧ ReachVlan1(z, y, vl))`
- `IpOn(i, x)`: *value*
  - base: `∃y₀:Ind. ipAttachedTo(y₀, i) ∧ (hasIpValue_ipv4(y₀, x))`
  - simple: `IpOn(i, x)` := `∃σ:Pfx. addr(i, x, σ)`
- `MlagOf(i, m)`: *layers*
  - base: `∃y₁:Ind. boundToL2(i, y₁) ∧ (interfaceTaggedWithMlag(y₁, m))`
  - simple: `MlagOf(i, d, k)` := `∃q:Ind. (q = i ∧ L2(i) ∨ bound_to(i, q) ∧ ¬L2(i) ∧ L3(i)) ∧ mlag_id(q, k) ∧ (∃c:Ind, m:Ind. device(q, c) ∧ mlag(c, m) ∧ domain(m, d))`
- `MlagPeers(i, j)`: *value*
  - base: `(∃y₁:Ind. boundToL2(i, y₁) ∧ (∃y₁′:Ind. interfaceTaggedWithMlag(y₁, y₁′) ∧ MlagOf(j, y₁′))) ∧ (∃y₁:Ind. l3ManagedBy(i, y₁)) ∧ (∃y₁:Ind. l3ManagedBy(j, y₁)) ∧ ¬(∃y₁:Ind. l3ManagedBy(i, y₁) ∧ (l3ManagedBy(j, y₁)))`
  - simple: `MlagPeers(i, j)` := `(∃d:String, k:String. MlagOf(i, d, k) ∧ MlagOf(j, d, k)) ∧ (∃c:Ind, c′:Ind. device(i, c) ∧ device(j, c′) ∧ c ≠ c′)`
- `InPopulationDomain(c)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Pop(y₁′))))`
  - simple: `InPopulationDomain(c)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ Pop(σ))`
- `InDmzDomain(c)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Dmz(y₁′))))`
  - simple: `InDmzDomain(c)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ Dmz(σ))`
- `InManagementDomain(c)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Mgmt(y₁′))))`
  - simple: `InManagementDomain(c)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ Mgmt(σ))`
- `InInternetDomain(c)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ InternetSubnet(y₁′))))`
  - simple: `InInternetDomain(c)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ InternetSubnet(σ))`
- `ZoneInPopulationDomain(c, z)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ interfacePartOfZone(y₁, z) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Pop(y₁′))))`
  - simple: `ZoneInPopulationDomain(c, z)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ zone(i, z) ∧ Pop(σ))`
- `ZoneInDmzDomain(c, z)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ interfacePartOfZone(y₁, z) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Dmz(y₁′))))`
  - simple: `ZoneInDmzDomain(c, z)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ zone(i, z) ∧ Dmz(σ))`
- `ZoneInManagementDomain(c, z)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ interfacePartOfZone(y₁, z) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ Mgmt(y₁′))))`
  - simple: `ZoneInManagementDomain(c, z)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ zone(i, z) ∧ Mgmt(σ))`
- `ZoneInInternetDomain(c, z)`: *value*
  - base: `∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ DevL3(y₁, c) ∧ interfacePartOfZone(y₁, z) ∧ (∃y₁′:Ind. ipBelongsToSubnet(y₀, y₁′) ∧ (HasPrefix(y₁′) ∧ InternetSubnet(y₁′))))`
  - simple: `ZoneInInternetDomain(c, z)` := `∃i:Ind, x:BV32, σ:Pfx. addr(i, x, σ) ∧ (DevL3(i, c) ∧ zone(i, z) ∧ InternetSubnet(σ))`
- `SeveralDomains(c)`: *same*
  - base: `InPopulationDomain(c) ∧ InDmzDomain(c) ∨ InPopulationDomain(c) ∧ InManagementDomain(c) ∨ InPopulationDomain(c) ∧ InInternetDomain(c) ∨ InDmzDomain(c) ∧ InManagementDomain(c) ∨ InDmzDomain(c) ∧ InInternetDomain(c) ∨ InManagementDomain(c) ∧ InInternetDomain(c)`
- `MgmtIface(f, i)`: *domain*
  - base: `∃s:Ind. Subnet(s) ∧ (Mgmt(s) ∧ IfaceIn(i, f, s))`
  - simple: `MgmtIface(f, i)` := `∃s:Ind. Σ(s) ∧ (Mgmt(s) ∧ IfaceIn(i, f, s))`
- `MgmtZone(f, z)`: *renamed*
  - base: `∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ MgmtIface(f, y₀)`
  - simple: `MgmtZone(f, z)` := `∃y₀:Ind. zone(y₀, z) ∧ MgmtIface(f, y₀)`
- `LocalOf(f, z)`: *same*
  - base: `LocalZone(z) ∧ ZoneDev(z, f)`
- `Production(f, z)`: *same*
  - base: `ZoneDev(z, f) ∧ ¬MgmtZone(f, z) ∧ ¬LocalOf(f, z)`
- `InPolicy(r, p)`: *part*
  - base: `∃y₁:Ind. policyUsesRuleset(p, y₁) ∧ Listed(r, y₁)`
  - simple: `InPolicy(r, p)` := `∃y₁:Ind. applied(y₁, p) ∧ Listed(r, y₁)`
- `SrcAny(r)`: *value*
  - base: `¬(∃y₁:Ind. fwSourceAddress(r, y₁)) ∨ (∃y₁:Ind. fwSourceAddress(r, y₁) ∧ (∃y₃:Int. addr_prefix_range(y₁, 0, 255.255.255.255, y₃)))`
  - simple: `SrcAny(r)` := `¬(∃t:String. source(r, t)) ∨ (∃l:Int. src_rng(r, ⟨0, 255.255.255.255, l⟩))`
- `DstAny(r)`: *value*
  - base: `¬(∃y₁:Ind. fwDestinationAddress(r, y₁)) ∨ (∃y₁:Ind. fwDestinationAddress(r, y₁) ∧ (∃y₃:Int. addr_prefix_range(y₁, 0, 255.255.255.255, y₃)))`
  - simple: `DstAny(r)` := `¬(∃t:String. destination(r, t)) ∨ (∃l:Int. dst_rng(r, ⟨0, 255.255.255.255, l⟩))`
- `ProtoAny(r)`: *renamed*
  - base: `fw_flow_any(r) ∨ ¬(∃y₁:String. fw_flow(r, y₁))`
  - simple: `ProtoAny(r)` := `proto_any(r) ∨ ¬(∃y₁:String. protocol(r, y₁))`
- `InterPopPolicy(p)`: *domain*
  - base: `∃a:Ind, b:Ind. Subnet(a) ∧ Subnet(b) ∧ (Pop(a) ∧ Pop(b) ∧ a ≠ b ∧ (∃za:Ind, zb:Ind. SecurityZone(za) ∧ SecurityZone(zb) ∧ (PopZone(a, za) ∧ PopZone(b, zb) ∧ Policy(p, za, zb))))`
  - simple: `InterPopPolicy(p)` := `∃a:Ind, b:Ind. Σ(a) ∧ Σ(b) ∧ (Pop(a) ∧ Pop(b) ∧ a ≠ b ∧ (∃za:Ind, zb:Ind. Zone(za) ∧ Zone(zb) ∧ (PopZone(a, za) ∧ PopZone(b, zb) ∧ Policy(p, za, zb))))`
- `PopPolicy(a, b)`: *renamed*
  - base: `∃za:Ind, zb:Ind. SecurityZone(za) ∧ SecurityZone(zb) ∧ (PopZone(a, za) ∧ PopZone(b, zb) ∧ HasPolicy(za, zb))`
  - simple: `PopPolicy(a, b)` := `∃za:Ind, zb:Ind. Zone(za) ∧ Zone(zb) ∧ (PopZone(a, za) ∧ PopZone(b, zb) ∧ HasPolicy(za, zb))`
- `InPopulation(x)`: *domain*
  - base: `∃s:Ind. Subnet(s) ∧ (Pop(s) ∧ InSubnet(x, s))`
  - simple: `InPopulation(x)` := `∃s:Ind. Σ(s) ∧ (Pop(s) ∧ InSubnet(x, s))`
- `Present(x)`: *shorter*
  - base: `(∃y₀:Ind. hasIpValue_ipv4(y₀, x) ∧ (∃y₁:Ind. ipAttachedTo(y₀, y₁))) ∨ (∃y₀:Ind. ip_address_ipv4(y₀, x) ∧ (∃y₀′:Ind. hasARPEntry(y₀′, y₀) ∧ (∃y₀′′:Ind. hasARPTable(y₀′′, y₀′))))`
  - simple: `Present(x)` := `(∃i:Ind, σ:Pfx. addr(i, x, σ)) ∨ (∃c:Ind, e:Ind. arp_table(c, e) ∧ arp_ip(e, x))`
- `ServerSubnet(s)`: *value*
  - base: `¬(∃y₀:Ind. managesSubnet(y₀, s)) ∧ (∃y₀:Ind, y₁:Ind. ipAttachedTo(y₀, y₁) ∧ (HasIp(y₀) ∧ SubnetOf(y₀, s) ∧ (∃c:Ind. PhysicalChassis(c) ∧ (DevL3(y₁, c) ∧ ¬Firewall(c)))))`
  - simple: `ServerSubnet(σ)` := `¬(∃p:Ind. pool_net(p, σ)) ∧ (∃i:Ind, x:BV32. addr(i, x, σ) ∧ (∃c:Ind. Device(c) ∧ (DevL3(i, c) ∧ ¬Firewall(c))))`
- `RangeCovers(o, s)`: *value*
  - base: `∃y₁:BV32, y₂:BV32, y₃:Int. addr_prefix_range(o, y₁, y₂, y₃) ∧ (∃y₁′:BV32, y₂′:BV32, y₃′:Int. subnetPrefix(s, y₁′, y₂′, y₃′) ∧ (y₁ ≤ᵤ y₁′ ∧ y₂′ ≤ᵤ y₂))`
  - simple: `RangeCovers(n, σ)` := `∃σ′:Pfx. src_rng(n, σ′) ∧ (lo(σ′) ≤ᵤ lo(σ) ∧ hi(σ) ≤ᵤ hi(σ′))`
- `SnatCovers(n, s)`: *value*
  - base: `nat_type(n, "source") ∧ (∃y₁:Ind. natSourceAddress(n, y₁) ∧ RangeCovers(y₁, s))`
  - simple: `SnatCovers(n, σ)` := `nat_type(n, "source") ∧ RangeCovers(n, σ)`
- `DmzZoneOfFirewall(z)`: *domain*
  - base: `∃d:Ind. Subnet(d) ∧ (Dmz(d) ∧ (∃y₀:Ind. interfacePartOfZone(y₀, z) ∧ IfaceIn(y₀, dzf, d)))`
  - simple: `DmzZoneOfFirewall(z)` := `∃d:Ind. Σ(d) ∧ (Dmz(d) ∧ (∃y₀:Ind. zone(y₀, z) ∧ IfaceIn(y₀, dzf, d)))`

