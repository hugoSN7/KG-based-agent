"""The predicates this compiler consumes, declared rather than inferred.

`CONSUMED_PREDICATES` is the authority `compile._refuse_unconsumed_predicate_edits`
judges MODIFIED edits against: a changed predicate outside this set is vetoed with
its name, instead of being silently neutralised by the render-both-sides
comparison. An ontologically valid edit can pass every write contract and still
compile to nothing — `:routeMetric` is a platform default no projector writes —
and "the graphs differ in nothing this compiler expresses" was the whole visible
symptom.

Membership means: some emitter, reconciler, ownership path, or the diff itself
retrieves the predicate's values from the graph and lets them influence emitted
commands, seat identity, ownership resolution, ordering, or a refusal decision.
Merely appearing in a comment, docstring, or refusal message is not consumption.

Maintenance contract, enforced by tests/test_kg2network_coverage_gaps.py:
the project-namespace part of this set must stay EXACTLY EQUAL to the mechanical
scan of quoted predicate literals (`":name"` / `"^:name"`, lowercase initial) over
this package's non-test source excluding this file. Adding a read means adding the
literal and the declaration together; quoting a predicate name you do not read
(write the prose form in comments/messages instead, as `emitters/firewall.py`'s
"no `:flowDestinationPort` on a rule" does) or reading one you do not declare
fails the conformance test. Entries that are not project-namespace literals
(rdfs:label, read through `RDFS.label`) are exempt from the scan equality and
listed in `CONSUMED_FULL_IRI`.
"""
from __future__ import annotations

#: Project-namespace predicates genuinely read, in Individual.properties key form.
#: Derived 2026-08-31 from a per-file audit with adversarial cross-check; the scan
#: equality below keeps it honest from here on.
CONSUMED_PROJECT_PREDICATES = frozenset({
    ":activatedOnL2",
    ":activatedOnL3",
    ":addr_prefix",
    ":applyTo",
    ":belongsTo",
    ":disc_application",
    ":disc_dscp",
    ":disc_source_prefix",
    ":enforceCircuitCeiling",
    ":enforceClassCeiling",
    ":enforceShapingRate",
    ":factKind",
    ":fwDestinationAddress",
    ":fwDestinationPort",
    ":fwSourceAddress",
    ":fw_action",
    ":fw_flow",
    ":fw_order",
    ":fw_state",
    ":hasMacValue",
    ":hookChain",
    ":hookOrder",
    ":hookTable",
    ":hostedOn",
    ":interfaceAdminStatus",
    # interface_reconcile.py: the MTU seat (interface, subinterface, layer)
    ":interfaceMtu",
    # qos_reconcile.py: the filter band a classifier sits in
    ":disc_filter_preference",
    # dhcp_reconcile.py: pool seat, options, reservations and the derived services
    ":assignsDefaultGateway", ":dhcp_dns_server", ":dhcp_domain_name", ":dhcp_subnet_id",
    ":dhcp_lease_seconds", ":dhcp_domain_search", ":dhcp_range_low", ":dhcp_range_high",
    ":managesPool", ":managesSubnet", ":mappingInPool", ":reservesAddress", ":reservesForMac",
    ":domainResolutionBy", ":runsNetworkService", ":listensOn",
    ":routingAdminStatus",
    # routing_instance_reconcile.py: the instance seat is (device, vrf)
    ":vrfName",
    # vlan_reconcile.py: VLAN membership seat, stated on the L2 port (baseV2), and the
    # port's mode, the seat of its `switchport mode`
    ":accessVlan", ":trunkAllowedVlan", ":vlanNumber", ":interfaceMode",
    ":interfacePartOfZone",
    # address_reconcile.py: an interface's address and the subnet restating it, and
    # context.subnet_value: a subnet's prefix (baseV2)
    ":interfaceAddress", ":interfaceInSubnet", ":subnetPrefix",
    # routing_instance_reconcile.py: the VyOS forwarding leaf, stated on the device
    ":ipForwarding",
    ":l2ManagedBy",
    ":l3ManagedBy",
    ":policyAppliesAt",
    ":policyFromZone",
    ":policyToZone",
    ":policyUsesRuleset",
    ":port_spec",
    ":rateValue",
    ":routeDiscard",
    ":routeNextHop",
    ":routePartOfTable",
    ":routeProtocol",
    ":routeTargetSubnet",
    ":routingConfiguredOn",
    ":ruleInRuleset",
    ":rulesetDefaultAction",
    ":setPriority",
    ":setTransmitRate",
    ":zoneDefaultAction",
    ":zoneOnDevice",
})

#: Consumed predicates read through rdflib constants rather than ":name" literals.
#: rdfs:label carries every native name (interface, ruleset, zone, rate) and its
#: change is the rename path, so a label edit is never an unconsumed edit.
CONSUMED_FULL_IRI = frozenset({
    "http://www.w3.org/2000/01/rdf-schema#label",
})

CONSUMED_PREDICATES = CONSUMED_PROJECT_PREDICATES | CONSUMED_FULL_IRI

#: Unconsumed predicates whose changes are spared the veto because the information
#: they carry is represented through a relation this compiler DOES read — they are
#: derived or duplicated, not operational state of their own. That is the
#: admission bar (review 2026-08-31): a rationale naming the authoritative
#: compiled relation, plus the regression that proves the generator rewrites them
#: as riders of legitimate repairs. Merely making an old test green does not
#: qualify. They still appear by name in apply_graph's zero-command diagnostic,
#: so an agent whose ONLY edit was one of these is told the compiler limit at the
#: boundary that matters.
NEUTRAL_RIDER_PREDICATES = frozenset({
    # RDF layering aliases of one native port leaf: the seat identity is carried
    # by rdfs:label + the managing-OS ownership path, both consumed, so moving
    # the alias link moves no native state. Proven by the removed-alias no-op in
    # test_kg2network_interface_state.py. `:onVlan` is deliberately NOT here:
    # VLAN membership is operational and its emitter does not exist yet (the
    # KNOWN GAP note in emitters/__init__.py), so an :onVlan edit is a named
    # refusal until that emitter lands.
    ":logicallyBoundTo",
    ":boundToL2",
    # `:fromZone` / `:toZone` used to be listed here — rule-level copies of the
    # zone pair, spared the veto because ZonePairPolicy's
    # :policyFromZone/:policyToZone/:policyUsesRuleset carried the same binding.
    # The upstream fix the note called for landed: the ontology retracted both
    # properties from :FirewallRule, so there is no rider left to spare. A rule
    # that still states one is stating a fact the ontology does not define, and
    # registry.py leaves it UNSUPPORTED so the edit is refused by name.
    # `:routeExitInterface` used to be listed here, PROVISIONAL, while it was an
    # open question whether it was derived or normative. It has moved to the
    # mechanism that is actually consulted: registry.py grants it DERIVED on
    # :Route, and compile._exit_interface_restates_next_hop certifies the grant
    # per route. That matters, because THIS SET IS DECLARATIVE ONLY -- nothing
    # outside tests reads it, and role_of() is the runtime authority. Adding a
    # predicate here spares it from nothing.
})

#: Read by the compiler only to VALIDATE a claim, never to emit commands. The
#: zone shortcuts were the first members and left with the ontology property they
#: named. No backend emits an interface on a route (all three spell `<prefix>
#: via <hop>`), so the compiler reads `:routeExitInterface` solely to decide
#: whether its DERIVED grant holds for a given route
#: (compile._exit_interface_restates_next_hop), and never to build a command.
#: `:routeMetric` and `:routePreference` are the same shape one step further out:
#: no projector writes either (the module docstring's original example), and
#: compile._route_metrics_are_device_installed names them only to decide whether
#: the route they sit on is one the device installs from interface state, where
#: the device assigns both values itself. `:onVlan` and `:boundToL2` likewise:
#: compile._vif_restates_its_name reads them only to certify that an interface's
#: VLAN and parent port say what its name says (`eth8.200`); the vif is written as
#: its port's VLAN membership, from `:trunkAllowedVlan`.
#:
#: Declared apart from CONSUMED_PROJECT_PREDICATES so the literal-scan conformance
#: test can insist that every predicate literal in the package is either consumed
#: or a declared validation read, while a check-but-do-not-emit read stays unable
#: to slip into the runtime consumption authority to satisfy that scan.
VALIDATION_ONLY_PREDICATES: frozenset[str] = frozenset({
    ":routeExitInterface", ":routeMetric", ":routePreference", ":onVlan", ":boundToL2",
})
