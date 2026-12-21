"""Per-(class, predicate) support policy for delta-apply compilation.

The static form of the review's receipt rule: a DELTA_APPLY compilation owes
an account of every changed fact, and this registry is what discharges it.

- REPRESENTED: a projector turns the whole value change into device commands.
- DERIVED: the value restates an authoritative compiled relation, and a concrete
  validator certifies that in the given graph.
- METADATA: display/provenance whose change can never leave the device in a
  state neither graph describes, with a class-specific rationale.
- missing entry: UNSUPPORTED -- vetoed by name. When in doubt, leave it out:
  a false permissive silently drops an operational edit; a false refusal is loud.

Derived 2026-08-31 by a per-class code audit with adversarial verification of
the permissive entries (7 overturned to UNSUPPORTED, interface/subnet labels and
:routeTargetSubnet among them -- no rename projector exists). Evidence for every
entry rides in the comments; the conformance scan deliberately excludes this
file, exactly as it excludes consumed.py."""
from __future__ import annotations

REPRESENTED = "represented"
DERIVED = "derived"
METADATA = "metadata"
UNSUPPORTED = "unsupported"

RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"

SUPPORT: dict[str, dict[str, str]] = {
    ":ARPEntry": {
        # fact_kind.py:36-41 canonical 'observed' + diff.py:24,74-75: the whole individual is excluded from comparison b
        ":arp_type": METADATA,
        # fact_kind.py:36-41 canonical 'observed'; an asymmetric flip into 'configuration' is a BoundaryIssue refused lo
        ":factKind": METADATA,
        # observed-class field stored as a literal, not a link (fact_kind.py:17-18); diff.py:74-75 drops the individual 
        ":interface": METADATA,
        # observed learned-state literal (fact_kind.py:36-41); excluded from comparison at diff.py:74-75; no ARP write p
        ":ip_address": METADATA,
        # same observed exclusion (diff.py:74-75); a MAC learned in an ARP cache is device-authored state, no compiled c
        ":mac_address": METADATA,
        # display name of a learned entry; individual is ignored by factKind filter (diff.py:74-75) and listed in plan.i
        RDFS_LABEL: METADATA,
    },
    ":ARPTable": {
        # class-canonical 'observed' (fact_kind.py:36-41); cross-boundary flip loudly refused (diff.py:98-105 -> compile
        ":factKind": METADATA,
        # observed container (fact_kind.py:36-41); membership churn is exactly the legitimate deviation the factKind fil
        ":hasARPEntry": METADATA,
        # display name of a learned table; individual excluded pre-delta by diff.py:74-75; no backend names ARP tables
        RDFS_LABEL: METADATA,
    },
    ":AddressObject": {
        # diff.py:74-75 comparison gate; disposition flip refused loudly (diff.py:96-105 -> compile.py:302-312); corpus 
        ":factKind": METADATA,
        # Reviewer ruling upheld: matcher resolution reads :addr_prefix before the label (context.py:664-668) and every 
        RDFS_LABEL: METADATA,
        # the value a firewall matcher resolves to: context.py:658-674 address_object_value reads :addr_prefix first and
        # emitters/firewall.py renders it into the referring rule's source/destination address leaf. The object has no
        # seat of its own, so the grant is conditional: compile._address_object_referenced certifies that some
        # :FirewallRule still points at it through :fwSourceAddress/:fwDestinationAddress in the after graph. An orphan
        # object's prefix rides no rule and its edit would vanish, so it stays owed by name.
        ":addr_prefix": DERIVED,
        # ontology parthood annotation (ontologyMultiLayers.ttl:163) classifying which subnet the object sits in; no
        # resolver walks it (address_object_value goes through :addr_prefix, then the object's own subnet/address
        # value), so re-linking it changes nothing a rule renders to and can leave no device state behind.
        ":addrBelongsToSubnet": METADATA,
        # baseV2: the subnet a network group's prefix denotes. Not configurable in the
        # ontology -- the generator links a group to the subnet an interface address
        # places on the device -- and no resolver walks it (address_object_value reads
        # :addr_prefix), so it moves when an interface address does and renders nothing.
        ":addrDenotesSubnet": METADATA,
    },
    ":Discriminant": {
        # the u32 match: read via context.py:603-614 and qos_reconcile.py:418-439; a change pulls the referring QoSRule 
        ":disc_source_prefix": REPRESENTED,
        # qos_reconcile.py: the tc band the classifier's filter sits in, read as the
        # filter's native seat; a filter is added into that band when the evidence
        # proves it empty and removed when it proves the band holds exactly it.
        ":disc_filter_preference": REPRESENTED,
        # class-canonical 'configuration' (fact_kind.py:65-76); boundary flips refused loudly (diff.py:98-105, compile.p
        ":factKind": METADATA,
        # classifier native identity is (target, interface, prefix, flowid) (qos_reconcile.py:165-174), never the label;
        RDFS_LABEL: METADATA,
    },
    ":FirewallRule": {
        # diff.py:74-76,98-106 any flip crossing the compared set becomes a BoundaryIssue; compile.py:302-312 refuses it
        ":factKind": METADATA,
        # emitters/firewall.py:240,393-416 _address -> destination address leaf; RuleValue.destination in reconcile muta
        ":fwDestinationAddress": REPRESENTED,
        # emitters/firewall.py:325-352 _port via context.py:625-646 port_object_value -> destination port leaf; RuleValu
        ":fwDestinationPort": REPRESENTED,
        # emitters/firewall.py:239,393-416 _address via context.py:658-674 address_object_value -> source address leaf; 
        ":fwSourceAddress": REPRESENTED,
        # emitters/firewall.py:354-371 _action -> backend.firewall_rule action leaf; firewall_reconcile.py:52-69 RuleVal
        ":fw_action": REPRESENTED,
        # emitters/firewall.py:291-309 _flow_protocol -> protocol leaf ('any' sentinel = no line); RuleValue.protocol dr
        ":fw_flow": REPRESENTED,
        # emitters/firewall.py:272-286 _placement -> RuleSeat.order (firewall_reconcile.py:44-48); slot move = delete-ol
        ":fw_order": REPRESENTED,
        # emitters/firewall.py:373-391 _states -> state leaves; MULTI_VALUED clear-before-set firewall.py:167-194 so nar
        ":fw_state": REPRESENTED,
        # emitters/firewall.py:244-270 _placement -> RuleSeat.ruleset (native seat half); ruleset move = seat move via f
        ":ruleInRuleset": REPRESENTED,
        # rule seat is (target, ruleset, order) firewall_reconcile.py:44-48; no path reads a rule's own label (only rule
        RDFS_LABEL: METADATA,
    },
    ":FirewallRuleset": {
        # diff.py:74-76,98-106 flip -> BoundaryIssue; compile.py:302-312 loud refusal; no config leaf carries the marker
        ":factKind": METADATA,
        # firewall_reconcile.py:329-338 projected into RulesetRecord.default_action; _ruleset_mutation 644-657 emits set
        ":rulesetDefaultAction": REPRESENTED,
        # label IS the native ruleset name: firewall_reconcile.py:208-217 _ruleset_name -> RulesetSeat.name; rename = pa
        RDFS_LABEL: REPRESENTED,
    },
    ":ForwardingL2": {
        # fact_kind.py:65-76 class-canonical 'configuration'; a flip away is loudly boundary-refused (diff.py:98-105 -> 
        ":factKind": METADATA,
        # emitters/__init__.py:57-68: process markers are hardcoded by every parser and map to no command on any platfor
        RDFS_LABEL: METADATA,
    },
    ":HookPolicy": {
        # diff.py:74-76,98-106 flip -> BoundaryIssue; compile.py:302-312 loud refusal; marker maps to no device leaf
        ":factKind": METADATA,
        # application_reconcile.py:448 -> VyOSHookSeat.chain / SRLinuxHookSeat.direction (657,678); seat change -> _tran
        ":hookChain": REPRESENTED,
        # application_reconcile.py:450-458 -> VyOSHookSeat.order; rankless hook selects the base-chain form (643-649) vi
        ":hookOrder": REPRESENTED,
        # application_reconcile.py:449,466-470 (VyOS table, label fallback when absent), 478 (SRL family default ipv4) -
        ":hookTable": REPRESENTED,
        # application_reconcile.py:397-427 _attachment -> target device + SRL interface (446,492, SRLinuxHookSeat.interf
        ":policyAppliesAt": REPRESENTED,
        # application_reconcile.py:543-573 _resolve_ruleset -> VyOSHookValue.ruleset (658) / SRL filter name (664-678) /
        ":policyUsesRuleset": REPRESENTED,
        # load-bearing where it matters and projected there: legacy table fallback _legacy_vyos_table application_reconc
        RDFS_LABEL: REPRESENTED,
    },
    ":L1Interface": {
        # native seat identity: the admin and zone-membership reconcilers key
        # seats on the interface name and MOVE the seat on rename
        # (tests/test_kg2network_zone.py::test_member_rename_moves_the_seat) --
        # the verify pass's 'no rename projector' refutation missed them
        RDFS_LABEL: REPRESENTED,
        # generator fact_kind.py:76 canonical 'configuration'; a disposition flip is a diff boundary issue (diff.py:98-1
        ":factKind": METADATA,
        # interface_reconcile.py:492-525,535-555: admin transitions become NativeMutation forward=backend.interface_admi
        ":interfaceAdminStatus": REPRESENTED,
        # interface_reconcile.py (MtuSeat, _reduce_mtu, planned_mtu): evidence-gated MTU transition of the
        # layer the class names -> backend.interface_mtu; an L2 MTU on SR Linux and a cleared Linux MTU refuse
        ":interfaceMtu": REPRESENTED,
        # absent from matrix for L1 but the projection reads PART_OF_ZONE for all three interface classes (interface_rec
        ":interfacePartOfZone": REPRESENTED,
    },
    ":L2Interface": {
        # device moves are represented: the modified path renders both sides,
        # the membership/admin seats move with the owner, and the old device's
        # removal is replayed (tests/test_kg2network_move.py, both directions)
        ":l2ManagedBy": REPRESENTED,
        # native seat identity: the admin and zone-membership reconcilers key
        # seats on the interface name and MOVE the seat on rename
        # (tests/test_kg2network_zone.py::test_member_rename_moves_the_seat) --
        # the verify pass's 'no rename projector' refutation missed them
        RDFS_LABEL: REPRESENTED,
        # fact_kind.py:76 canonical 'configuration'; disposition flip -> boundary refusal (diff.py:98-105, compile.py:30
        ":factKind": METADATA,
        # interface_reconcile.py:492-525,535-555: admin transition -> backend.interface_admin_state (backends/base.py:68
        ":interfaceAdminStatus": REPRESENTED,
        # interface_reconcile.py (MtuSeat, _reduce_mtu, planned_mtu): evidence-gated MTU transition of the
        # layer the class names -> backend.interface_mtu; an L2 MTU on SR Linux and a cleared Linux MTU refuse
        ":interfaceMtu": REPRESENTED,
        # absent from matrix for L2 but identical code path: interface_reconcile.py:203-205 projects MembershipSeat for 
        ":interfacePartOfZone": REPRESENTED,
        # baseV2: VLAN membership is a fact of the port (the base ontology stated it
        # on the VLAN individual). vlan_reconcile.py projects the untagged (access) and the
        # tagged (trunk) members of each port and judges each move on live evidence.
        ":accessVlan": REPRESENTED,
        ":trunkAllowedVlan": REPRESENTED,
        # vlan_reconcile.py (_reconcile_mode): an "access"/"trunk" change judged on the
        # live mode -> backend.port_mode (EOS `switchport mode`); on VyOS the mode restates
        # the port's vifs and is certified against them with nothing to write; a platform
        # whose backend writes no mode (SR Linux) refuses it there by name.
        ":interfaceMode": REPRESENTED,
    },
    ":L3Interface": {
        # device moves are represented: the modified path renders both sides,
        # the membership/admin seats move with the owner, and the old device's
        # removal is replayed (tests/test_kg2network_move.py, both directions)
        ":l3ManagedBy": REPRESENTED,
        # native seat identity: the admin and zone-membership reconcilers key
        # seats on the interface name and MOVE the seat on rename
        # (tests/test_kg2network_zone.py::test_member_rename_moves_the_seat) --
        # the verify pass's 'no rename projector' refutation missed them
        RDFS_LABEL: REPRESENTED,
        # fact_kind.py:76 canonical 'configuration'; disposition flip -> boundary refusal (diff.py:98-105 -> compile.py:
        ":factKind": METADATA,
        # interface_reconcile.py:492-525,535-555: evidence-gated binary transition -> backend.interface_admin_state (bac
        ":interfaceAdminStatus": REPRESENTED,
        # interface_reconcile.py (MtuSeat, _reduce_mtu, planned_mtu): evidence-gated MTU transition of the
        # layer the class names -> backend.interface_mtu; an L2 MTU on SR Linux and a cleared Linux MTU refuse
        ":interfaceMtu": REPRESENTED,
        # interface_reconcile.py:203-205 (MembershipSeat projection), 432-484 (evidence-gated additions/removals), 561-5
        ":interfacePartOfZone": REPRESENTED,
        # baseV2: the address the interface holds, `a.b.c.d/len`. address_reconcile.py
        # projects every stated value onto a native member (device, interface,
        # subinterface, cidr) and judges each install, release and prefix change on
        # live evidence.
        ":interfaceAddress": REPRESENTED,
        # The subnet the address sits in: not configurable in the ontology, its prefix
        # restates the address's network. compile._subnet_restates_address certifies
        # that on the after graph; a subnet no stated address sits in stays owed.
        ":interfaceInSubnet": DERIVED,
        # The VLAN a vif carries and the port it sits on: not configurable, the name
        # states both (`eth8.200` is VLAN 200 on eth8; VyOS has no other spelling of a
        # vif). The vif itself is its port's VLAN membership (vlan_reconcile.py), its
        # address and zone the address and interface reconcilers'.
        # compile._vif_restates_its_name certifies them on the after graph: the VLAN's
        # number is the vif's, the L2 interface is the parent port's on the same device
        # (a port's own L3 side names that port). Anything else stays owed.
        ":onVlan": DERIVED,
        ":boundToL2": DERIVED,
    },
    ":MACAddress": {
        # class-canonical 'configuration' (fact_kind.py:65-76); any flip away moves the subject out of comparison and is
        ":factKind": METADATA,
        # structural class (emitters/__init__.py:42); no seat, rename path, or ownership walk keys on a MACAddress label
        RDFS_LABEL: METADATA,
    },
    ":MACTable": {
        # class-canonical 'observed' (fact_kind.py:36-41); asymmetric flips are boundary-refused loudly (diff.py:98-105,
        ":factKind": METADATA,
        # observed container (fact_kind.py:36-41), dropped from comparison at diff.py:74-75; a MAC table depends on traf
        ":hasMACEntry": METADATA,
        # display name; observed individual never enters delta.changes (diff.py:74-75); emitters/__init__.py:72 declares
        RDFS_LABEL: METADATA,
    },
    ":MACTableEntry": {
        # class-canonical 'observed' (fact_kind.py:36-41); flip to a compared kind is a loud BoundaryIssue refusal (diff
        ":factKind": METADATA,
        # observed learned-state literal (fact_kind.py:17-18,36-41); whole individual excluded at diff.py:74-75; no back
        ":interface_l2": METADATA,
        # learned dataplane fact; diff.py:74-75 drops the individual by factKind before any emitter or veto runs; device
        ":mac_address": METADATA,
        # learned-entry field on an observed-class individual (fact_kind.py:36-41); excluded from comparison (diff.py:74
        ":vlan": METADATA,
        # absent from the 20-graph sample (matrix has no label for this class); if present it is a display string on an 
        RDFS_LABEL: METADATA,
    },
    ":NATAction": {
        # same class-independent boundary mechanism: diff.py:74-76,98-106 -> compile.py:302-312 loud refusal on flips; n
        ":factKind": METADATA,
    },
    ":NATRule": {
        # class-independent mechanism: any disposition flip -> BoundaryIssue diff.py:74-76,98-106 -> loud refusal compil
        ":factKind": METADATA,
    },
    ":NetworkOS": {
        # canonical 'deployment-default' (fact_kind.py:51-53); a flip to 'configuration' is a disposition boundary issue
        ":factKind": METADATA,
        # read nowhere: no ownership path reaches :NetworkOS (context.py:26-75) and label lookups are class-filtered to 
        RDFS_LABEL: METADATA,
    },
    ":NetworkProcess": {
        # fact_kind.py:76 canonical 'configuration' (corpus confirms); disposition flip -> boundary refusal (diff.py:98-
        ":factKind": METADATA,
        # process markers map to no command on any platform — parsers hardcode process lists (emitters/__init__.py:57-67
        RDFS_LABEL: METADATA,
    },
    ":PhysicalChassis": {
        # fact_kind.py:76 canonical 'configuration' (corpus: instances_L1.ttl PhysicalChassis_leaf1); disposition flip -
        ":factKind": METADATA,
    },
    ":PortObject": {
        # diff.py:74-76,98-106 flip -> BoundaryIssue; compile.py:302-312 loud refusal; marker maps to no device leaf
        ":factKind": METADATA,
        # context.py:625-646 port_object_value (0-65535 sentinel -> no port line) consumed by FirewallRuleEmitter._port 
        ":port_spec": REPRESENTED,
        # context.py:637-643 deliberately bypasses the label ('display name, may be any'); resolution is :port_spec only
        RDFS_LABEL: METADATA,
    },
    ":Priority": {
        # class-canonical 'configuration' (fact_kind.py:65-76); flips loudly refused at the boundary (diff.py:98-105, co
        ":factKind": METADATA,
        # :Priority has no value property, its rdfs:label IS the prio value: qos_reconcile.py:341-347 via _referenced_te
        RDFS_LABEL: REPRESENTED,
    },
    ":QoSProtocol": {
        # would be class-canonical 'configuration' (fact_kind.py:65-76, not in OBSERVED/DEPLOYMENT sets); boundary flips
        ":factKind": METADATA,
        # emitters/__init__.py:52-54: declared by the ontology but emitted by no generator, listed structural so its fir
        RDFS_LABEL: METADATA,
    },
    ":QoSRule": {
        # qos_reconcile.py:369-399 _attachment resolves the shaped interface (seat component + device); an attachment ch
        ":activatedOnL2": REPRESENTED,
        # same path as :activatedOnL2 -- qos_reconcile.py:369-399, seat move mutations :860-880; emitters/qos.py:321-336
        ":activatedOnL3": REPRESENTED,
        # classifier travels with the class: prefix read through the referenced Discriminant (qos_reconcile.py:402-439);
        ":applyTo": REPRESENTED,
        # root ceil: qos_reconcile.py:462-472 -> RootValue.ceiling, rendered in _root_mutation (:645-652) as the HTB roo
        ":enforceCircuitCeiling": REPRESENTED,
        # leaf ceil: qos_reconcile.py:456-461 (ceiling = class_ceiling or circuit, guarantee validated against it) -> ba
        ":enforceClassCeiling": REPRESENTED,
        # circuit rate: leaf ceil fallback when no class ceiling (qos_reconcile.py:453-458; emitters/qos.py:274-277) AND
        ":enforceShapingRate": REPRESENTED,
        # class-canonical 'configuration' (fact_kind.py:65-76); a flip away is a loud boundary refusal (diff.py:98-105 -
        ":factKind": METADATA,
        # HTB class prio: qos_reconcile.py:341-347 _priority_value -> QoSValue.priority -> backend.qos_class prio (backe
        ":setPriority": REPRESENTED,
        # the guaranteed rate: qos_reconcile.py:450-452 -> QoSValue.rate rendered by backend.qos_class 'tc class replace
        ":setTransmitRate": REPRESENTED,
        # label IS the tc classid, the native seat identity: qos_reconcile.py:350-366 _classid reads rdfs:label into QoS
        RDFS_LABEL: REPRESENTED,
    },
    ":Route": {
        # diff.py:74-75 uses it only to gate comparison; a disposition flip becomes a BoundaryIssue (diff.py:96-105) ref
        ":factKind": METADATA,
        # route_reconcile.py:222-232 parses into RouteValue.discard (invalid lexical refused loudly); disposition flips 
        ":routeDiscard": REPRESENTED,
        # route_reconcile.py:234-249 resolves every hop via _hop_address (emitters/route.py:59-76) into RouteValue.next_
        ":routeNextHop": REPRESENTED,
        # compile.py _exit_interface_restates_next_hop certifies it: the interface a route leaves through is what the dev
        # resolves the next-hop to, and the emitted command carries that next-hop ('ip route replace X via Y'), so the s
        # DERIVED, not spared blindly — a route stating an interface and NO next-hop is the interface-scoped form, whic
        ":routeExitInterface": DERIVED,
        # the device installs connected/local/host routes from its own interface state and assigns their metric and
        # preference itself; the generator restates both on every such route, so refusing them vetoed the interface
        # repair they ride beside. No projector writes either value (consumed.py), so the grant is certified per route:
        # compile._route_metrics_are_device_installed holds only for INTERFACE_DERIVED_PROTOCOLS. A static, dhcp or bgp
        # route authoring a metric is claiming something no emitted command carries and stays owed by name.
        ":routeMetric": DERIVED,
        ":routePreference": DERIVED,
        # route_reconcile.py:189-197 — only protocol=static projects a native seat, so static->non-static removes the se
        ":routeProtocol": REPRESENTED,
        # Reviewer ruling upheld: route projection never reads the label (RouteRecord/RouteSeat, route_reconcile.py:26-2
        RDFS_LABEL: METADATA,
    },
    ":Routing_Table": {
        # diff.py:74-75 comparison gate only; disposition flip refused loudly as BoundaryIssue (diff.py:96-105 -> compil
        ":factKind": METADATA,
        # context.py OWNERSHIP_PATHS: the chain (routePartOfTable, routingConfiguredOn) resolves every contained
        # route's seat, and the bare (routingConfiguredOn,) hop beside it resolves the TABLE's own seat, which is
        # what routing_instance_reconcile addresses. Both are ownership reads; neither renders a command of its own.
        ":routingConfiguredOn": REPRESENTED,
        # routing_instance_reconcile.py: the instance's own admin-state, judged on live
        # evidence; SR Linux network-instance admin-state, VyOS system ip disable-forwarding.
        ":routingAdminStatus": REPRESENTED,
        # No backend names tables/VRFs (backends/base.py:26-37; RouteSeat carries no table, route_reconcile.py:26-29); t
        RDFS_LABEL: METADATA,
    },
    ":DHCPPool": {
        # dhcp_reconcile.py: the pool seat is (device, label, subnet); every written
        # option below is a leaf of that VyOS subnet node.
        #
        # The subnet link is half of that seat, so moving it is a seat MOVE the
        # reconciler renders whole: the old subnet node is deleted (restored from
        # the device's complete leaves) and the new one is built from the graph,
        # each with its own rollback. The seat-input declaration below discharges
        # presence on an added or removed pool only; the value change on a
        # surviving pool is this grant.
        ":managesSubnet": REPRESENTED,
        ":assignsDefaultGateway": REPRESENTED,
        ":dhcp_dns_server": REPRESENTED,
        ":dhcp_domain_name": REPRESENTED,
        ":dhcp_subnet_id": REPRESENTED,
        ":dhcp_lease_seconds": REPRESENTED,
        ":dhcp_domain_search": REPRESENTED,
        # No range is written: the lab reserves, and a range would be a second
        # allocation model the reconciler does not model. Refused by name.
        ":dhcp_range_low": UNSUPPORTED,
        ":dhcp_range_high": UNSUPPORTED,
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":DHCPStaticMapping": {
        # dhcp_reconcile.py: one static-mapping child of the pool's subnet node.
        ":reservesAddress": REPRESENTED,
        ":reservesForMac": REPRESENTED,
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":DHCPService": {
        # dhcp_reconcile.py claims the service as a consequence of its pools; the
        # generator derives both links from the pool rows and nothing writes them.
        #
        # :managesPool is NOT provenance: ("^:managesPool", "^:runsNetworkService")
        # is the ownership path that names a pool's device (context.py), so cutting
        # the link moves the pool's seat. It restates the pool's own compiled
        # binding only while the pool it moved is itself in the delta, which is
        # exactly when reconcile_dhcp visits that pool's seats; the validator
        # compile._managed_pools_ride_their_own_change certifies it per change, and
        # a link moved under an untouched pool stays owed by name.
        ":managesPool": DERIVED,
        ":domainResolutionBy": METADATA,
        # dhcp_reconcile writes them: `set/delete service dhcp-server
        # listen-address <ip>`, against a fresh read, and only for an address the
        # graph places on an interface of that same device -- VyOS rejects the whole
        # dhcp-server subtree for any other, taking the pool repairs batched with it
        # (measured on the lab). :NetworkService must carry the same grant: role_of
        # fails a disagreement closed and the generator types a service with both.
        ":listensOn": REPRESENTED,
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":NetworkService": {
        # The generator types every service with this class beside its own; the
        # grants below are the union of what :DHCPService and :DNSService carry,
        # so a multi-typed service individual agrees with itself -- role_of()
        # fails a disagreement closed, so :managesPool has to be DERIVED on both.
        ":managesPool": DERIVED,
        ":domainResolutionBy": METADATA,
        # In step with :DHCPService above; role_of fails a disagreement closed.
        ":listensOn": REPRESENTED,
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":MACAddress": {
        # A reservation's MAC: the value is the individual's key and travels in the
        # static-mapping command; nothing is written on the MAC itself.
        ":hasMacValue": METADATA,
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":DNSService": {
        # A resolver the pools name; dhcp_reconcile.py claims it beside the pool
        # whose option names it, and it carries nothing of its own.
        ":factKind": METADATA,
        RDFS_LABEL: METADATA,
    },
    ":SecurityZone": {
        # diff.py:74-76,98-106 flip -> BoundaryIssue; compile.py:302-312 loud refusal; application_reconcile.py:371-374 
        ":factKind": METADATA,
        # emitters/zone.py:38-78 emits zone_default_action / delete_zone_default_action (set, change, removal all render
        ":zoneDefaultAction": REPRESENTED,
        # zone label is native seat identity everywhere consumed: MembershipSeat.zone via interface_reconcile.py:171-180
        # NOT represented: a same-IRI zone rename renders forward and rollback
        # as the same command on the NEW name -- it neither vacates the old
        # zone nor can undo itself (review probe 2026-08-31). UNSUPPORTED
        # until a whole-seat rename receipt exists.
    },
    ":ShapingRate": {
        # class-canonical 'configuration' (fact_kind.py:65-76); boundary flips refused loudly (diff.py:98-105, compile.p
        ":factKind": METADATA,
        # authoritative circuit/ceiling value: qos_reconcile.py:313-323 reads :rateValue off the referenced ShapingRate;
        # DERIVED: honored only when a QoSRule in the after graph actually
        # references this rate node -- an orphan value object's edit rides
        # nothing and must refuse (review probe 2026-08-31)
        ":rateValue": DERIVED,
        # legacy value carrier: when the individual states no :rateValue, the label IS the rate (qos_reconcile.py:324 _o
        RDFS_LABEL: REPRESENTED,
    },
    ":Subnet": {
        # baseV2: the prefix (context.subnet_value reads it first). The diff's referrer
        # closure re-renders every route naming the subnet and the address reconciler
        # re-projects every interface in it, so a changed prefix compiles through them.
        ":subnetPrefix": REPRESENTED,
        # the label is the prefix's fallback for a subnet stating none: the same
        # closure re-renders what names it (diff.py closure comment)
        RDFS_LABEL: REPRESENTED,
        # diff.py:74-75 comparison gate; disposition flip refused loudly (diff.py:96-105 -> compile.py:302-312); corpus 
        ":factKind": METADATA,
    },
    ":TrafficFiltering": {
        # fact_kind.py:65-76 class-canonical 'configuration'; flip refused loudly via diff.py:98-105 -> compile.py:306-3
        ":factKind": METADATA,
        # emitters/__init__.py:68: process/service marker, structural expected-silent; no backend command names it, filt
        RDFS_LABEL: METADATA,
    },
    ":TransmitRate": {
        # class-canonical 'configuration' (fact_kind.py:65-76); boundary flips refused loudly (diff.py:98-105, compile.p
        ":factKind": METADATA,
        # the guarantee value behind :setTransmitRate: qos_reconcile.py:313-323 (:rateValue read on the TRANSMIT_RATE_CL
        # DERIVED: honored only when a QoSRule in the after graph actually
        # references this rate node -- an orphan value object's edit rides
        # nothing and must refuse (review probe 2026-08-31)
        ":rateValue": DERIVED,
        # same legacy-value-carrier semantics as ShapingRate: _one_label fallback when no :rateValue (qos_reconcile.py:3
        RDFS_LABEL: REPRESENTED,
    },
    ":VLANid": {
        # fact_kind.py:76 canonical 'configuration'; flips are boundary-refused (diff.py, compile.py)
        ":factKind": METADATA,
        # vlan_reconcile.py: the VLAN number is the seat key (subinterface index,
        # mac-vrf name vlan<n>, vif id); a renumbering refuses as a lifecycle change
        ":vlanNumber": REPRESENTED,
        # read only as a numeric fallback for :vlanNumber; presentation otherwise
        RDFS_LABEL: METADATA,
    },
    ":Device": {
        # canonical 'configuration' (an end host's 'inventory'); a disposition flip is a
        # diff boundary issue (diff.py, compile.py) refused loudly
        ":factKind": METADATA,
        # routing_instance_reconcile.py: VyOS `system ip disable-forwarding`, the same
        # native leaf as the default table's :routingAdminStatus; both facts must agree.
        # Forwarding on a Linux host is a sysctl no backend writes: refused there.
        ":ipForwarding": REPRESENTED,
    },
    ":ZonePairPolicy": {
        # diff.py:74-76,98-106 flip -> BoundaryIssue; compile.py:302-312 loud refusal; application_reconcile.py:1111-111
        ":factKind": METADATA,
        # application_reconcile.py:499-500 _canonical_options -> VyOSZonePairSeat.from_zone (100-107,634); seat change -
        ":policyFromZone": REPRESENTED,
        # application_reconcile.py:501-502 -> VyOSZonePairSeat.to_zone (634); same seat-transition machinery as :policyF
        ":policyToZone": REPRESENTED,
        # application_reconcile.py:543-573 _resolve_ruleset -> VyOSZonePairValue.ruleset (635); value change -> in-place
        ":policyUsesRuleset": REPRESENTED,
        # the pair's own label is never read (only zone/ruleset labels resolve: application_reconcile.py:271,291); nativ
        RDFS_LABEL: METADATA,
    },
}

# :AddressGroup and :NetworkGroup are AddressObject subkinds (ontologyMultiLayers.ttl:489-490)
# and a matcher resolves them through the same :addr_prefix read. role_of() demands that every
# project class on a subject agree, so a node typed both :AddressObject and :AddressGroup
# would fail closed to UNSUPPORTED unless the subkinds carry the very same grants; sharing
# the one dict is what keeps them from drifting apart.
# Copies, not aliases: an in-place edit of one class's table must not move the
# others; role_of compares the tables by value, so equal copies still agree.
SUPPORT[":AddressGroup"] = dict(SUPPORT[":AddressObject"])
SUPPORT[":NetworkGroup"] = dict(SUPPORT[":AddressObject"])


#: Facts a class's projector CONSUMES to construct (or delete) its native seat.
#: They discharge presence on ADDED/REMOVED individuals of exactly that class --
#: a route's table and target shape the seat itself -- while a standalone VALUE
#: change on a surviving individual stays registry-judged (and is UNSUPPORTED for
#: most of these). Class-scoped on review evidence: the same fact name on the
#: wrong class (:rateValue on a Priority, :hostedOn on a Device) is an
#: authored claim nothing consumes, and must refuse.
SEAT_INPUTS: dict[str, frozenset[str]] = {
    # ownership names WHICH device the seat lives on -- consumed by the
    # OWNERSHIP_PATHS resolver for classes a projector owns; the same fact
    # on a projectorless class (:hostedOn on a Device) still refuses
    ":Route": frozenset({":routePartOfTable", ":routeTargetSubnet",
                         ":l3ManagedBy"}),
    ":Routing_Table": frozenset({":vrfName"}),
    # dhcp_reconcile: the pool seat is its label and subnet; a reservation's is its
    # pool and host label
    ":DHCPPool": frozenset({":managesSubnet", RDFS_LABEL}),
    ":DHCPStaticMapping": frozenset({":mappingInPool", RDFS_LABEL}),
    ":L1Interface": frozenset({":belongsTo"}),
    # the label IS the zone seat identity (set firewall zone <label> ...):
    # creation and deletion consume it, while a same-IRI RENAME stays
    # unsupported above until a whole-seat rename receipt exists
    ":SecurityZone": frozenset({":zoneOnDevice", RDFS_LABEL}),
    ":Discriminant": frozenset({":disc_application", ":disc_dscp", ":disc_filter_preference"}),
    # the number IS the membership seat identity (vlan<n>, subinterface <n>, vif <n>)
    ":VLANid": frozenset({":vlanNumber"}),
    # the spec IS the port object's identity ("80", "0-65535"): PortObject_{spec}
    ":PortObject": frozenset({":port_spec"}),
}


def seat_input(classes, predicate: str) -> bool:
    return any(predicate in SEAT_INPUTS.get(cls, frozenset()) for cls in classes)


#: Classes whose projector deletes the WHOLE native seat on removal, so the
#: seat's unread source fields die with it and a REMOVED individual owes no
#: per-fact account. SecurityZone is deliberately absent (only its
#: default-action leaf is deleted) and so is VLANid (only membership has a seat;
#: vlan_reconcile.py lets the shared node go only once no port carries it, on
#: platforms that declare their own VLANs, and refuses its deletion by name elsewhere).
REMOVAL_COMPLETE = frozenset({
    ":Route", ":FirewallRule", ":FirewallRuleset", ":ZonePairPolicy",
    ":HookPolicy", ":QoSRule",
    # dhcp_reconcile deletes the whole subnet node (or the shared network) and
    # restores it from the device's complete leaves; a resolver service is a
    # derived individual with no leaf of its own.
    ":DHCPPool", ":DHCPStaticMapping", ":DNSService", ":MACAddress",
    # qos_reconcile deletes a classifier's whole filter band, which is every fact
    # the Discriminant carries; a band the graph does not name is refused there.
    ":Discriminant",
})


def role_of(classes, predicate: str) -> str:
    """Most permissive grant across the subject's project classes.

    All of the subject's project classes must AGREE on the grant; disagreement
    (a multi-typed node borrowing one class's permissive role while another
    class refuses it) fails closed to UNSUPPORTED."""
    project = [cls for cls in classes if cls.startswith(":")]
    roles = {SUPPORT.get(cls, {}).get(predicate, UNSUPPORTED) for cls in project}
    if len(roles) == 1:
        return roles.pop()
    # Incompatible grants across a multi-typed subject fail closed: a node typed
    # both Route and Priority must not borrow Priority's label grant when no
    # Priority projector owns it (review probe 2026-08-31).
    return UNSUPPORTED
