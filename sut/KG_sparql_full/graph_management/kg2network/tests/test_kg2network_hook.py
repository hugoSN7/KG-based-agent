""":HookPolicy, the application form that names the traversal point directly.

A zone pair says a ruleset is consulted between two zones; a hook says it is consulted
at a chain, or on one interface and direction. The second reaches places the first
cannot, which is why the ontology reifies both as :RulesetApplication and why the
compiler needs an emitter for each.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import (  # noqa: E402
    ApplicationNativeEvidence, VyOSBaseChainSeat)
from sut.KG_sparql_full.graph_management.kg2network.model import ChangeKind  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import FILTERING_CONTAINER, HOOK_BINDING, HOOK_RELEASE  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.application_evidence_fixture import (  # noqa: E402
    fixture_application_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

VYOS = {"fw": "vyos"}
SRL = {"leaf1": "nokia_srlinux"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ; :hostedOn :PhysicalChassis_fw .
:FWRuleset_fw_GUARD a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "GUARD"@en ; :factKind "configuration" ; :rulesetDefaultAction "return" .
:FWRuleset_fw_OTHER a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "OTHER"@en ; :factKind "configuration" ; :rulesetDefaultAction "return" .
"""

HOOK = """
:HookPolicy_fw_forward-filter-10 a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-10"@en ; :factKind "configuration" ;
    :hookChain "forward" ;
    :hookOrder "10"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_fw_{ruleset} ;
    :policyAppliesAt :OS_VyOS_fw .
"""

SRL_BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:L3_leaf1_ethernet-1_1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_leaf1 .
:FWRuleset_leaf1_WEB-IN a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "WEB-IN-ipv4"@en ; :factKind "configuration" ; :rulesetDefaultAction "drop" .
"""

SRL_HOOK = """
:HookPolicy_leaf1_ethernet-1_1.0-input-ipv4-WEB-IN a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0-input-ipv4-WEB-IN"@en ; :factKind "configuration" ;
    :hookChain "input" ;
    :policyUsesRuleset :FWRuleset_leaf1_WEB-IN ;
    :policyAppliesAt :L3_leaf1_ethernet-1_1 .
"""


_AUTO_EVIDENCE = object()


def _plan(before_ttl: str, after_ttl: str, kinds=VYOS, *,
          evidence=_AUTO_EVIDENCE):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        if evidence is _AUTO_EVIDENCE:
            evidence = fixture_application_evidence(before_ctx, after_ctx)
        return compile_delta(diff(before, after), before_ctx, after_ctx,
                             application_evidence=evidence,
                             firewall_evidence=fixture_firewall_evidence(
                                 before_ctx, after_ctx))


def _ani(plan, key="commands"):
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def test_base_chain_jump_is_written_in_both_leaves() -> None:
    commands = _ani(_plan(BASE, BASE + HOOK.format(ruleset="GUARD")))
    assert commands == [
        "set firewall ipv4 forward filter rule 10 action jump",
        "set firewall ipv4 forward filter rule 10 jump-target GUARD",
    ], commands
    print("  base chain: action and target both written, table recovered from the label")


def test_the_emitter_reads_no_interface_from_a_device_attachment() -> None:
    """A VyOS base chain attaches at the device, whose label (`fw_VyOS`) is no
    interface name: the emitter answers None rather than refusing the label."""
    from sut.KG_sparql_full.graph_management.kg2network.emitters.hook_policy import HookPolicyEmitter
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "g.ttl"
        path.write_text(BASE + HOOK.format(ruleset="GUARD"), encoding="utf-8")
        ctx = GraphContext(load(path), kinds=VYOS)
    assert HookPolicyEmitter()._interface(":OS_VyOS_fw", ctx) is None


def test_removal_withdraws_once_and_rebuilds_completely() -> None:
    plan = _plan(BASE + HOOK.format(ruleset="GUARD"), BASE)
    assert _ani(plan) == ["delete firewall ipv4 forward filter rule 10"], _ani(plan)
    # Compensations are replayed in reverse, and these two leaves belong to one rule
    # committed together, so what matters is that neither is missing.
    undo = _ani(plan, "rollback_commands")
    assert sorted(undo) == sorted([
        "set firewall ipv4 forward filter rule 10 action jump",
        "set firewall ipv4 forward filter rule 10 jump-target GUARD",
    ]), undo
    print("  removal: one delete, and a rollback that rebuilds every leaf")


def test_retargeting_a_hook_restores_the_ruleset_it_used_to_apply() -> None:
    plan = _plan(BASE + HOOK.format(ruleset="GUARD"),
                 BASE + HOOK.format(ruleset="OTHER"))
    assert "set firewall ipv4 forward filter rule 10 jump-target OTHER" in _ani(plan)
    undo = _ani(plan, "rollback_commands")
    assert "set firewall ipv4 forward filter rule 10 jump-target GUARD" in undo, undo
    assert not any(line.startswith("delete") for line in undo), undo
    print("  retarget: compensation puts the previous ruleset back, it does not delete")


def test_a_hook_whose_table_the_label_does_not_carry_is_refused() -> None:
    """The graph states the chain, never the table; the label is the only witness."""
    blind = HOOK.format(ruleset="GUARD").replace(
        'rdfs:label "forward-filter-10"@en', 'rdfs:label "hook-1"@en')
    plan = _plan(BASE, BASE + blind)
    assert plan.unrepresentable, "a hook with no recoverable table must not be guessed"
    assert "states no table" in plan.unrepresentable[0].why, plan.unrepresentable[0].why
    print("  missing table: refused rather than defaulted to filter")


def test_the_chain_itself_writes_its_default_not_a_phantom_jump() -> None:
    chain_row = """
:FWRuleset_fw_BaseChain_forward_filter a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
:HookPolicy_fw_forward-filter a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :policyUsesRuleset :FWRuleset_fw_BaseChain_forward_filter ;
    :policyAppliesAt :OS_VyOS_fw .
"""
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    plan = _plan(
        BASE, BASE + chain_row,
        evidence=ApplicationNativeEvidence(vyos_base_chains={seat: None}))
    changes = plan.to_ani()["changes"]
    assert plan.unrepresentable == []
    assert changes[0]["commands"] == [
        "set firewall ipv4 forward filter default-action drop"]
    assert changes[0]["rollback_commands"] == [
        "delete firewall ipv4 forward filter default-action"]
    assert all(" rule " not in line for line in changes[0]["commands"])


def test_sr_linux_binds_the_filter_to_its_interface() -> None:
    # The fixture's contract makes the interface's `acl interface` entry absent for a
    # seat the before graph does not carry, so the binding attaches the entry first.
    plan = _plan(SRL_BASE, SRL_BASE + SRL_HOOK, kinds=SRL)
    assert _ani(plan) == [
        "set / acl interface ethernet-1/1.0 interface-ref interface ethernet-1/1",
        "set / acl interface ethernet-1/1.0 interface-ref subinterface 0",
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ], _ani(plan)
    assert _ani(plan, "rollback_commands") == [
        "delete / acl interface ethernet-1/1.0",
    ], _ani(plan, "rollback_commands")
    print("  sr linux: bound by interface and direction, no rank needed")


def _srl_device(interfaces: list[dict] | None = None) -> dict:
    """A collected SR Linux running configuration holding the filter WEB-IN.

    ``interfaces`` is the ``acl interface`` list; ``None`` is a device with no such
    list at all, which is what a switch that binds no ACL anywhere looks like.
    """
    acl: dict = {"acl-filter": [{"name": "WEB-IN", "type": "ipv4"}]}
    if interfaces is not None:
        acl["interface"] = interfaces
    return {"leaf1": {"kind": "nokia_srlinux", "ok": True,
                      "running": {"srl_nokia-acl:acl": acl}}}


def _srl_plan(before_ttl: str, after_ttl: str, device_data: dict):
    """Plan an SR Linux delta against evidence read from a running configuration."""
    from sut.KG_sparql_full.graph_management.kg2network.application_evidence import application_native_evidence
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=SRL)
        after_ctx = GraphContext(after, kinds=SRL)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            application_evidence=application_native_evidence(
                device_data, before_ctx, after_ctx),
            firewall_evidence=fixture_firewall_evidence(before_ctx, after_ctx))


def test_sr_linux_binding_an_unbound_interface_creates_the_whole_entry() -> None:
    """`acl interface` is keyed by a free-form id; the attachment is `interface-ref`.

    A filter bound into an entry that does not exist yet binds to nothing, so the
    entry has to be attached first -- and the compensation has to take the entry the
    plan created away with it.
    """
    plan = _srl_plan(SRL_BASE, SRL_BASE + SRL_HOOK, _srl_device())
    assert _ani(plan) == [
        "set / acl interface ethernet-1/1.0 interface-ref interface ethernet-1/1",
        "set / acl interface ethernet-1/1.0 interface-ref subinterface 0",
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ], _ani(plan)
    assert _ani(plan, "rollback_commands") == [
        "delete / acl interface ethernet-1/1.0",
    ], _ani(plan, "rollback_commands")


def test_sr_linux_binding_into_an_existing_entry_removes_only_its_own_filter() -> None:
    """The entry and its attachment are the device's, not the plan's: joining one
    that is already there adds one child and takes one child back."""
    plan = _srl_plan(SRL_BASE, SRL_BASE + SRL_HOOK, _srl_device([{
        "interface-id": "ethernet-1/1.0",
        "interface-ref": {"interface": "ethernet-1/1", "subinterface": 0},
        "input": {"acl-filter": [{"name": "OTHER", "type": "ipv4"}]},
    }]))
    assert _ani(plan) == [
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ], _ani(plan)
    assert _ani(plan, "rollback_commands") == [
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ], _ani(plan, "rollback_commands")


def test_sr_linux_binding_without_evidence_of_the_entry_is_refused_by_name() -> None:
    """Whether the list entry exists decides the compensation, so it is a fact the
    plan states only from evidence.

    The seat itself is proved vacant here; what is missing is the entry it lives in.
    """
    from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import SRLinuxHookSeat
    seat = SRLinuxHookSeat("leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")
    plan = _plan(SRL_BASE, SRL_BASE + SRL_HOOK, kinds=SRL,
                 evidence=ApplicationNativeEvidence(srlinux_hooks={seat: None}))
    assert plan.to_ani()["changes"] == []
    assert any("acl interface" in item.why and "unknown" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_sr_linux_binding_key_without_a_subinterface_is_refused_by_name() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
    srl = backend_for("nokia_srlinux")
    try:
        srl.hook_binding(chain="input", ruleset="WEB-IN", table="ipv4",
                         interface="ethernet-1/1")
    except ValueError as exc:
        assert "'<port>.<index>' form" in str(exc), str(exc)
    else:
        raise AssertionError("a key that names no subinterface must be refused")


def test_a_ruleset_only_a_hook_applies_still_finds_its_device() -> None:
    """A base chain can consult a ruleset no zone pair covers.

    Every ownership path to a ruleset went through a zone before this: the device was
    unreachable for exactly the case the hook exists to express.
    """
    ruleset = """
:FWRuleset_agent_MINTED a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "MINTED"@en ; :factKind "configuration" ; :rulesetDefaultAction "drop" .
:HookPolicy_fw_forward-filter-20 a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-20"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookOrder "20"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_agent_MINTED ;
    :policyAppliesAt :OS_VyOS_fw .
:FirewallRule_agent_MINTED_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FWRuleset_agent_MINTED ;
    :fw_order "10"^^xsd:integer ; :fw_action "drop" .
"""
    commands = _ani(_plan(BASE, BASE + ruleset))
    assert "set firewall ipv4 name MINTED default-action drop" in commands, commands
    assert "set firewall ipv4 name MINTED rule 10 action drop" in commands, commands
    assert "set firewall ipv4 forward filter rule 20 jump-target MINTED" in commands
    print("  minted ruleset: device resolved backwards through the hook that applies it")


def test_the_ruleset_exists_before_the_hook_names_it() -> None:
    assert FILTERING_CONTAINER < HOOK_BINDING, (FILTERING_CONTAINER, HOOK_BINDING)
    assert HOOK_RELEASE < FILTERING_CONTAINER, (HOOK_RELEASE, FILTERING_CONTAINER)
    ruleset = """
:FWRuleset_agent_MINTED a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "MINTED"@en ; :factKind "configuration" ; :rulesetDefaultAction "drop" .
:HookPolicy_fw_forward-filter-20 a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-20"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookOrder "20"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_agent_MINTED ;
    :policyAppliesAt :OS_VyOS_fw .
"""
    commands = _ani(_plan(BASE, BASE + ruleset))
    made = commands.index("set firewall ipv4 name MINTED default-action drop")
    named = commands.index("set firewall ipv4 forward filter rule 20 jump-target MINTED")
    assert made < named, commands
    print("  ordering: container first, binding after, release before either")


def test_the_repair_matches_the_harness_own_restore() -> None:
    """The fault this class exists for, undone through the graph.

    `drop_traffic_to_from_subnet` installs a base-chain jump into a guard ruleset, and
    the healthy state has no base-chain hook at all -- so the fault is exactly one
    HookPolicy appearing. The Judge's own restore for it is a single line
    (benchmarks/platforms/containerlab/compiled_topology.py, `delete firewall ipv4 forward
    filter rule 10`), and an agent repairing through the graph has to arrive at the
    same line. Pinned here so a change on either side is visible.
    """
    guard = """
:FWRuleset_fw_IBN-SUBNET-GUARD a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "IBN-SUBNET-GUARD"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "return" .
:HookPolicy_fw_forward-filter-10 a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-10"@en ; :factKind "configuration" ;
    :hookChain "forward" ;
    :hookOrder "10"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_fw_IBN-SUBNET-GUARD ;
    :policyAppliesAt :OS_VyOS_fw .
"""
    plan = _plan(BASE + guard, BASE)
    commands = _ani(plan)
    release = commands.index("delete firewall ipv4 forward filter rule 10")
    vacate = commands.index("delete firewall ipv4 name IBN-SUBNET-GUARD")
    assert release < vacate, commands
    undo = _ani(plan, "rollback_commands")
    recreate = undo.index(
        "set firewall ipv4 name IBN-SUBNET-GUARD default-action return")
    rebind = undo.index(
        "set firewall ipv4 forward filter rule 10 jump-target IBN-SUBNET-GUARD")
    assert recreate < rebind, undo
    print("  drop_traffic: graph repair lands on the Judge's own restore line")


SRL_TWO = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:PhysicalChassis_leaf2 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf2"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ; rdfs:label "leaf1_SRL"@en ;
    :factKind "configuration" ; :hostedOn :PhysicalChassis_leaf1 .
:OS_SRL_leaf2 a :Device, owl:NamedIndividual ; rdfs:label "leaf2_SRL"@en ;
    :factKind "configuration" ; :hostedOn :PhysicalChassis_leaf2 .
:L3_leaf1_e1 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/1.0"@en ;
    :factKind "configuration" ; :l3ManagedBy :OS_SRL_leaf1 .
:L3_leaf1_e2 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/2.0"@en ;
    :factKind "configuration" ; :l3ManagedBy :OS_SRL_leaf1 .
:L3_leaf2_e1 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/1.0"@en ;
    :factKind "configuration" ; :l3ManagedBy :OS_SRL_leaf2 .
:L3_leaf2_e9 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/9.0"@en ;
    :factKind "configuration" ; :l3ManagedBy :OS_SRL_leaf2 .
:FWRuleset_A a :FirewallRuleset, owl:NamedIndividual ; rdfs:label "A-ipv4"@en ;
    :factKind "configuration" ; :rulesetDefaultAction "drop" .
:FWRuleset_B a :FirewallRuleset, owl:NamedIndividual ; rdfs:label "B-ipv4"@en ;
    :factKind "configuration" ; :rulesetDefaultAction "drop" .
"""

#: One individual, so a change to it arrives as MODIFIED. The IRI is deliberately not
#: derived from the seat: a generated hook spells chain, table and rank into its IRI and
#: therefore moves as a removal plus an addition, and it was that shape which let an
#: earlier version of these tests pass without ever entering the branch under test.
SRL_HOOK_AT = """
:HookPolicy_agent a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "{label}"@en ; :factKind "configuration" ;
    :hookChain "input" ;
    :policyUsesRuleset :FWRuleset_{ruleset} ;
    :policyAppliesAt :L3_{iface} .
"""

VYOS_HOOK_AT = """
:HookPolicy_agent a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-{order}"@en ; :factKind "configuration" ;
    :hookChain "forward" ;
    :hookOrder "{order}"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_fw_{ruleset} ;
    :policyAppliesAt :OS_VyOS_fw .
"""


def _modified(before_ttl: str, after_ttl: str, kinds=VYOS):
    """Plan plus the assurance that the hook really arrived as one changed individual."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        delta = diff(before, after)
        hooks = [c for c in delta.changes if ":HookPolicy" in " ".join(c.subject.classes)]
        assert len(hooks) == 1, [c.subject.iri for c in hooks]
        assert hooks[0].kind is ChangeKind.MODIFIED, hooks[0].kind
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            delta, before_ctx, after_ctx,
            application_evidence=fixture_application_evidence(
                before_ctx, after_ctx),
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def test_a_vyos_rank_move_withdraws_the_rule_it_left() -> None:
    plan = _modified(BASE + VYOS_HOOK_AT.format(order=10, ruleset="GUARD"),
                     BASE + VYOS_HOOK_AT.format(order=20, ruleset="GUARD"))
    commands = _ani(plan)
    assert "delete firewall ipv4 forward filter rule 10" in commands, commands
    withdraw = commands.index("delete firewall ipv4 forward filter rule 10")
    install = commands.index("set firewall ipv4 forward filter rule 20 action jump")
    assert install < withdraw, commands
    undo = _ani(plan, "rollback_commands")
    assert "delete firewall ipv4 forward filter rule 20" in undo, undo
    assert undo.count("delete firewall ipv4 forward filter rule 20") == 1, undo
    # Both leaves of the old rule have to come back, not only its target: a jump rule
    # with a target and no action is not a jump.
    assert "set firewall ipv4 forward filter rule 10 action jump" in undo, undo
    assert "set firewall ipv4 forward filter rule 10 jump-target GUARD" in undo, undo
    assert undo.index("set firewall ipv4 forward filter rule 10 action jump") < \
        undo.index("delete firewall ipv4 forward filter rule 20"), undo
    print("  vyos rank move: old rule withdrawn, undo removes the new and rebuilds both leaves")


def test_an_sr_linux_ruleset_change_is_a_different_binding() -> None:
    """A VyOS jump is keyed by rank, an SR Linux binding by the filter it names.

    Rewriting the jump-target in place is right on the first and wrong on the second,
    where the old filter keeps applying until it is withdrawn.
    """
    plan = _modified(SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-A", ruleset="A", iface="leaf1_e1"),
                     SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-B", ruleset="B", iface="leaf1_e1"),
                     kinds={"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"})
    commands = _ani(plan)
    assert commands == [
        "set / acl interface ethernet-1/1.0 input acl-filter B type ipv4",
        "delete / acl interface ethernet-1/1.0 input acl-filter A type ipv4",
    ], commands
    undo = _ani(plan, "rollback_commands")
    assert undo == [
        "set / acl interface ethernet-1/1.0 input acl-filter A type ipv4",
        "delete / acl interface ethernet-1/1.0 input acl-filter B type ipv4",
    ], undo
    print("  sr linux retarget: A withdrawn before B lands, and undone in that order")


def _by_group(plan):
    """Change groups in the order the plan puts them, which ANI reverses to roll back."""
    return [(c["target"], c["commands"], c["rollback_commands"])
            for c in plan.to_ani()["changes"]]


def test_a_hook_that_changed_device_is_refused_as_distributed_work() -> None:
    """`compile.py` already asks for the before side against the before device.

    Withdrawing from here as well aimed that command at the device the hook moved TO,
    which had never carried it, and the rollback installed a binding there that had
    never existed. Both local interface labels are the same here, which is the ordinary
    case on a fabric and the one that used to be refused outright for not being unique.
    """
    plan = _modified(SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-A", ruleset="A", iface="leaf1_e1"),
                     SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-A", ruleset="A", iface="leaf2_e1"),
                     kinds={"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"})
    assert plan.unrepresentable
    assert "cannot span devices" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == []


def test_a_device_move_with_different_local_labels_is_still_refused() -> None:
    plan = _modified(SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-A", ruleset="A", iface="leaf1_e1"),
                     SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/9.0-input-ipv4-A", ruleset="A", iface="leaf2_e9"),
                     kinds={"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"})
    assert plan.unrepresentable
    assert "cannot span devices" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == []


def test_an_sr_linux_interface_move_on_one_device_withdraws_the_old_seat() -> None:
    """The seat changed but the device did not, so this stays inside the emitter."""
    plan = _modified(SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/1.0-input-ipv4-A", ruleset="A", iface="leaf1_e1"),
                     SRL_TWO + SRL_HOOK_AT.format(
                         label="ethernet-1/2.0-input-ipv4-A", ruleset="A", iface="leaf1_e2"),
                     kinds={"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"})
    assert _ani(plan) == [
        "set / acl interface ethernet-1/2.0 interface-ref interface ethernet-1/2",
        "set / acl interface ethernet-1/2.0 interface-ref subinterface 0",
        "set / acl interface ethernet-1/2.0 input acl-filter A type ipv4",
        "delete / acl interface ethernet-1/1.0 input acl-filter A type ipv4",
    ], _ani(plan)
    # The seat it left keeps its entry -- only the filter came off -- so putting the
    # binding back is one line, while the entry the move created goes away whole.
    assert _ani(plan, "rollback_commands") == [
        "set / acl interface ethernet-1/1.0 input acl-filter A type ipv4",
        "delete / acl interface ethernet-1/2.0",
    ], _ani(plan, "rollback_commands")
    print("  sr interface move on one device: exact order forward and back")


def test_retargeting_in_place_is_not_treated_as_a_move() -> None:
    """The case that already worked has to keep working."""
    commands = _ani(_modified(BASE + VYOS_HOOK_AT.format(order=10, ruleset="GUARD"),
                              BASE + VYOS_HOOK_AT.format(order=10, ruleset="OTHER")))
    assert not any(line.startswith("delete") for line in commands), commands
    assert "set firewall ipv4 forward filter rule 10 jump-target OTHER" in commands
    print("  same seat: retargeted in place, nothing withdrawn")


def test_stated_table_beats_the_label_it_was_recovered_from() -> None:
    """`:hookTable` is read, and it wins over the split of the hook's name.

    The recovery exists because the table used to reach the graph only inside the
    hook's identity. It is right whenever the generator built that identity as
    chain-table-rank and wrong the moment anything else names the hook, and
    nothing in the label says which case it is in. So the stated value is taken
    without consulting it.
    """
    hook = HOOK.replace(':hookChain "forward" ;',
                        ':hookChain "forward" ; :hookTable "filter" ;')
    # The label recovers 'raw', the property states 'filter': whichever the plan
    # names is the one this compiler believed.
    hook = hook.replace('"forward-filter-10"@en', '"forward-raw-10"@en')
    commands = _ani(_plan(BASE, BASE + hook.format(ruleset="GUARD")))
    assert any("filter" in line for line in commands), commands
    assert not any(" raw " in line for line in commands), commands
    print("  hookTable: the stated table is used, not the one split from the name")


def test_a_graph_without_the_property_still_splits_the_label() -> None:
    """Graphs generated before `:hookTable` existed must keep compiling.

    Every stored episode graph is one of those, so dropping the fallback the day
    the property landed would strand them all.
    """
    commands = _ani(_plan(BASE, BASE + HOOK.format(ruleset="GUARD")))
    assert any("filter" in line for line in commands), commands
    print("  no hookTable: the label fallback still recovers the table")


def test_an_empty_table_is_refused_rather_than_recovered() -> None:
    """Presence decides the fallback, not truthiness.

    An empty literal is a graph saying the table IS the empty string. Reading it
    as "nothing stated" answers a stated question with a guess, and the guess
    comes from the hook's name, which is the thing the property replaced.
    """
    hook = HOOK.replace(':hookChain "forward" ;',
                        ':hookChain "forward" ; :hookTable "" ;')
    plan = _plan(BASE, BASE + hook.format(ruleset="GUARD"))
    assert plan.unrepresentable, "an empty table must not fall through to the label"
    assert "unsafe hook table ''" in plan.unrepresentable[0].why
    print("  hookTable empty: refused, not silently recovered from the name")


def test_a_table_the_chain_does_not_hold_is_refused() -> None:
    """`:hookTable` has no closed vocabulary in SHACL, so the backend checks it.

    Deliberately open in the ontology, because VyOS names a processing stage and
    SR Linux an address family and their union would validate nonsense. What is
    left is that an unchecked value reaches the device as
    `set firewall ipv4 forward bogus rule 10` and fails the batch at commit.
    """
    hook = HOOK.replace(':hookChain "forward" ;',
                        ':hookChain "forward" ; :hookTable "bogus" ;')
    plan = _plan(BASE, BASE + hook.format(ruleset="GUARD"))
    assert plan.unrepresentable, "a table the chain does not hold must not be sent"
    assert "holds no 'bogus' table" in plan.unrepresentable[0].why
    # 'raw' exists on VyOS but not under forward: the check is the pair, not a
    # list of table names.
    raw = HOOK.replace(':hookChain "forward" ;',
                       ':hookChain "forward" ; :hookTable "raw" ;')
    assert _plan(BASE, BASE + raw.format(ruleset="GUARD")).unrepresentable
    print("  hookTable bogus and forward/raw: both refused by the chain-table pair")


def test_srlinux_binds_the_family_the_graph_states() -> None:
    """On SR Linux the property is the ACL family, and it addresses the binding.

    Hard-coded to ipv4, a hook rebound to the ipv6 filter rendered the same line
    on both sides: the rekey looked like a no-op, the old binding stayed, and the
    device enforced both.
    """
    v6 = SRL_HOOK.replace(':hookChain "input" ;',
                          ':hookChain "input" ; :hookTable "ipv6" ;')
    v6_base = SRL_BASE.replace("WEB-IN-ipv4", "WEB-IN-ipv6")
    commands = _ani(_plan(v6_base, v6_base + v6, SRL))
    assert commands == [
        "set / acl interface ethernet-1/1.0 interface-ref interface ethernet-1/1",
        "set / acl interface ethernet-1/1.0 interface-ref subinterface 0",
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv6",
    ], commands

    # And the family change withdraws what it replaces.
    v4 = SRL_HOOK.replace(':hookChain "input" ;',
                          ':hookChain "input" ; :hookTable "ipv4" ;')
    v6_ruleset = """
:FWRuleset_leaf1_WEB-IN-v6 a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "WEB-IN-ipv6"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""
    dual_base = SRL_BASE + v6_ruleset
    v6 = v6.replace(
        ":FWRuleset_leaf1_WEB-IN", ":FWRuleset_leaf1_WEB-IN-v6")
    plan = _plan(dual_base + v4, dual_base + v6, SRL)
    forward = _ani(plan)
    assert forward == [
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv6",
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ], forward
    back = _ani(plan, "rollback_commands")
    assert back == [
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv6",
    ], back
    print("  srlinux family: stated, and a rekey withdraws the old binding")


def test_srlinux_refuses_a_family_it_has_no_filter_type_for() -> None:
    bad = SRL_HOOK.replace(':hookChain "input" ;',
                           ':hookChain "input" ; :hookTable "filter" ;')
    plan = _plan(SRL_BASE, SRL_BASE + bad, SRL)
    assert plan.unrepresentable, "a netfilter table name is not an ACL family"
    assert "does not prove a native filter name" in plan.unrepresentable[0].why
    print("  srlinux family: a VyOS table name is refused, not passed through")


if __name__ == "__main__":
    test_base_chain_jump_is_written_in_both_leaves()
    test_removal_withdraws_once_and_rebuilds_completely()
    test_retargeting_a_hook_restores_the_ruleset_it_used_to_apply()
    test_a_hook_whose_table_the_label_does_not_carry_is_refused()
    test_the_chain_itself_writes_its_default_not_a_phantom_jump()
    test_sr_linux_binds_the_filter_to_its_interface()
    test_a_ruleset_only_a_hook_applies_still_finds_its_device()
    test_the_ruleset_exists_before_the_hook_names_it()
    test_the_repair_matches_the_harness_own_restore()
    test_a_vyos_rank_move_withdraws_the_rule_it_left()
    test_an_sr_linux_ruleset_change_is_a_different_binding()
    test_a_hook_that_changed_device_is_refused_as_distributed_work()
    test_a_device_move_with_different_local_labels_is_still_refused()
    test_an_sr_linux_interface_move_on_one_device_withdraws_the_old_seat()
    test_retargeting_in_place_is_not_treated_as_a_move()
    test_stated_table_beats_the_label_it_was_recovered_from()
    test_a_graph_without_the_property_still_splits_the_label()
    test_an_empty_table_is_refused_rather_than_recovered()
    test_a_table_the_chain_does_not_hold_is_refused()
    test_srlinux_binds_the_family_the_graph_states()
    test_srlinux_refuses_a_family_it_has_no_filter_type_for()
    print("\nhook policy: every check passed")


def test_sr_linux_full_render_creates_and_binds_the_same_native_filter() -> None:
    """The full render (compare/full modes) goes through the hook emitter, not the
    delta reconciler: the filter it creates and the filter it binds must be the one
    native object, spelled from the parser's `<name>-<type>` label."""
    from rdflib import Graph
    from sut.KG_sparql_full.graph_management.kg2network import render
    graph = Graph()
    # An ACL accepts what no entry matches, so only an "accept" default renders.
    graph.parse(data=SRL_BASE.replace(':rulesetDefaultAction "drop"',
                                      ':rulesetDefaultAction "accept"') + SRL_HOOK,
                format="turtle")
    plan = render(graph, GraphContext(graph, kinds=SRL))
    assert plan.unrepresentable == [], plan.unrepresentable
    lines = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert "set / acl acl-filter WEB-IN type ipv4" in lines, lines
    assert "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4" in lines, lines
    assert not any("WEB-IN-ipv4" in line for line in lines), lines


def test_sr_linux_hook_of_another_family_than_its_ruleset_is_refused() -> None:
    from rdflib import Graph
    from sut.KG_sparql_full.graph_management.kg2network import render
    graph = Graph()
    graph.parse(data=SRL_BASE + SRL_HOOK.replace(
        ':hookChain "input" ;', ':hookChain "input" ; :hookTable "ipv6" ;'), format="turtle")
    plan = render(graph, GraphContext(graph, kinds=SRL))
    assert not any("acl interface" in line for change in plan.to_ani()["changes"]
                   for line in change["commands"])
    assert any("of family ipv4 on the ipv6 table" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable
