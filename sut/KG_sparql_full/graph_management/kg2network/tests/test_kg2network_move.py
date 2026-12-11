"""Telling a native no-op apart from an individual moving to another device.

`compile_delta` renders a MODIFIED individual against each graph, and when the
forward lands on a device the before side did not, it replays the previous
rendering as a removal so the individual does not stay configured on the device
it left. That inference reads the command targets, and command targets cannot
answer the question when the forward is EMPTY, which happens for two opposite
reasons:

  - the change needs no command. Two interfaces swapping labels inside one zone
    move no membership: the zone holds names, its member set is unchanged, and
    every emitter correctly renders nothing. Read as a move, this replayed a
    removal that InterfaceEmitter refuses, and a rename came back as "removing an
    interface is not a change this compiler expresses".
  - the individual really moved, onto a device that needs no command. An
    interface managed by another OS after the change, with no admin status
    stated there, is the case: nothing to install on the new device, and the old
    device is still carrying the state.

So ownership decides when the projection is empty. Ownership alone is not enough
either: AddressEmitter resolves a literal attachment through its interface and
emits to a device `device_of` cannot name from the address, so a nonempty
forward still decides by its targets.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_zone_membership_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_device_state import _assert_round_trip, _zone_key  # noqa: E402

SRL = {"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:PhysicalChassis_leaf2 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf2"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:OS_SRL_leaf2 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf2_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf2 .
"""

INTERFACE = """
:L3_agent a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/9.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_{device}{admin} .
"""

UP = ' ;\n    :interfaceAdminStatus "up"'


def _plan(before_ttl: str, after_ttl: str, kinds=SRL):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            zone_membership_evidence=fixture_zone_membership_evidence(
                before_ctx, after_ctx))


def _interface(device: str, admin: str = UP) -> str:
    return BASE + INTERFACE.format(device=device, admin=admin)


def _assert_no_output(plan) -> None:
    """No legacy command, native mutation, or dropped compensation may hide here."""
    assert plan.commands == [], plan.commands
    assert plan.mutations == [], plan.mutations
    assert plan.to_ani() == {"changes": []}, plan.to_ani()


def _assert_interface_move_refused(plan) -> None:
    assert plan.unrepresentable, "the native admin state cannot disappear silently"
    assert {item.iri for item in plan.unrepresentable} == {":L3_agent"}, \
        plan.unrepresentable
    assert all("removing an interface" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    _assert_no_output(plan)


def test_move_with_an_empty_forward_is_still_a_move() -> None:
    """The new device needs no command; the old one must not be left holding it.

    Silence here is the failure mode: the state stays on leaf1, the graph says
    leaf2, and nothing in the plan says the compiler could not express it. The
    refusal is the honest answer -- moving an interface between chassis is not a
    change this compiler has commands for -- and it is what makes the gap
    visible in the run's Unrepresentable list.
    """
    plan = _plan(_interface("leaf1"), _interface("leaf2", admin=""))
    _assert_interface_move_refused(plan)
    print("  empty forward, owner changed: refused rather than silently dropped")


def test_move_with_a_nonempty_forward_is_a_move() -> None:
    plan = _plan(_interface("leaf1"), _interface("leaf2"))
    _assert_interface_move_refused(plan)
    print("  nonempty forward, owner changed: still detected")


def test_no_change_at_all_is_not_a_move() -> None:
    plan = _plan(_interface("leaf1"), _interface("leaf1"))
    assert plan.unrepresentable == [], plan.unrepresentable
    _assert_no_output(plan)
    print("  same owner, nothing changed: no commands, no refusal")


def test_a_native_noop_on_one_device_is_not_a_move() -> None:
    """The label swap: every emitter renders nothing and the owner is unchanged.

    The before side DOES render -- it is a synthetic ADDED against the previous
    graph -- so the targets say "leaf1 to nothing", which is what the move
    inference used to read as a departure.
    """
    zone_swap = """
:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
:SecurityZone_fw_UPLINK a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "UPLINK"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw .
:L3_fw_a a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{a}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw ;
    :interfacePartOfZone :SecurityZone_fw_UPLINK .
:L3_fw_b a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{b}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw ;
    :interfacePartOfZone :SecurityZone_fw_UPLINK .
"""
    prefixes = "".join(line for line in BASE.splitlines(keepends=True)
                       if line.startswith("@prefix"))
    plan = _plan(prefixes + zone_swap.format(a="eth1.30", b="eth2.30"),
                 prefixes + zone_swap.format(a="eth2.30", b="eth1.30"),
                 kinds={"fw": "vyos"})
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    _assert_no_output(plan)
    print("  same owner, empty forward: a native no-op, not a departure")


VYOS_MOVES = {"fw-a": "vyos", "fw-z": "vyos"}

ZONE_MOVE_BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_fw-a a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw-a"@en ; :factKind "configuration" .
:PhysicalChassis_fw-z a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw-z"@en ; :factKind "configuration" .
:OS_VyOS_fw-a a :Device, owl:NamedIndividual ;
    rdfs:label "fw-a_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw-a .
:OS_VyOS_fw-z a :Device, owl:NamedIndividual ;
    rdfs:label "fw-z_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw-z .
:SecurityZone_fw-a_TRUST a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "TRUST"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw-a .
:SecurityZone_fw-z_TRUST a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "TRUST"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw-z .
:L3_fw-a_anchor a :L3Interface, owl:NamedIndividual ;
    rdfs:label "anchor-a"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-a ;
    :interfacePartOfZone :SecurityZone_fw-a_TRUST .
:L3_fw-z_anchor a :L3Interface, owl:NamedIndividual ;
    rdfs:label "anchor-z"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-z ;
    :interfacePartOfZone :SecurityZone_fw-z_TRUST .
"""

ZONE_MOVED = """
:L3_agent_moved a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth9"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_{device} ;
    :interfacePartOfZone :SecurityZone_{device}_TRUST .
"""


def _zone_graph(device: str) -> str:
    return ZONE_MOVE_BASE + ZONE_MOVED.format(device=device)


def _zone_move(source: str, target: str) -> None:
    """One native member migrates devices; target-name sorting is irrelevant."""
    plan = _plan(_zone_graph(source), _zone_graph(target), VYOS_MOVES)
    source_key, target_key = (_zone_key(source, "TRUST"),
                              _zone_key(target, "TRUST"))
    anchors = {"fw-a": "anchor-a", "fw-z": "anchor-z"}
    start = {
        _zone_key("fw-a", "TRUST"): {anchors["fw-a"]},
        _zone_key("fw-z", "TRUST"): {anchors["fw-z"]},
    }
    start[source_key].add("eth9")
    expected = {key: set(value) for key, value in start.items()}
    expected[source_key].discard("eth9")
    expected[target_key].add("eth9")
    changes = _assert_round_trip(
        f"zone member move {source}->{target}: both devices reconciled",
        plan, start, expected)
    forward = [(change["target"], line) for change in changes
               for line in change["commands"]]
    rollback = [(change["target"], line) for change in reversed(changes)
                for line in change["rollback_commands"]]
    install = "set firewall zone TRUST interface eth9"
    release = "delete firewall zone TRUST interface eth9"
    assert forward == [(target, install), (source, release)], forward
    assert rollback == [(source, install), (target, release)], rollback


def test_zone_member_moves_from_lexically_first_to_last_device() -> None:
    _zone_move("fw-a", "fw-z")


def test_zone_member_moves_from_lexically_last_to_first_device() -> None:
    _zone_move("fw-z", "fw-a")


if __name__ == "__main__":
    test_move_with_an_empty_forward_is_still_a_move()
    test_move_with_a_nonempty_forward_is_a_move()
    test_no_change_at_all_is_not_a_move()
    test_a_native_noop_on_one_device_is_not_a_move()
    test_zone_member_moves_from_lexically_first_to_last_device()
    test_zone_member_moves_from_lexically_last_to_first_device()
    print("\ndevice move: every check passed")
