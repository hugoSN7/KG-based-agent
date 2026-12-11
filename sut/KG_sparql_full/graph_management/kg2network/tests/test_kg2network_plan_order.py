"""A plan's bands state an order, and the payload has to keep it.

`to_ani` used to emit one group per target, which collapsed everything a device does
into one place regardless of which band it was sorted into. A plan that enables an
interface on one device, releases a binding on another and then binds on the first came
out with the bind before the release, and the rollback restored the old binding before
removing the new one. `ContainerLabANI.update_config` walks the change list in order and
resolves the target per entry, and `rollback_config` reverses the list, so a target
appearing more than once is what preserves the order the bands stated.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import (Command, NativeCommit, NativeMutation, NativeSeat,
                              Plan)  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import INTERFACE, HOOK_BINDING, HOOK_RELEASE  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_admin_evidence,
)

SRL = {"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"}

BASE = """\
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
:FWRuleset_A a :FirewallRuleset, owl:NamedIndividual ; rdfs:label "A-ipv4"@en ;
    :factKind "configuration" ; :rulesetDefaultAction "drop" .
"""

DESTINATION = """
:L3_leaf2_e2 a :L3Interface, owl:NamedIndividual ; rdfs:label "ethernet-1/2.0"@en ;
    :factKind "configuration" ; :l3ManagedBy :OS_SRL_leaf2 ;
    :interfaceAdminStatus "{state}" .
"""

HOOK = """
:HookPolicy_x a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "{interface}-input-ipv4-A"@en ; :factKind "configuration" ;
    :hookChain "input" ;
    :policyUsesRuleset :FWRuleset_A ;
    :policyAppliesAt :L3_{node} .
"""


def _application_move_plan(before_ttl: str, after_ttl: str):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=SRL)
        after_ctx = GraphContext(after, kinds=SRL)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            admin_evidence=fixture_admin_evidence(before_ctx, after_ctx))


def test_cross_device_application_is_not_split_across_order_bands() -> None:
    """An interface change cannot make a distributed hook move atomic."""
    plan = _application_move_plan(
        BASE + DESTINATION.format(state="down")
             + HOOK.format(interface="ethernet-1/1.0", node="leaf1_e1"),
        BASE + DESTINATION.format(state="up")
             + HOOK.format(interface="ethernet-1/2.0", node="leaf2_e2"))

    assert any("cannot span devices" in item.why for item in plan.unrepresentable)
    lines = [line for change in plan.to_ani()["changes"]
             for line in change["commands"]]
    assert lines == [
        "set / interface ethernet-1/2 subinterface 0 admin-state enable"]


def test_refused_cross_device_application_acquires_no_rollback() -> None:
    plan = _application_move_plan(
        BASE + DESTINATION.format(state="down")
             + HOOK.format(interface="ethernet-1/1.0", node="leaf1_e1"),
        BASE + DESTINATION.format(state="up")
             + HOOK.format(interface="ethernet-1/2.0", node="leaf2_e2"))

    assert plan.unrepresentable
    payload = plan.to_ani()["changes"]
    assert not any("acl interface" in line for change in payload
                   for line in change["commands"] + change["rollback_commands"])


def test_one_band_on_one_target_is_still_one_group() -> None:
    """Runs must not fragment a plan that was already contiguous."""
    plan = Plan()
    plan.commands = [
        Command(target="leaf1", command="set a", rollback="delete a", reason="x",
                order=INTERFACE),
        Command(target="leaf1", command="set b", rollback="delete b", reason="y",
                order=INTERFACE),
    ]
    changes = plan.to_ani()["changes"]
    assert len(changes) == 1, changes
    assert changes[0]["commands"] == ["set a", "set b"], changes
    assert changes[0]["rollback_commands"] == ["delete b", "delete a"], changes
    print("  contiguous: one run, and it still undoes itself backwards")


def test_linux_commands_are_one_compensable_ani_change_each() -> None:
    plan = Plan(
        commands=[
            Command("edge", "ip link set eth1 up", "ip link set eth1 down",
                    "enable", INTERFACE),
            Command("edge", "ip route replace default via 192.0.2.1",
                    "ip route del default", "route", INTERFACE),
        ],
        target_kinds={"edge": "linux"},
    )
    changes = plan.to_ani()["changes"]
    assert [change["commands"] for change in changes] == [
        ["ip link set eth1 up"],
        ["ip route replace default via 192.0.2.1"],
    ]
    assert [change["rollback_commands"] for change in changes] == [
        ["ip link set eth1 down"], ["ip route del default"]]


def test_a_repeat_within_one_run_is_still_dropped() -> None:
    """Two individuals rendering one line in one band is what the dedup exists for."""
    plan = Plan()
    plan.commands = [
        Command(target="leaf1", command="set a", rollback="delete a", reason="x",
                order=INTERFACE),
        Command(target="leaf1", command="set a", rollback="set a_old", reason="y",
                order=INTERFACE),
    ]
    entry = plan.to_ani()["changes"][0]
    assert entry["commands"] == ["set a"], entry
    assert "set a_old" in entry["rollback_commands"], entry
    print("  dedup: repeat dropped inside a run, its distinct undo kept")


def test_equal_text_on_different_native_seats_is_not_deduplicated() -> None:
    """Command spelling is not the identity of a structured transition."""
    plan = Plan(mutations=[
        NativeMutation(
            target="leaf1", seat=NativeSeat("example", ("seat-a",)),
            forward=("set shared spelling",), rollback=("restore seat-a",),
            reason="seat a changed", order=INTERFACE, provenance=frozenset({":A"})),
        NativeMutation(
            target="leaf1", seat=NativeSeat("example", ("seat-b",)),
            forward=("set shared spelling",), rollback=("restore seat-b",),
            reason="seat b changed", order=INTERFACE, provenance=frozenset({":B"})),
    ])
    entry = plan.to_ani()["changes"][0]
    assert entry["commands"] == ["set shared spelling", "set shared spelling"], entry
    assert entry["rollback_commands"] == ["restore seat-b", "restore seat-a"], entry
    print("  native seats: equal command text survives for two distinct seats")


def test_native_mutation_rollbacks_reverse_blocks_without_reversing_lines() -> None:
    """Undo mutations newest-first, while each independently rendered undo stays whole."""
    first = NativeMutation(
        target="fw", seat=NativeSeat("firewall-rule", ("POLICY", "10")),
        forward=("delete rule 10", "set rule 10 action drop", "set rule 10 protocol udp"),
        rollback=("delete rule 10", "set rule 10 action accept",
                  "set rule 10 protocol tcp"),
        reason="replace rule 10", order=HOOK_BINDING, provenance=frozenset({":Rule_A"}))
    second = NativeMutation(
        target="fw", seat=NativeSeat("firewall-rule", ("POLICY", "20")),
        forward=("delete rule 20", "set rule 20 action accept"),
        rollback=("delete rule 20", "set rule 20 action drop",
                  "set rule 20 protocol udp"),
        reason="replace rule 20", order=HOOK_BINDING, provenance=frozenset({":Rule_B"}))

    entry = Plan(mutations=[first, second]).to_ani()["changes"][0]
    assert entry["commands"] == list(first.forward + second.forward), entry
    assert entry["rollback_commands"] == list(second.rollback + first.rollback), entry
    print("  native rollback: blocks reverse, lines inside each block do not")


def test_native_mutations_keep_a_b_a_target_runs() -> None:
    """Atomic units still participate in the same globally ordered target stream."""
    plan = Plan(mutations=[
        NativeMutation(
            target="leaf-a", seat=NativeSeat("interface-admin", ("ethernet-1/1",)),
            forward=("enable a",), rollback=("disable a",), reason="enable",
            order=INTERFACE),
        NativeMutation(
            target="leaf-b", seat=NativeSeat("hook", ("old",)),
            forward=("release b",), rollback=("restore b",), reason="release",
            order=HOOK_RELEASE),
        NativeMutation(
            target="leaf-a", seat=NativeSeat("hook", ("new",)),
            forward=("bind a",), rollback=("unbind a",), reason="bind",
            order=HOOK_BINDING),
    ])
    changes = plan.to_ani()["changes"]
    assert [entry["target"] for entry in changes] == ["leaf-a", "leaf-b", "leaf-a"], \
        changes
    assert [entry["commands"] for entry in changes] == [
        ["enable a"], ["release b"], ["bind a"]], changes
    print("  native runs: global ordering preserves target A, B, A")


def test_native_commit_affinity_prevents_a_b_a_split() -> None:
    """A combined candidate stays one commit even when B's band falls inside it."""
    membership = NativeMutation(
        target="leaf-a", seat=NativeSeat("zone-membership", ("A", "eth2")),
        forward=("join eth2 to A",), rollback=("remove eth2 from A",),
        reason="new member", order=38)
    binding = NativeMutation(
        target="leaf-a", seat=NativeSeat("zone-binding", ("A", "B")),
        forward=("bind A to B",), rollback=("unbind A from B",),
        reason="new binding", order=41)
    between = NativeMutation(
        target="leaf-b", seat=NativeSeat("firewall-rule", ("R", "10")),
        forward=("change B rule",), rollback=("restore B rule",),
        reason="independent rule", order=40)
    plan = Plan(
        mutations=[between],
        commits=[NativeCommit(
            target="leaf-a", mutations=(membership, binding),
            reason="zone candidate must validate as a whole", order=38)],
    )

    changes = plan.to_ani()["changes"]
    assert [entry["target"] for entry in changes] == ["leaf-a", "leaf-b"], changes
    assert changes[0]["commands"] == ["join eth2 to A", "bind A to B"], changes
    assert changes[0]["rollback_commands"] == [
        "unbind A from B", "remove eth2 from A"], changes
    print("  commit affinity: dependent A mutations survive an intervening B band")


def test_mixed_plan_keeps_legacy_dedup_out_of_native_mutations() -> None:
    """A migrated seat is never swallowed by a coincident legacy line."""
    plan = Plan(
        commands=[
            Command(target="leaf1", command="set same", rollback="legacy undo",
                    reason="legacy", order=INTERFACE),
            Command(target="leaf1", command="set same", rollback="legacy undo",
                    reason="legacy duplicate", order=INTERFACE),
        ],
        mutations=[NativeMutation(
            target="leaf1", seat=NativeSeat("migrated", ("seat",)),
            forward=("set same",), rollback=("native undo one", "native undo two"),
            reason="native", order=INTERFACE,
        )],
    )
    entry = plan.to_ani()["changes"][0]
    assert entry["commands"] == ["set same", "set same"], entry
    assert entry["rollback_commands"] == [
        "native undo one", "native undo two", "legacy undo"], entry
    print("  mixed plan: legacy repeats dedup, native block remains isolated")


def test_the_bands_this_relies_on_are_ordered() -> None:
    assert INTERFACE < HOOK_RELEASE < HOOK_BINDING, (INTERFACE, HOOK_RELEASE, HOOK_BINDING)
    print("  bands: interface, then release, then bind")


if __name__ == "__main__":
    test_cross_device_application_is_not_split_across_order_bands()
    test_refused_cross_device_application_acquires_no_rollback()
    test_one_band_on_one_target_is_still_one_group()
    test_a_repeat_within_one_run_is_still_dropped()
    test_equal_text_on_different_native_seats_is_not_deduplicated()
    test_native_mutation_rollbacks_reverse_blocks_without_reversing_lines()
    test_native_mutations_keep_a_b_a_target_runs()
    test_native_commit_affinity_prevents_a_b_a_split()
    test_mixed_plan_keeps_legacy_dedup_out_of_native_mutations()
    test_the_bands_this_relies_on_are_ordered()
    print("\nplan order: every check passed")
