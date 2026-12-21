"""Gaps the audit found in what the compiler covers, rather than in what it damages.

These do not corrupt a device. They compile a repair the graph fully supports into
nothing, refuse one it could express, or spell a command the shipped states spell
differently. Grouped separately from the damage regressions for that reason.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_admin_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import (  # noqa: E402
    fixture_route_evidence,
)

LABS = Path(__file__).resolve().parents[5] / "benchmarks" / "testbeds" / "containerlab"

HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_{dev} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{dev}"@en ; :factKind "configuration" .
:OS_{dev} a :Device, owl:NamedIndividual ;
    rdfs:label "{dev}_os"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{dev} .
:RoutingTable_{dev}_d a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default"@en ; :factKind "configuration" ;
    :routingConfiguredOn :OS_{dev} .
:Subnet_S a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.0.0.0/16"@en ; :factKind "configuration" .
"""

#: The templates below name next hops symbolically (``:IP_a``); baseV2 states a
#: next hop as a literal on the route, so ``_plan`` resolves each token to one.
HOPS = {"a": "10.255.0.2", "b": "10.255.0.6"}


def _literal_hops(ttl: str) -> str:
    return re.sub(r":IP_([ab])\b", lambda found: f'"{HOPS[found.group(1)]}"', ttl)

LEG = """
:Route_{dev}_d_S_{tag} a :Route, owl:NamedIndividual ;
    rdfs:label "r{tag}"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "static" ;
    :routeNextHop :IP_{tag} .
"""


def _plan(before_ttl: str, after_ttl: str, kinds: dict):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(_literal_hops(before_ttl), encoding="utf-8")
        (base / "a.ttl").write_text(_literal_hops(after_ttl), encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        old_ctx = GraphContext(before, kinds=kinds)
        new_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), old_ctx, new_ctx,
            admin_evidence=fixture_admin_evidence(old_ctx, new_ctx),
            firewall_evidence=fixture_firewall_evidence(old_ctx, new_ctx),
            route_evidence=fixture_route_evidence(old_ctx, new_ctx))


def _lines(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return [line for change in plan.to_ani()["changes"] for line in change["commands"]]


def test_srlinux_ecmp_is_one_group_with_every_leg() -> None:
    """Two :Route individuals to one destination are one group, not two.

    A group named after a single hop and defined once per leg ends with the route
    pointing at whichever leg rendered last, and the other paths are gone.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    one = base + LEG.format(dev=dev, tag="b")
    both = base + LEG.format(dev=dev, tag="a") + LEG.format(dev=dev, tag="b")
    commands = _lines(_plan(one, both, {dev: "nokia_srlinux"}))
    groups = {line.split("group ")[1].split()[0] for line in commands
              if line.startswith("set ") and "next-hop-groups group" in line}
    assert len(groups) == 1, f"every leg must share one group: {commands}"
    assert sum("nexthop" in line for line in commands) == 2, commands
    route = [line for line in commands if "static-routes route" in line]
    assert len(route) == 1 and groups.pop() in route[0], commands
    print("  srlinux ecmp: one group, both legs, one route line")


def test_linux_subinterface_keeps_its_index() -> None:
    """Addressing used to drop the index and configure the trunk instead."""
    linux = backend_for("linux")
    assert linux.interface_address(interface="eth1", address="10.0.0.1/24",
                                   subinterface="10") == \
        "ip address replace 10.0.0.1/24 dev eth1.10"
    assert linux.interface_admin_state(interface="eth1", subinterface="10",
                                       enabled=True) == "ip link set eth1.10 up"
    print("  linux subinterface: index kept on both admin state and addressing")


def test_linux_interface_spelling_matches_the_shipped_states() -> None:
    state = json.loads((LABS / "sme01-qos" / "states" / "healthy.json").read_text())
    shipped = {entry["command"] for entry in state["commands"]
               if entry["command"].startswith("ip link set")}
    assert shipped, "the shipped state stopped carrying interface lines"
    assert not any(line.startswith("ip link set dev ") for line in shipped), shipped
    linux = backend_for("linux")
    rendered = linux.interface_admin_state(interface="eth1", subinterface=None,
                                           enabled=True)
    assert rendered == "ip link set eth1 up", rendered
    print(f"  linux spelling: matches the {len(shipped)} shipped interface lines")


def test_subnet_nothing_references_is_not_a_veto() -> None:
    """A subnet arrives as an individual no interface or route names.

    The base ontology's case was an address individual nothing was attached to;
    baseV2 states addresses as literals on their interface, so the free-standing
    individual an agent can mint beside a repair is a subnet.
    """
    dev = "wan1"
    base = HEADER.format(dev=dev)
    after = base + """
:Subnet_mgmt a :Subnet, owl:NamedIndividual ;
    rdfs:label "172.26.0.0/24"@en ; :factKind "configuration" ;
    :subnetPrefix "172.26.0.0/24" .
""" + LEG.format(dev=dev, tag="a")
    plan = _plan(base, after, {dev: "linux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert not any("172.26." in line for line in _lines(plan)), _lines(plan)
    assert any("ip route replace" in line for line in _lines(plan)), _lines(plan)
    print("  unreferenced subnet: ignored, the route beside it still compiles")


def test_next_hop_label_that_is_not_an_address_is_refused() -> None:
    dev = "wan1"
    base = HEADER.format(dev=dev)
    leg = LEG.format(dev=dev, tag="a").replace(":IP_a", '"the uplink"')
    plan = _plan(base, base + leg, {dev: "linux"})
    assert plan.unrepresentable, "a label that is not an address must not become a via"
    assert "not an IPv4 address" in plan.unrepresentable[0].why, plan.unrepresentable[0].why
    print("  next hop label: refused instead of interpolated")


if __name__ == "__main__":
    test_srlinux_ecmp_is_one_group_with_every_leg()
    test_linux_subinterface_keeps_its_index()
    test_linux_interface_spelling_matches_the_shipped_states()
    test_subnet_nothing_references_is_not_a_veto()
    test_next_hop_label_that_is_not_an_address_is_refused()
    print("\ncoverage gaps: every check passed")


# --------------------------------------------------------------------------- #
# Unconsumed predicate edits (campaign 20260830 report §4: fromZone/toZone, the
# two the ontology has since retracted from :FirewallRule outright).

EDIT_LEG = """
:Route_{dev}_d_S_x a :Route, owl:NamedIndividual ;
    rdfs:label "rx"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "static" ;
    :routeMetric "{metric}" ;
    :routeNextHop :IP_{tag} .
"""


def test_consumed_declaration_matches_the_mechanical_scan() -> None:
    """Drift tripwire with explicit categories; the audited declaration rules.

    Every standalone predicate-shaped string constant in the package's non-test
    source must be either a declared consumed read or a declared validation-only
    read, and every declared name must appear in source. The scan is a lint, not
    proof of consumption — the per-file audit behind consumed.py is — but a new
    literal or a new declaration cannot land without the other side moving too.
    """
    import ast as ast_module
    import re

    from sut.KG_sparql_full.graph_management.kg2network.consumed import (CONSUMED_FULL_IRI,
                                     CONSUMED_PROJECT_PREDICATES,
                                     NEUTRAL_RIDER_PREDICATES,
                                     VALIDATION_ONLY_PREDICATES)

    package = Path(__file__).resolve().parents[1]
    scanned: set[str] = set()
    for path in package.rglob("*.py"):
        if ("tests" in path.parts or path.name == "consumed.py"
                or path.name == "registry.py"):
            continue
        for node in ast_module.walk(ast_module.parse(path.read_text())):
            if isinstance(node, ast_module.Constant) and isinstance(node.value, str):
                match = re.fullmatch(r"\^?(:[a-z][A-Za-z0-9_]*)", node.value)
                if match:
                    scanned.add(match.group(1))
            # Reads written as URIRef(BASE_IRI + "name") never carry a ':name'
            # literal; without this arm the scan is blind to that whole idiom,
            # which the graph-walking validators are written in.
            if (isinstance(node, ast_module.BinOp)
                    and isinstance(node.op, ast_module.Add)
                    and isinstance(node.left, ast_module.Name)
                    and node.left.id in ("BASE_IRI", "NS")
                    and isinstance(node.right, ast_module.Constant)
                    and isinstance(node.right.value, str)
                    and re.fullmatch(r"[a-z][A-Za-z0-9_]*", node.right.value)):
                scanned.add(":" + node.right.value)
    declared = CONSUMED_PROJECT_PREDICATES | VALIDATION_ONLY_PREDICATES
    assert scanned == declared, (
        sorted(scanned - declared), sorted(declared - scanned))
    # The runtime authority never absorbs a validation-only predicate.
    assert not (CONSUMED_PROJECT_PREDICATES & VALIDATION_ONLY_PREDICATES)
    # Retracted from :FirewallRule by the ontology: no longer read, no longer a
    # spared rider, and granted nothing by the registry -- so an edit touching
    # one is refused by name rather than compiled to silence.
    from sut.KG_sparql_full.graph_management.kg2network.registry import UNSUPPORTED, role_of
    for name in (":fromZone", ":toZone"):
        assert name not in CONSUMED_PROJECT_PREDICATES
        assert name not in NEUTRAL_RIDER_PREDICATES
        assert name not in VALIDATION_ONLY_PREDICATES
        assert name not in scanned
        assert role_of(frozenset({":FirewallRule"}), name) == UNSUPPORTED
    # The report's traps: mentioned in prose only, never as a predicate literal.
    assert ":flowDestinationPort" not in CONSUMED_PROJECT_PREDICATES
    assert ":flowDestinationPort" not in scanned
    # The other trap, a vif's VLAN, is read since vifs are created: only to certify that
    # it restates the vif's name (compile._vif_restates_its_name), never to emit.
    for name in (":onVlan", ":boundToL2"):
        assert name not in CONSUMED_PROJECT_PREDICATES
        assert name in VALIDATION_ONLY_PREDICATES
    # VLAN membership has a seat (vlan_reconcile.py), stated on the port in baseV2, so
    # its predicates are consumed and appear in the mechanical scan.
    for name in (":accessVlan", ":trunkAllowedVlan", ":vlanNumber"):
        assert name in CONSUMED_PROJECT_PREDICATES
        assert name in scanned
    assert "http://www.w3.org/2000/01/rdf-schema#label" in CONSUMED_FULL_IRI


def test_unconsumed_modified_edit_is_vetoed_by_name() -> None:
    """A pure :routeMetric edit used to vanish into 'differs in nothing'."""
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + EDIT_LEG.format(dev=dev, metric="50", tag="a")
    after = base + EDIT_LEG.format(dev=dev, metric="10", tag="a")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert not plan.commands and not plan.mutations and not plan.commits, (
        plan.commands, plan.mutations, plan.commits)
    named = [u for u in plan.unrepresentable if ":routeMetric" in u.why]
    assert named and "not represented by this compiler" in named[0].why, (
        plan.unrepresentable)
    print("  unconsumed edit: vetoed with the predicate named")


def test_mixed_supported_and_unconsumed_edit_cannot_dispatch_partially() -> None:
    """Next hop changed AND metric changed: the supported half must not ship alone."""
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + EDIT_LEG.format(dev=dev, metric="50", tag="a")
    after = base + EDIT_LEG.format(dev=dev, metric="10", tag="b")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.commands or plan.mutations or plan.commits, "supported half rendered"
    assert any(":routeMetric" in u.why for u in plan.unrepresentable), (
        plan.unrepresentable)
    print("  mixed edit: supported half rendered, veto rides beside it")


def test_consumed_only_edit_is_not_vetoed() -> None:
    """The flagship next-hop repair must stay untouched by the consumption veto."""
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + EDIT_LEG.format(dev=dev, metric="50", tag="a")
    after = base + EDIT_LEG.format(dev=dev, metric="50", tag="b")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.commands or plan.mutations or plan.commits
    print("  consumed-only edit: compiles clean")


def test_added_facts_are_owed_and_rekey_riders_are_discharged() -> None:
    """The formerly pinned ADDED silent-drop defect, now closed both ways.

    A genuinely new route carrying `:routeMetric` refuses by name: no projector
    emits a metric, and dispatching the seat without it would silently drop an
    authored fact. The generator's re-key shape stays compilable: the REMOVED
    partner carrying the identical metric discharges it as a preserved rider.
    A re-key that CHANGES the metric is an authored edit again and refuses.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    fresh = _plan(base, base + EDIT_LEG.format(dev=dev, metric="50", tag="a"),
                  {dev: "nokia_srlinux"})
    named = [u for u in fresh.unrepresentable if ":routeMetric" in u.why]
    assert named and "silently omit" in named[0].why, fresh.unrepresentable

    rekey_leg = EDIT_LEG.replace(":Route_{dev}_d_S_x", ":Route_{dev}_d_S_{tag}")
    rekey = _plan(base + rekey_leg.format(dev=dev, metric="50", tag="a"),
                  base + rekey_leg.format(dev=dev, metric="50", tag="b"),
                  {dev: "nokia_srlinux"})
    assert rekey.unrepresentable == [], rekey.unrepresentable
    assert rekey.commands or rekey.mutations or rekey.commits

    changed = _plan(base + rekey_leg.format(dev=dev, metric="50", tag="a"),
                    base + rekey_leg.format(dev=dev, metric="10", tag="b"),
                    {dev: "nokia_srlinux"})
    assert any(":routeMetric" in u.why for u in changed.unrepresentable), (
        changed.unrepresentable)
    print("  ADDED facts: new metric refused, preserved re-key rider discharged")


# An exit interface, and the two L3 interfaces a reroute can move between. Kept
# out of HEADER so the route tests above stay on the leg they were written for.
EXIT_IFACES = """
:L3_{dev}_e1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{dev} .
:L3_{dev}_e2 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{dev} .
"""

EXIT_LEG = """
:Route_{dev}_d_S_{tag} a :Route, owl:NamedIndividual ;
    rdfs:label "r{tag}"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "static" ;
    :routeExitInterface :L3_{dev}_{iface} ;
    :routeNextHop :IP_{tag} .
"""


def test_exit_interface_rides_a_reroute_but_is_owed_without_a_next_hop() -> None:
    """The DERIVED grant registry.py gives :routeExitInterface, both ways.

    A reroute re-keys the route (one REMOVED, one ADDED) and the exit interface
    follows the next-hop it was derived from, so the added side states an
    interface its removed partner did not carry. _rekey_preserved cannot
    discharge a CHANGED value, and before the grant that refused every reroute a
    generated graph produces -- the compiler vetoing the very repair it renders.
    It is spared because the emitted command carries the next-hop and the device
    redoes the resolution.

    The grant is conditional, and the discard route is what makes that visible:
    it ships as `blackhole <prefix>`, carrying no next-hop for an interface to
    restate, so a stated one is an authored claim and is owed by name.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev) + EXIT_IFACES.format(dev=dev)

    reroute = _plan(base + EXIT_LEG.format(dev=dev, tag="a", iface="e1"),
                    base + EXIT_LEG.format(dev=dev, tag="b", iface="e2"),
                    {dev: "nokia_srlinux"})
    assert reroute.unrepresentable == [], reroute.unrepresentable
    assert reroute.commands or reroute.mutations or reroute.commits

    discard = """
:Route_{dev}_d_S_k a :Route, owl:NamedIndividual ;
    rdfs:label "rk"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "static" ;
    :routeDiscard true ;
    :routeExitInterface :L3_{dev}_e1 .
"""
    dropped = _plan(base, base + discard.format(dev=dev), {dev: "nokia_srlinux"})
    named = [u for u in dropped.unrepresentable if ":routeExitInterface" in u.why]
    assert named, dropped.unrepresentable
    print("  exit interface     : rides a reroute, owed on a route with no next-hop")


def test_retracted_zone_property_edit_is_vetoed_by_name() -> None:
    """The reviewer's reproduction: fw_action changes AND a zone binding appears.

    The action half must not dispatch while the binding evaporates. It used to be
    the ZonePairPolicy that decided: a rule restating its exact pair was spared as
    a rider, anything else was refused. The ontology has retracted :fromZone and
    :toZone from :FirewallRule, so a stated pair is no longer a restatement of
    anything -- the veto is unconditional now, and the policy in the graph makes
    no difference to it.
    """
    from types import SimpleNamespace

    from rdflib import Graph, URIRef
    from rdflib.namespace import RDF

    from sut.KG_sparql_full.graph_management.kg2network.compile import _refuse_unrepresented_facts
    from sut.KG_sparql_full.graph_management.kg2network.model import Change, ChangeKind, Individual, Plan

    ns = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
    before = Individual(iri=":R", classes=frozenset({":FirewallRule"}),
                        properties={":fw_action": ("accept",),
                                    ":ruleInRuleset": (ns + "RS",)})
    after = Individual(iri=":R", classes=frozenset({":FirewallRule"}),
                       properties={":fw_action": ("drop",),
                                   ":fromZone": (ns + "Zone_X",),
                                   ":ruleInRuleset": (ns + "RS",)})
    delta = SimpleNamespace(
        changes=[Change(ChangeKind.MODIFIED, before, after)], ignored=[])

    def after_graph(with_policy: bool):
        graph = Graph()
        graph.add((URIRef(ns + "R"), URIRef(ns + "ruleInRuleset"), URIRef(ns + "RS")))
        graph.add((URIRef(ns + "R"), URIRef(ns + "fromZone"), URIRef(ns + "Zone_X")))
        if with_policy:
            graph.add((URIRef(ns + "P"), RDF.type, URIRef(ns + "ZonePairPolicy")))
            graph.add((URIRef(ns + "P"), URIRef(ns + "policyUsesRuleset"), URIRef(ns + "RS")))
            graph.add((URIRef(ns + "P"), URIRef(ns + "policyFromZone"), URIRef(ns + "Zone_X")))
            graph.add((URIRef(ns + "P"), URIRef(ns + "policyToZone"), URIRef(ns + "Zone_Y")))
        return graph

    for with_policy in (False, True):
        plan = Plan()
        _refuse_unrepresented_facts(
            plan, delta, GraphContext(after_graph(with_policy), kinds={}))
        assert any(":fromZone" in u.why for u in plan.unrepresentable), (
            with_policy, plan.unrepresentable)
    print("  retracted zone edit: vetoed by name, with or without a policy")


def test_membership_move_without_live_evidence_is_vetoed_by_name() -> None:
    """An access port's VLAN moving to another port must not evaporate while a repair ships.

    Since 2026-09-03 the move has a native seat (vlan_reconcile.py), but every
    transition is judged on live evidence; a graph-only compile has none, so the
    move rides the plan as a named refusal naming the port and VLAN, which the
    apply boundary then honors by refusing the whole plan.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    vlan = """
:L2_{dev}_e1 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_{dev} .
:L2_{dev}_e2 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/2"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_{dev} .
:VLANid_10 a :VLANid, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ; :vlanNumber 10 .
:L2_{dev}_{member} :accessVlan :VLANid_10 .
"""
    before = (base + vlan.format(dev=dev, member="e1")
              + EDIT_LEG.format(dev=dev, metric="50", tag="a"))
    after = (base + vlan.format(dev=dev, member="e2")
             + EDIT_LEG.format(dev=dev, metric="50", tag="b"))
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.commands or plan.mutations or plan.commits, "repair must render"
    named = [u for u in plan.unrepresentable if "VLAN 10" in u.why]
    assert named and "unknown" in named[0].why, plan.unrepresentable
    assert any("ethernet-1/2" in u.why for u in named), plan.unrepresentable
    print("  membership move    : named evidence refusal rides beside the repair")


def test_wrong_class_and_orphan_and_rename_claims_all_refuse() -> None:
    """The review's five live-bypass probes, pinned as named refusals.

    Wrong-class facts (:rateValue on a Priority, :hostedOn on an added VM),
    a cross-seat re-key donor, an orphan rate node's value edit, and a same-IRI
    zone rename must each ride the plan as a named refusal -- the apply boundary
    then withholds the whole plan, so none of them can dispatch beside a repair.
    """
    from types import SimpleNamespace

    from rdflib import Graph
    from sut.KG_sparql_full.graph_management.kg2network.compile import _refuse_unrepresented_facts
    from sut.KG_sparql_full.graph_management.kg2network.model import Change, ChangeKind, Individual, Plan

    ns = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
    label = "http://www.w3.org/2000/01/rdf-schema#label"
    ctx = GraphContext(Graph(), kinds={})

    def refused(change, fragment):
        plan = Plan()
        _refuse_unrepresented_facts(
            plan, SimpleNamespace(changes=[change], ignored=[]), ctx)
        assert any(fragment in u.why for u in plan.unrepresentable), (
            fragment, plan.unrepresentable)

    refused(Change(ChangeKind.MODIFIED,
                   Individual(":Prio", frozenset({":Priority"}),
                              {":rateValue": ("1Mbit",)}),
                   Individual(":Prio", frozenset({":Priority"}),
                              {":rateValue": ("2Mbit",)})),
            ":rateValue")
    refused(Change(ChangeKind.ADDED, None,
                   Individual(":VM", frozenset({":Device"}),
                              {":hostedOn": (ns + "C2",)})),
            ":hostedOn")
    # cross-seat donor: same class, different target subnet -- not a re-key
    donor = Change(ChangeKind.REMOVED,
                   Individual(":R_old", frozenset({":Route"}),
                              {":routeTargetSubnet": (ns + "S1",),
                               ":routeMetric": ("50",)}), None)
    added = Change(ChangeKind.ADDED, None,
                   Individual(":R_new", frozenset({":Route"}),
                              {":routeTargetSubnet": (ns + "S2",),
                               ":routeMetric": ("50",)}))
    plan = Plan()
    _refuse_unrepresented_facts(
        plan, SimpleNamespace(changes=[donor, added], ignored=[]), ctx)
    assert any(":routeMetric" in u.why and u.iri == ":R_new"
               for u in plan.unrepresentable), plan.unrepresentable
    # orphan rate node: no QoSRule references it in the after graph
    refused(Change(ChangeKind.MODIFIED,
                   Individual(":Rate", frozenset({":ShapingRate"}),
                              {":rateValue": ("1Mbit",)}),
                   Individual(":Rate", frozenset({":ShapingRate"}),
                              {":rateValue": ("2Mbit",)})),
            ":rateValue")
    # same-IRI zone rename: forward and rollback would be the same command
    refused(Change(ChangeKind.MODIFIED,
                   Individual(":Z", frozenset({":SecurityZone"}),
                              {label: ("DMZ",)}),
                   Individual(":Z", frozenset({":SecurityZone"}),
                              {label: ("NEW",)})),
            "label")
    print("  bypass probes      : all five refuse by name")


CONNECTED_ROUTE = """
:Route_{dev}_d_conn a :Route, owl:NamedIndividual ;
    rdfs:label "10.255.0.0/31 via N/A"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "connected" ; :routeDiscard "false" {hop}.
"""


def test_edit_on_non_static_route_is_refused_by_name() -> None:
    """A next hop written onto a connected route must be refused, not dropped.

    Connected and local routes project no native seat (they follow interface
    configuration), so before 2026-09-04 an edit to one fell out of the plan
    silently and the agent was told the graphs "differ in nothing this compiler
    expresses" -- the smoke run's wrong_routing_table episode spent its remaining
    budget looking for the edit it had just made. The refusal must name the
    route, its protocol, and where the repair belongs instead.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + CONNECTED_ROUTE.format(dev=dev, hop="")
    after = base + CONNECTED_ROUTE.format(dev=dev, hop="; :routeNextHop :IP_a ")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert not (plan.commands or plan.mutations or plan.commits), plan.to_ani()
    named = [u for u in plan.unrepresentable if "Route_leaf1_d_conn" in u.iri]
    assert named, plan.unrepresentable
    why = named[0].why
    assert "connected route" in why and "static" in why, why
    assert ":routeNextHop" in why, why
    assert "interface" in why, why
    print("  connected route    : edit refused by name instead of vanishing")


def test_closure_pulled_connected_route_is_not_refused() -> None:
    """A connected route dragged in by a neighbour's change is not an edit.

    `diff` lists every one-hop referrer of a changed individual as MODIFIED, so a
    corrected Subnet label pulls in the connected route on that subnet with its own
    properties identical on both sides. Refusing it by name would veto the plan
    that carries the real repair -- here a static route added beside it. The
    untouched connected route must pass silently and the static route must render.
    """
    dev = "leaf1"
    header_before = HEADER.format(dev=dev)
    header_after = header_before.replace('"10.0.0.0/16"@en', '"10.0.0.0/15"@en')
    static = """
:Subnet_T a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.9.0.0/24"@en ; :factKind "configuration" .
:Route_{dev}_d_T a :Route, owl:NamedIndividual ;
    rdfs:label "rT"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_T ;
    :routeProtocol "static" ;
    :routeNextHop :IP_a .
"""
    before = header_before + CONNECTED_ROUTE.format(dev=dev, hop="")
    after = (header_after + CONNECTED_ROUTE.format(dev=dev, hop="")
             + static.format(dev=dev))
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert not any("Route_leaf1_d_conn" in u.iri for u in plan.unrepresentable), \
        plan.unrepresentable
    rendered = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert any("static-routes route 10.9.0.0/24" in line for line in rendered), (
        rendered, plan.unrepresentable)
    print("  closure referrer   : untouched connected route passes, static route renders")


def test_non_static_route_refusal_is_narrow() -> None:
    """Only an edit of a non-static route's own represented facts is refused.

    Three shapes that the review showed the first cut refused wrongly must pass:
    a display-only relabel of a connected route, a connected route added whole
    beside nothing (the graph restating a consequence of interface state, silent
    since the legacy emitter), and a static route flipped to connected, whose
    static side the seat logic already retires as a removal.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    conn = CONNECTED_ROUTE.format(dev=dev, hop="")
    # (i) label-only edit
    plan = _plan(base + conn, base + conn.replace("via N/A", "via nothing"),
                 {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    # (ii) whole-individual add
    plan = _plan(base, base + conn, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert not (plan.commands or plan.mutations or plan.commits), plan.to_ani()
    # (iii) static -> connected flip retires the static seat, no non-static refusal
    before = base + LEG.format(dev=dev, tag="a")
    after = base + LEG.format(dev=dev, tag="a").replace(
        ':routeProtocol "static" ;\n    :routeNextHop :IP_a .', ':routeProtocol "connected" .')
    assert after != before
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert not any("connected route" in u.why for u in plan.unrepresentable), \
        plan.unrepresentable
    print("  narrow refusal     : relabel, whole add, and protocol flip pass")


def test_added_non_static_route_with_a_hop_is_refused_by_name() -> None:
    """A hop authored on a local route arrives as REMOVED+ADDED and must not vanish.

    Route IRIs carry the hop, so the smoke run's edit (a next hop written onto
    ``:Route_spine1_default_10_255_0_0_31_N_A``) re-keys the individual when the
    agent rebuilds it instead of editing in place. The ADDED half states a next
    hop on a connected route, which no interface state produces, and must be
    refused by name exactly like the in-place edit; a bare re-statement without
    hop or discard stays silent.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    old = CONNECTED_ROUTE.format(dev=dev, hop="")
    new = CONNECTED_ROUTE.format(dev=dev, hop="; :routeNextHop :IP_a ").replace(
        "Route_{dev}_d_conn".format(dev=dev), "Route_{dev}_d_conn_via_a".format(dev=dev))
    plan = _plan(base + old, base + new, {dev: "nokia_srlinux"})
    assert not (plan.commands or plan.mutations or plan.commits), plan.to_ani()
    named = [u for u in plan.unrepresentable if "Route_leaf1_d_conn_via_a" in u.iri]
    assert named and ":routeNextHop" in named[0].why and "connected route" in named[0].why, \
        plan.unrepresentable
    print("  re-keyed local hop : ADDED half refused by name")


def test_added_route_rule_follows_the_generator_shape() -> None:
    """Generator routes all state ``:routeDiscard false``; dhcp routes carry hops.

    A whole-added connected route with the generator's ``:routeDiscard "false"``
    is a restatement and passes; a dhcp default route re-keyed to the gateway a
    later lease installed is not an edit and passes; a local route added with
    ``:routeDiscard "true"`` is authored and is refused by name.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    added_false = CONNECTED_ROUTE.format(dev=dev, hop="")
    assert ':routeDiscard "false"' in added_false
    plan = _plan(base, base + added_false, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    dhcp = """
:Route_{dev}_d_dhcp_{tag} a :Route, owl:NamedIndividual ;
    rdfs:label "0.0.0.0/0 via dhcp"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "dhcp" ; :routeDiscard "false" ;
    :routeNextHop :IP_{tag} .
"""
    plan = _plan(base + dhcp.format(dev=dev, tag="a"), base + dhcp.format(dev=dev, tag="b"),
                 {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert not (plan.commands or plan.mutations or plan.commits), plan.to_ani()
    discard_true = CONNECTED_ROUTE.format(dev=dev, hop="").replace(
        ':routeDiscard "false"', ':routeDiscard "true"').replace('"connected"', '"local"')
    plan = _plan(base, base + discard_true, {dev: "nokia_srlinux"})
    named = [u for u in plan.unrepresentable if "Route_leaf1_d_conn" in u.iri]
    assert named and ":routeDiscard" in named[0].why and "local route" in named[0].why, \
        plan.unrepresentable
    print("  generator shape    : discard false and dhcp hops pass, true discard refused")


def test_derived_facts_on_non_static_routes_are_not_edits() -> None:
    """A dhcp route whose exit interface differs, hop unchanged, is not an edit.

    :routeExitInterface is DERIVED: the device resolves it from the hop, and the
    generator restates it on every dhcp route. Counting it would refuse the route
    and, through the fail-closed transaction, withhold the static route added
    beside it. Base rendered that static route; so must this.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev) + """
:L3_{dev}_m0 a :L3Interface, owl:NamedIndividual ; rdfs:label "mgmt0.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{dev} .
:L3_{dev}_e1 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/1.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{dev} .
""".format(dev=dev)
    dhcp = """
:Route_{dev}_d_dh a :Route, owl:NamedIndividual ;
    rdfs:label "0.0.0.0/0 via dhcp"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "dhcp" ; :routeDiscard "false" ;
    :routeNextHop :IP_a ; :routeExitInterface :L3_{dev}_{exit} .
"""
    static = """
:Subnet_T a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.9.0.0/24"@en ; :factKind "configuration" .
:Route_{dev}_d_T a :Route, owl:NamedIndividual ;
    rdfs:label "rT"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_T ;
    :routeProtocol "static" ;
    :routeNextHop :IP_b .
"""
    before = base + dhcp.format(dev=dev, exit="m0")
    after = base + dhcp.format(dev=dev, exit="e1") + static.format(dev=dev)
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert not any("Route_leaf1_d_dh" in u.iri for u in plan.unrepresentable), plan.unrepresentable
    rendered = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert any("static-routes route 10.9.0.0/24" in line for line in rendered), (rendered, plan.unrepresentable)
    print("  derived on dhcp    : exit-interface drift passes, static route renders")


# A physical port with its own admin state, the SR Linux shape an interface
# repair edits; and the connected route the generator restates beside it,
# carrying the metric and preference the device assigned when it installed it.
ADMIN_PORT = """
:L1_{dev}_e30 a :L1Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/30"@en ; :factKind "configuration" ;
    :belongsTo :PhysicalChassis_{dev} ;
    :interfaceAdminStatus "{state}" .
"""

INSTALLED_ROUTE = """
:Route_{dev}_d_{proto}_{tag} a :Route, owl:NamedIndividual ;
    rdfs:label "10.0.0.0/16 via {proto}"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "{proto}" ; :routeDiscard "false" ;
    :routeMetric "{metric}" ; :routePreference "{preference}" {hop}.
"""


def test_installed_route_metrics_ride_an_interface_repair() -> None:
    """A connected route's metric and preference are the device's, not an edit.

    Re-enabling a port makes the device install the connected route for the
    prefix on it, and the generator reads that route back with the metric and
    preference the device assigned (0 and 0 on SR Linux). Owing those two facts
    refused the route as an ADDED individual with unrepresented claims and,
    through the fail-closed transaction, withheld the admin-state repair it
    arrived beside: the compiler vetoing a repair for restating its consequence.
    The route is certified by its protocol and the enable command must ship.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + ADMIN_PORT.format(dev=dev, state="down")
    after = (base + ADMIN_PORT.format(dev=dev, state="up")
             + INSTALLED_ROUTE.format(dev=dev, proto="connected", tag="e30",
                                      metric="0", preference="0", hop=""))
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    rendered = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert "set / interface ethernet-1/30 admin-state enable" in rendered, rendered
    print("  installed metrics  : connected route certified, admin repair ships")


STATIC_LEG = """
:Route_{dev}_d_S_{tag} a :Route, owl:NamedIndividual ;
    rdfs:label "rs"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_{dev}_d ;
    :routeTargetSubnet :Subnet_S ;
    :routeProtocol "static" ; :routeDiscard "false" ;
    :routeMetric "{metric}" ; :routePreference "{preference}" ;
    :routeNextHop :IP_{tag} .
"""


def test_static_route_carrying_the_platform_defaults_is_certified() -> None:
    """A static route the device reinstalled says 1 and 5 on SR Linux: that is what
    `static_route()` produces, so the two facts restate the command, not an edit.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    plan = _plan(base, base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5"),
                 {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.commands or plan.mutations or plan.commits
    print("  static defaults    : 1/5 on SR Linux certified, route ships")


def test_static_route_with_an_authored_preference_stays_owed() -> None:
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    plan = _plan(base, base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="7"),
                 {dev: "nokia_srlinux"})
    named = [u for u in plan.unrepresentable if ":routePreference" in u.why]
    assert named and "silently omit" in named[0].why, plan.unrepresentable
    print("  static authored    : preference 7 owed by name")


def test_static_route_rank_moving_to_the_platform_default_stays_owed() -> None:
    """1/5 is a restatement only on a route that never said anything else.

    Nothing the route seat emits resets metric or preference -- `set ...
    static-routes route <p> next-hop-group <g>` spells neither -- so a route
    whose rank MOVED from 20 to the platform default is an authored edit the
    device will not perform. Certifying it produced the worst answer available:
    no command and no refusal, a clean "nothing to do" over a device that keeps
    ranking the route at 20.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + STATIC_LEG.format(dev=dev, tag="a", metric="100", preference="20")
    after = base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    named = [u for u in plan.unrepresentable
             if ":routePreference" in u.why and ":routeMetric" in u.why]
    assert named, plan.unrepresentable
    assert plan.to_ani()["changes"] == [], plan.to_ani()["changes"]
    print("  static rank moved  : 20 -> 5 owed by name, not silently dropped")


def test_static_route_restating_its_unchanged_default_rank_still_compiles() -> None:
    """The grant survives where it was measured: a rank that did not move.

    An instance brought back up re-reads 1 and 5 on every static route it
    reinstalled. Those routes must still compile the hop repair they arrive
    beside rather than refuse for restating the command's own outcome.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = (base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5")
              ).replace(":routeNextHop :IP_a", ":routeNextHop :IP_b")
    after = base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.to_ani()["changes"], plan.to_ani()
    print("  static rank steady : unchanged 1/5 still certified beside a hop repair")


def test_static_route_defaults_are_granted_per_platform() -> None:
    """1 and 5 are SR Linux's numbers; a platform not measured grants nothing."""
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    plan = _plan(base, base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5"),
                 {dev: "linux"})
    assert [u for u in plan.unrepresentable if ":routeMetric" in u.why], plan.unrepresentable
    print("  static per-platform: unlisted kind owes the facts")


def test_added_dhcp_route_metric_is_still_owed() -> None:
    """The grant is per protocol: a dhcp route's metric is the daemon's claim.

    Nothing the compiler emits carries a metric, and a dhcp route is not one the
    device derives from interface state, so a metric arriving on a new dhcp route
    with no removed partner to have preserved it is an authored fact the seat
    would silently omit. It must refuse by name, exactly as a static route's does.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    after = base + INSTALLED_ROUTE.format(
        dev=dev, proto="dhcp", tag="a", metric="5", preference="0",
        hop="; :routeNextHop :IP_a ")
    plan = _plan(base, after, {dev: "nokia_srlinux"})
    named = [u for u in plan.unrepresentable if ":routeMetric" in u.why]
    assert named and "silently omit" in named[0].why, plan.unrepresentable
    assert ":routePreference" in named[0].why, named[0].why
    print("  dhcp metric        : owed by name, no interface state produced it")


def test_added_dhcp_route_with_the_static_defaults_is_still_owed() -> None:
    """The 1/5 grant is for static routes only (bdbcd58).

    STATIC_ROUTE_DEFAULTS certifies a static route whose metric and preference
    restate what `static_route()` leaves behind. A dhcp route saying the same
    two numbers restates nothing this compiler emits: no seat installs it, so
    1 and 5 are the daemon's claim. The protocol guard, not the value mismatch,
    must be what keeps them owed; the sibling test above uses 5/0 and would
    pass on values alone.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    after = base + INSTALLED_ROUTE.format(
        dev=dev, proto="dhcp", tag="a", metric="1", preference="5",
        hop="; :routeNextHop :IP_a ")
    plan = _plan(base, after, {dev: "nokia_srlinux"})
    named = [u for u in plan.unrepresentable if u.iri == ":Route_leaf1_d_dhcp_a"]
    assert named, plan.unrepresentable
    assert (":routeMetric, :routePreference on this added individual are not"
            " represented" in named[0].why), named[0].why
    print("  dhcp 1/5           : static defaults grant nothing to a dhcp route")


def test_static_route_defaults_are_not_granted_on_vyos() -> None:
    """Only nokia_srlinux was measured (bdbcd58); VyOS grants nothing.

    The per-platform test above checks kind linux. The lab firewall is VyOS and
    carries the static routes an instance repair reinstalls, so an entry for
    that kind is the one most likely to be added without a measurement. Until
    it is measured, a static route saying 1 and 5 on VyOS is an authored rank
    the seat would silently omit and stays owed by name.
    """
    dev = "firewall"
    base = HEADER.format(dev=dev)
    plan = _plan(base, base + STATIC_LEG.format(dev=dev, tag="a", metric="1", preference="5"),
                 {dev: "vyosnetworks_vyos"})
    named = [u for u in plan.unrepresentable if u.iri == ":Route_firewall_d_S_a"]
    assert named, plan.unrepresentable
    assert (":routeMetric, :routePreference on this added individual are not"
            " represented" in named[0].why), named[0].why
    print("  static on vyos     : 1/5 owed by name, platform not measured")


def test_connected_route_metric_drift_is_not_an_edit() -> None:
    """A connected route whose metric moved in place changes nothing to send.

    The device re-ranks its own installed routes; a graph that records the new
    metric is describing that, not asking for it. Both audits must let the route
    through -- the registry's receipt rule and the non-static edit veto in
    route_reconcile -- and neither must invent a route mutation for it.
    """
    dev = "leaf1"
    base = HEADER.format(dev=dev)
    before = base + INSTALLED_ROUTE.format(
        dev=dev, proto="connected", tag="c", metric="0", preference="0", hop="")
    after = base + INSTALLED_ROUTE.format(
        dev=dev, proto="connected", tag="c", metric="1", preference="0", hop="")
    plan = _plan(before, after, {dev: "nokia_srlinux"})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert not (plan.commands or plan.mutations or plan.commits), plan.to_ani()
    print("  connected drift    : metric restated, nothing refused, nothing sent")


# A VyOS firewall with one ruleset, the shape the address-object grant is read
# through: a rule resolves its matcher via the object's :addr_prefix and renders
# it into its own source-address leaf, so the object has no seat of its own.
FW_HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
:FirewallRuleset_fw_R a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "R"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""

FINANCE = """
:AddressObject_finance a :AddressObject, owl:NamedIndividual ;
    rdfs:label "finance"@en ; :factKind "configuration" ;
    :addr_prefix "{prefix}" .
"""

FINANCE_RULE = """
:FirewallRule_fw_R_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw_R ;
    :fw_order "10"^^xsd:integer ;
    :fw_action "accept" ;
    :fwSourceAddress :AddressObject_finance .
"""

VYOS = {"fw": "vyos"}


def _fw_lines(plan):
    return [line for change in plan.to_ani()["changes"] for line in change["commands"]]


def test_removed_address_object_goes_with_its_rule() -> None:
    """Deleting a rule and the object it matched on owes nothing for the prefix.

    The object's prefix lived only in the rule's source-address leaf, which the
    rule deletion takes with it. Before the grant the object's own REMOVED
    account refused :addr_prefix by name -- AddressObject certifies no
    whole-seat deletion, because it has no seat -- and the rule deletion the
    graph plainly asked for was withheld with it.
    """
    before = FW_HEADER + FINANCE.format(prefix="10.10.30.0/24") + FINANCE_RULE
    plan = _plan(before, FW_HEADER, VYOS)
    assert not any("AddressObject" in u.iri for u in plan.unrepresentable), \
        plan.unrepresentable
    assert plan.unrepresentable == [], plan.unrepresentable
    assert "delete firewall ipv4 name R rule 10" in _fw_lines(plan), _fw_lines(plan)
    print("  removed object     : prefix dies with the rule, deletion ships")


def test_added_address_object_is_certified_by_its_rule() -> None:
    """A new object arriving with the rule that reads it is rendered through it."""
    after = FW_HEADER + FINANCE.format(prefix="10.10.30.0/24") + FINANCE_RULE
    plan = _plan(FW_HEADER, after, VYOS)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert "set firewall ipv4 name R rule 10 source address 10.10.30.0/24" \
        in _fw_lines(plan), _fw_lines(plan)
    print("  added object       : certified by the rule that references it")


def test_orphan_address_object_prefix_is_owed_by_name() -> None:
    """An object no rule reads has no projector: its prefix would vanish.

    The grant is conditional on a referrer in the after graph. An object added
    on its own is a fact the compiled plan cannot carry anywhere, and an agent
    that authored it must hear so rather than see an empty plan succeed.
    """
    after = FW_HEADER + FINANCE.format(prefix="10.10.30.0/24")
    plan = _plan(FW_HEADER, after, VYOS)
    named = [u for u in plan.unrepresentable
             if u.iri == ":AddressObject_finance" and ":addr_prefix" in u.why]
    assert named, plan.unrepresentable
    print("  orphan object      : prefix owed by name")


def test_modified_prefix_on_a_referenced_object_reaches_the_rule() -> None:
    """Editing the prefix behind a live matcher re-renders the rule's leaf.

    The closure pulls the referring rule in as MODIFIED, its rendered source
    address differs between the two contexts, and the rule emits the new leaf.
    The object's own MODIFIED account must not veto that: the edit is the very
    thing the rule just compiled.
    """
    before = FW_HEADER + FINANCE.format(prefix="10.10.30.0/24") + FINANCE_RULE
    after = FW_HEADER + FINANCE.format(prefix="10.10.31.0/24") + FINANCE_RULE
    plan = _plan(before, after, VYOS)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert "set firewall ipv4 name R rule 10 source address 10.10.31.0/24" \
        in _fw_lines(plan), _fw_lines(plan)
    print("  modified prefix    : rule re-rendered, object not refused")
