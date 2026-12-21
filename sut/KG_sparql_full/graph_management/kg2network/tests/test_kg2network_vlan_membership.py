"""VLAN membership compiles to the port's native binding, judged on live evidence.

baseV2 states membership on the port, and the predicate carries the mode:
``<L2 port> :accessVlan :VLANid_n`` (untagged) or ``:trunkAllowedVlan`` (tagged).
The port's live tagging mode must agree with the stated one. Forward lines are
byte-compared against the sme01-vlan healthy state.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.vlan_evidence_fixture import fixture_vlan_evidence  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.vlan_reconcile import VlanSeat  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[5]
HEALTHY = REPO_ROOT / "benchmarks/testbeds/containerlab/sme01-vlan/states/healthy.json"

HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRLinux"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:L2_leaf1_e1 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_leaf1 .
:L2_leaf1_e10 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/10"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_leaf1 .
:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
:L2_fw_eth1 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_fw .
"""

#: Ports the graph states as trunks; every other member is an access port.
TRUNK_PORTS = frozenset({"L2_leaf1_e1", "L2_fw_eth1", "L2_sw_Po1"})


def vlan(number: int, *members: str) -> str:
    """A VLAN and its members, each stated on the port with the predicate of its mode."""
    ports = "".join(
        f':{member} :{"trunkAllowedVlan" if member in TRUNK_PORTS else "accessVlan"}'
        f' :VLANid_{number} .\n' for member in members)
    return (f':VLANid_{number} a :VLANid, owl:NamedIndividual ;\n'
            f'    rdfs:label "{number}"@en ; :factKind "configuration" ;\n'
            f'    :vlanNumber {number} .\n' + ports)

KINDS = {"leaf1": "nokia_srlinux", "fw": "vyos"}
TRUNKS = frozenset({("leaf1", "ethernet-1/1"), ("fw", "eth1")})


def _plan(before_ttl: str, after_ttl: str, **evidence_kwargs):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        old_ctx, new_ctx = GraphContext(before, kinds=KINDS), GraphContext(after, kinds=KINDS)
        evidence = fixture_vlan_evidence(old_ctx, new_ctx, tagged_ports=TRUNKS, **evidence_kwargs)
        return compile_delta(diff(before, after), old_ctx, new_ctx,
                             vlan_membership_evidence=evidence)


def _changes(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return plan.to_ani()["changes"]


def _healthy_lines() -> set[str]:
    return set(_walk(json.loads(HEALTHY.read_text(encoding="utf-8"))))


def _walk(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_trunk_join_matches_the_healthy_state_byte_for_byte():
    before = HEADER + vlan(20, "L2_leaf1_e10")
    after = HEADER + vlan(20, "L2_leaf1_e10", "L2_leaf1_e1")
    changes = _changes(_plan(before, after))
    assert len(changes) == 1 and changes[0]["target"] == "leaf1"
    forward = changes[0]["commands"]
    assert forward == [
        "set / interface ethernet-1/1 subinterface 20 type bridged",
        "set / interface ethernet-1/1 subinterface 20 admin-state enable",
        "set / interface ethernet-1/1 subinterface 20 vlan encap single-tagged vlan-id 20",
        "set / network-instance vlan20 interface ethernet-1/1.20",
    ]
    assert set(forward) <= _healthy_lines(), "every forward line must be a shipped healthy-state line"
    assert changes[0]["rollback_commands"] == [
        "delete / network-instance vlan20 interface ethernet-1/1.20",
        "delete / interface ethernet-1/1 subinterface 20",
    ]


def test_access_port_moves_vlans_by_leaving_before_joining():
    before = HEADER + vlan(10, "L2_leaf1_e10") + vlan(20, "L2_leaf1_e1")
    after = HEADER + vlan(10) + vlan(20, "L2_leaf1_e1", "L2_leaf1_e10")
    changes = _changes(_plan(before, after))
    # Same device, contiguous bands: one candidate commit, leave (band 11) first.
    assert len(changes) == 1 and changes[0]["target"] == "leaf1"
    assert changes[0]["commands"] == [
        "delete / network-instance vlan10 interface ethernet-1/10.0",
        "delete / interface ethernet-1/10 subinterface 0",
        "set / interface ethernet-1/10 subinterface 0 type bridged",
        "set / interface ethernet-1/10 subinterface 0 admin-state enable",
        "set / network-instance vlan20 interface ethernet-1/10.0",
    ], "subinterface 0 can sit in one mac-vrf at a time: leave first, then join"
    assert changes[0]["commands"][2] in _healthy_lines()
    # Rollback undoes the join first, then restores the old binding.
    assert changes[0]["rollback_commands"] == [
        "delete / network-instance vlan20 interface ethernet-1/10.0",
        "delete / interface ethernet-1/10 subinterface 0",
        "set / interface ethernet-1/10 subinterface 0 type bridged",
        "set / interface ethernet-1/10 subinterface 0 admin-state enable",
        "set / network-instance vlan10 interface ethernet-1/10.0",
    ]


def test_without_live_evidence_the_move_refuses_by_name():
    before = HEADER + vlan(20, "L2_leaf1_e10")
    after = HEADER + vlan(20, "L2_leaf1_e10", "L2_leaf1_e1")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before, encoding="utf-8")
        (base / "a.ttl").write_text(after, encoding="utf-8")
        b, a = load(base / "b.ttl"), load(base / "a.ttl")
        plan = compile_delta(diff(b, a), GraphContext(b, kinds=KINDS), GraphContext(a, kinds=KINDS))
    assert not plan.mutations and not plan.commands
    assert any("ethernet-1/1" in u.why and "VLAN 20" in u.why and "unknown" in u.why
               for u in plan.unrepresentable), plan.unrepresentable


def test_joining_a_vlan_the_device_does_not_have_refuses():
    before = HEADER + vlan(30)
    after = HEADER + vlan(30, "L2_leaf1_e1")
    plan = _plan(before, after, missing_vlans=frozenset({("leaf1", 30)}))
    assert not plan.mutations
    assert any("no mac-vrf vlan30" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_vlan_lifecycle_is_refused_not_compiled():
    before = HEADER + vlan(20, "L2_leaf1_e1")
    after = HEADER + vlan(20, "L2_leaf1_e1") + vlan(40, "L2_leaf1_e10")
    plan = _plan(before, after)
    assert not plan.mutations
    assert any("VLAN lifecycle" in u.why and "creating" in u.why for u in plan.unrepresentable), plan.unrepresentable

    plan = _plan(after, before)
    assert not plan.mutations
    assert any("VLAN lifecycle" in u.why and "deleting" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_vyos_vif_join_and_leave_and_occupied_refusal():
    before = HEADER + vlan(10, "L2_leaf1_e10")
    after = HEADER + vlan(10, "L2_leaf1_e10", "L2_fw_eth1")
    changes = _changes(_plan(before, after))
    assert changes == [{
        **changes[0],
        "target": "fw",
        "commands": ["set interfaces ethernet eth1 vif 10"],
        "rollback_commands": ["delete interfaces ethernet eth1 vif 10"],
    }]
    changes = _changes(_plan(after, before))
    assert changes[0]["commands"] == ["delete interfaces ethernet eth1 vif 10"]
    plan = _plan(after, before, occupied=frozenset({VlanSeat("fw", "eth1", 10)}))
    assert not plan.mutations
    assert any("still carries configuration" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_a_port_already_in_the_vlan_is_a_native_no_op_not_a_destructive_add():
    before = HEADER + vlan(20, "L2_leaf1_e10")
    after = HEADER + vlan(20, "L2_leaf1_e10", "L2_leaf1_e1")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before, encoding="utf-8")
        (base / "a.ttl").write_text(after, encoding="utf-8")
        b, a = load(base / "b.ttl"), load(base / "a.ttl")
        old_ctx, new_ctx = GraphContext(b, kinds=KINDS), GraphContext(a, kinds=KINDS)
        evidence = fixture_vlan_evidence(old_ctx, new_ctx, tagged_ports=TRUNKS)
        seat = VlanSeat("leaf1", "ethernet-1/1", 20)
        already = {**evidence.memberships, seat: evidence.memberships[seat].__class__(
            present=True, vlan_exists=True, tagged=True)}
        plan = compile_delta(diff(b, a), old_ctx, new_ctx,
                             vlan_membership_evidence=evidence.__class__(memberships=already))
    assert plan.unrepresentable == [] and plan.mutations == []


def test_a_port_mode_change_is_refused_where_the_platform_does_not_write_one():
    """SR Linux carries a port's mode in its subinterfaces and `vlan-tagging`, which no
    backend method writes: the mode change and the memberships stated with it refuse."""
    before = HEADER + vlan(10, "L2_leaf1_e10") + ':L2_leaf1_e10 :interfaceMode "access" .\n'
    after = (HEADER + vlan(10) + ':L2_leaf1_e10 :interfaceMode "trunk" ; '
             ':trunkAllowedVlan :VLANid_10 .\n')
    plan = _plan(before, after)
    assert plan.mutations == []
    assert [item.why for item in plan.unrepresentable] == [
        "platform 'nokia_srlinux' does not write a port's mode: ethernet-1/10 on leaf1 does "
        "not become a trunk through the graph"]
