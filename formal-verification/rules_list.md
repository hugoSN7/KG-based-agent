# Rules as first-order formulas

Each rule is a set of closed formulas over the OWL vocabulary of the KG and the
definitions of `kgfv/logic/network.py` (`SEMANTICS.md` §7); Z3 decides each
one against the closed theory of the KG. The severity in parentheses is the
verdict when the formula is violated. Formulas are abbreviated here (class
guards and packet bounds left out); `fol/formulas.md`, written on every run,
prints them in full with the verdicts.

- `kgfv/rules/topology.py`
  - `DP_EXPLICIT_TOPOLOGY_INCOMPLETE` (WARN): every port in use is cabled.
    `¬∃p. ActiveL1(p) ∧ ¬∃q. Wire0(p, q)`, with `ActiveL1(p)` = bound to an L2 interface that carries a VLAN or an L3 interface.
  - `DP_SINGLE_FAILURE` (WARN): no single cable or device failure disconnects two connected devices, and the cables connect every pair.
    `¬∃p,q,c₁,c₂. Wire(p,q) ∧ Reach(c₁,c₂) ∧ ¬ReachMinusWire(c₁,c₂,p,q)`;
    `¬∃d,c₁,c₂. c₁,c₂ ≠ d ∧ Reach(c₁,c₂) ∧ ¬ReachMinusDev(c₁,c₂,d)`;
    `∀c₁,c₂. Reach(c₁,c₂)`.
  - `DP_VLAN_DISCONTINUITY` (WARN): two devices of a numbered VLAN are joined by cables carrying it.
    `¬∃vl,c₁,c₂. VlanMember(vl,c₁) ∧ VlanMember(vl,c₂) ∧ ¬ReachVlan(c₁,c₂,vl)`.
- `kgfv/rules/forwarding.py`
  - `DP_FORWARDING_LOOP` (FAIL): no destination is forwarded in a cycle.
    `¬∃x, c₀…c_K, r₀…r_{K-1}. ⋀ᵢ LPM(cᵢ,x,rᵢ) ∧ ¬Discard(rᵢ) ∧ NHDev(rᵢ,cᵢ₊₁)`, K one more than the number of forwarding devices (pigeonhole).
  - `DHCP_DNS_UNREACHABLE` (FAIL): a DNS server handed out to a subnet it is not in is reached on udp/53.
    `∀pool,s,x. managesSubnet(pool,s) ∧ dhcp_dns_server(pool,x) ∧ ¬InSubnet(x,s) → ∃g,i,c,h,π. assignsDefaultGateway(pool,g) ∧ Ip(g)∈s ∧ Owner(g,i) ∧ DevL3(i,c) ∧ HostIn(src(h),s) ∧ dst(h)=x ∧ udp/53 ∧ Path_K(π,c,i,h) ∧ (Delivered(π) ∨ Exits(π)) ∧ AcceptedAll(π)`.
- `kgfv/rules/firewall.py` (a, b rules of one ruleset rs, a before b; `Covers(a,b) = ∀h. Match(b,h) → Match(a,h)`;
  `Dead(a,b)` = `Covers(a,b)` when both are ordered, else covering both ways; the four pair categories are exclusive)
  - `FW_ANY_ANY_PERMIT` (WARN): `¬∃r,rs. Listed(r,rs) ∧ Accepting(r) ∧ ∀h. Match(r,h)`.
  - `FW_POLICY_CONFLICT` (FAIL): `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ Dead(a,b) ∧ ¬SameAction(a,b)`.
  - `FW_RULE_SHADOWED` (WARN): `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ Dead(a,b) ∧ SameAction(a,b)`.
  - `FW_FIRST_MATCH_CONFLICT` (WARN): `¬∃a,b,rs,h. Match(a,h) ∧ Match(b,h) ∧ ¬Dead(a,b) ∧ ¬SameAction(a,b) ∧ Ordered(a) ∧ Ordered(b)`.
  - `FW_ORDER_DEPENDENT` (WARN): the same with an `fw_order` missing.
- `kgfv/rules/addressing.py`
  - `IP_DUPLICATE_ASSIGNMENT` (FAIL): no IPv4 address is held by two L3 interfaces that are not MLAG peers.
    `¬∃x,i,j. rank(i) < rank(j) ∧ IpOn(i,x) ∧ IpOn(j,x) ∧ ¬MlagPeers(i,j)`, with `IpOn(i,x)` = an address of value x attached to i (one node attached twice or two nodes of one value), and `MlagPeers(i,j)` = i and j bound to L2 interfaces tagged with a common MlagId, managed by two different OSes. The structural check `IP_MLAG_SHARED_ADDRESS` (INFO) still names the addresses MLAG peers share.
- `kgfv/rules/hld_separation.py` (requires usf and dzf; the rules relating two firewalls are INFO when usf = dzf)
  - `HLD_SEPARATION_OF_FUNCTIONS` (FAIL): domains (population, DMZ, management, internet subnets) do not overlap; the DMZ/Internet firewall has no population address; a device in several domains is a firewall whose zones do not mix them.
    `¬∃s₁,s₂. Domᵢ(s₁) ∧ Domⱼ(s₂) ∧ Overlap(s₁,s₂)` (i ≠ j); `¬∃c. SeveralDomains(c) ∧ L3Device(c) ∧ ¬Firewall(c)`; `¬∃c,z. SeveralDomains(c) ∧ Firewall(c) ∧ ZoneInDomᵢ(c,z) ∧ ZoneInDomⱼ(c,z)`.
  - `HLD_RAT_SECURITY_ISOLATION` (FAIL, usf ≠ dzf): `¬∃d. Dmz(d) ∧ DevIn(usf,d)`.
- `kgfv/rules/hld_least_privilege.py`
  - `HLD_P1_DEFAULT_DENY` (FAIL): `∀p. ZonePairPolicy(p) on a firewall, not from its own zone → ∃rs. policyUsesRuleset(p,rs) ∧ rulesetDefaultAction(rs) = drop`; `¬∃z. z on a firewall ∧ zoneDefaultAction(z) ≠ drop`. With usf ≠ dzf, a policy of usf toward a zone holding an inter-firewall link interface is not judged: dzf, the exit, polices what it passes, and its own policies are. The only rule that judges default actions.
  - `HLD_P1_POPULATIONS_EXPLICIT` (FAIL, usf): `∀a,b. Pop(a) ∧ Pop(b) ∧ a ≠ b → ∃za,zb. PopZone(a,za) ∧ PopZone(b,zb) ∧ HasPolicy(za,zb)`.
  - `HLD_P1_LEAST_PRIVILEGE_BROAD` (WARN, usf): `¬∃r,p,s₁,s₂,h. InterPopPolicy(p) ∧ r ∈ p ∧ Accepting(r) ∧ ¬∀h'.Match(r,h') ∧ (ProtoAny(r) ∨ SrcAny(r) ∧ DstAny(r)) ∧ Pop(s₁) ∧ Pop(s₂) ∧ s₁ ≠ s₂ ∧ HostIn(src(h),s₁) ∧ HostIn(dst(h),s₂) ∧ Match(r,h)`.
  - `HLD_P1_PERMITS_ENFORCED` (FAIL): `¬∃c,p,r,z₁,z₂,k,i,o,h. Firewall(c) ∧ Policy(p,z₁,z₂) on c ∧ r ∈ p ∧ Accepting(r) ∧ FirstMatch(r,h) ∧ From(c,z₁,i) ∧ To(c,z₂,o) ∧ Meets(k,c,i,o) ∧ HookRefuses(k,h)`: no hook a firewall consults on the traffic of one of its zone pairs (a base chain, an interface binding) drops a packet an explicit permit of that pair accepts. `From(c,z,i)`: an interface i of c in z, or c itself for its local zone. Default actions are `HLD_P1_DEFAULT_DENY`'s.
  - `HLD_P1_DMZ_ISOLATED_FROM_USERS` (FAIL, usf, dzf): `¬∃d,u,i,h,π. Dmz(d) ∧ Pop(u) ∧ Svi(i,dzf,d) ∧ HostIn(src(h),d) ∧ Path_K(π,dzf,i,h) ∧ DeliveredTo(π,u) ∧ AcceptedAll(π)`.
  - `HLD_P1_MGMT_CONTROLLED` (FAIL, management network): for each firewall, management -> own zone has no accept-all default without policy and no accept rule with source any; no production zone enters the management zone by a rule or a default; every device on the management network is a firewall (closed world: no other device has a represented access control).
- `kgfv/rules/hld_user_firewall.py` (requires usf)
  - `HLD_USF_DEFAULT_GATEWAY` (FAIL): `∀vl. PopVlan(vl) → ∃i,a. onVlan(i,vl) ∧ Addr(a,i,usf)`; every pool of that subnet assigns that address; no other L3 device in the subnet.
  - `HLD_USF_INTER_POP_ROUTING` (FAIL): `L3Device(usf)`; `¬∃b,e,x. Pop(b) ∧ HostIn(x,b) ∧ LPM(usf,x,e) ∧ Route(e)` and `¬∃b,x. Pop(b) ∧ HostIn(x,b) ∧ ¬Routed(usf,x)` (every host delivered by a connected route); a policy per population pair; no other L3 device joins two populations.
  - `HLD_USF_INTERNET_GATEWAY` (FAIL, internet edge): `¬∃s,i,h,π. Pop(s) ∧ Svi(i,usf,s) ∧ HostIn(src(h),s) ∧ Internet(dst(h)) ∧ Path_K(π,usf,i,h) ∧ ¬ExitsExternal(π)`.
  - `HLD_USF_QOS` (FAIL): one `activatedOnL2/L3` target is on usf; a target elsewhere is part of the design (HLD Principle 3) and not reported.
  - `HLD_USF_NAT` (FAIL): `∀s. Pop(s) → ∃n,i. SnatCovers(n,s) ∧ natOutboundInterface(n,i) ∧ (DevL3(i,usf) ∨ DevL3(i,dzf))`: translated by the user firewall or at the exit.
- `kgfv/rules/hld_dmz_firewall.py` (requires dzf)
  - `HLD_DZF_DMZ_TERMINATION` (FAIL; INFO when no DMZ subnet): `¬∃d,c. Dmz(d) ∧ DevIn(c,d) ∧ L3Device(c) ∧ c ≠ dzf`; every DMZ interface of dzf is in a zone, and that zone holds no inter-firewall link interface.
  - `HLD_DZF_INTERNET_EDGE` (FAIL, internet edge): `∀r. ExtRoute(r) → ∃c. RouteDev(r,c) ∧ InternetFw(c) ∧ ¬∃c' ≠ c. InternetFw(c')`.
  - `HLD_DZF_INTER_DMZ_ENFORCEMENT` (FAIL): `∀d₁,d₂. Dmz(d₁) ∧ Dmz(d₂) ∧ d₁ ≠ d₂ → ∃z₁,z₂. DmzZone(d₁,z₁) ∧ DmzZone(d₂,z₂) ∧ HasPolicy(z₁,z₂)`.
  - `HLD_DZF_DEDICATED_DMZ_INTERFACE` (FAIL): `∀d. Dmz(d) → ∃!i. IfaceIn(i,dzf,d)`; that interface carries no other subnet and is in at most one zone.
  - `HLD_DZF_INTER_FW_LINK` (FAIL, usf ≠ dzf): an inter-firewall subnet exists; `¬∃s,x,e. Pop(s) ∧ HostIn(x,s) ∧ LPM(dzf,x,e) ∧ ¬(Route(e) ∧ ¬Discard(e) ∧ NHDev(e,usf))` (and every such host is routed); the link's ports are joined by `isWiredTo`.
  - `HLD_DZF_MGMT_INTERFACE` (FAIL, usf, management network): each firewall has a management interface, in a zone, holding no inter-firewall link interface.
  - `HLD_DZF_USER_TO_DMZ_BOTH_FW` (FAIL, usf): for every population subnet u and DMZ subnet d, some user packet is delivered to d; every delivered path crosses usf and dzf; each of them has a policy for the zones crossed; and dzf, the exit, refuses some packet it sees (`∃h,π,k. … ∧ hop k on dzf ∧ HasPolicy(z₁,z₂) ∧ ¬PairAccepts(z₁,z₂,header seen at k)`); usf may only relay. With usf = dzf the clauses read for the one firewall.
  - `HLD_DZF_DMZ_TO_INTERNET_EXPLICIT` (FAIL; INFO when no DMZ or internet zone): `¬∃dz,iz. DmzZone(dz) ∧ InternetZone(iz) ∧ ¬HasPolicy(dz,iz) ∧ dz ≠ iz ∧ zoneDefaultAction(iz) = accept`.
- `kgfv/rules/hld_lan.py`
  - `HLD_LAN_DNS_PRESENT` (FAIL): `∃pool,s,x. managesSubnet(pool,s) ∧ Pop(s) ∧ dhcp_dns_server(pool,x) ∧ InPopulation(x) ∧ Present(x)`, `Present(x)` = an attached address or an ARP entry of a device's table.
  - `HLD_LAN_DHCP_ENABLED` (FAIL): `∀s. Pop(s) ∧ ¬ServerSubnet(s) → ∃pool,svc. managesSubnet(pool,s) ∧ managesPool(svc,pool) ∧ ∃v. runsNetworkService(v,svc)`; the same for a `ServerSubnet` (no pool, and a device that is no firewall has an address in it: a resolver, an application server) is a WARN.
