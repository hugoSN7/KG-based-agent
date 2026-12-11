"""What the device is left holding, and whether the rollback puts it back.

Every other test in this directory asserts on the command list. That is the
right unit for spelling and for ordering, and it is the wrong one for a node the
device holds as a SET, because presence of a command says nothing about what the
set contains once the batch has run. Two bugs lived exactly in that gap:

  - two interfaces swapping labels under stable IRIs each saw its own seat move
    and emitted `set b; delete a; set a; delete b`. Every command was individually
    correct and the zone came out holding one of the two interfaces.
  - narrowing a rule from `established, related` to `related` emitted `set state
    related` with no clear, because the retraction fired only when the new side
    was empty. The device kept matching both, which is a wider rule than the
    graph describes and the opposite of the edit.

So this file applies the plan to a model of the device and asserts on the state
that results, then applies the rollback and asserts the state is the one it
started from. A plan that reaches the right end state by the wrong route passes;
a plan that ships the right-looking commands and lands somewhere else does not.

The model covers only the native seats the cases below touch -- interface admin
state, zone membership and a rule's connection states -- and the parent delete
that takes a whole node with it. Every seat includes the target device. That is
important even when two devices use the same interface and zone names: applying a
correctly spelled command to the wrong target is still a corrupt plan. It is
deliberately not a device emulator; its job is to tell native-state semantics from
list-of-commands semantics.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_zone import VYOS, _graph, _plan  # noqa: E402

MEMBER = re.compile(r"(set|delete) firewall zone (\S+) interface (\S+)$")
STATE = re.compile(r"(set|delete) firewall ipv4 name (\S+) rule (\d+) state(?: (\S+))?$")
ACTION = re.compile(
    r"(set|delete) firewall ipv4 name (\S+) rule (\d+) action(?: (\S+))?$")
RULE = re.compile(r"delete firewall ipv4 name (\S+) rule (\d+)$")
SR_ADMIN = re.compile(
    r"set / interface (\S+)(?: subinterface (\S+))? admin-state (enable|disable)$")
VYOS_ADMIN = re.compile(
    r"(set|delete) interfaces ethernet (\S+)(?: vif (\S+))? disable$")
LINUX_ADMIN = re.compile(r"ip link set dev (\S+) (up|down)$")


def _copy_state(state: dict) -> dict:
    return {key: set(value) if isinstance(value, set) else value
            for key, value in state.items()}


def _interface_name(base: str, subinterface: str | None) -> str:
    return f"{base}.{subinterface}" if subinterface is not None else base


def _admin_key(target: str, interface: str) -> tuple[str, str, str]:
    return "admin", target, interface


def _zone_key(target: str, zone: str) -> tuple[str, str, str]:
    return "zone", target, zone


def _state_key(target: str, ruleset: str,
               order: str) -> tuple[str, str, str, str]:
    return "state", target, ruleset, order


def _action_key(target: str, ruleset: str,
                order: str) -> tuple[str, str, str, str]:
    return "action", target, ruleset, order


def _apply_line(state: dict, target: str, line: str) -> bool:
    """Apply one supported native line to the device named by its ANI group."""
    found = SR_ADMIN.match(line)
    if found:
        interface, subinterface, value = found.groups()
        state[_admin_key(target, _interface_name(interface, subinterface))] = value
        return True
    found = VYOS_ADMIN.match(line)
    if found:
        op, interface, subinterface = found.groups()
        state[_admin_key(target, _interface_name(interface, subinterface))] = \
            "disable" if op == "set" else "enable"
        return True
    found = LINUX_ADMIN.match(line)
    if found:
        interface, value = found.groups()
        state[_admin_key(target, interface)] = \
            "enable" if value == "up" else "disable"
        return True
    found = MEMBER.match(line)
    if found:
        op, zone, interface = found.groups()
        seats = state.setdefault(_zone_key(target, zone), set())
        seats.add(interface) if op == "set" else seats.discard(interface)
        return True
    found = STATE.match(line)
    if found:
        op, ruleset, order, value = found.groups()
        states = state.setdefault(_state_key(target, ruleset, order), set())
        if op == "delete" and value is None:
            # `delete ... rule N state` takes the node and every value under it;
            # there is no per-value delete in this path.
            states.clear()
        elif op == "set":
            states.add(value)
        else:
            states.discard(value)
        return True
    found = ACTION.match(line)
    if found:
        op, ruleset, order, value = found.groups()
        key = _action_key(target, ruleset, order)
        if op == "set" and value is not None:
            state[key] = value
        else:
            state.pop(key, None)
        return True
    found = RULE.match(line)
    if found:
        ruleset, order = found.groups()
        state.pop(_state_key(target, ruleset, order), None)
        state.pop(_action_key(target, ruleset, order), None)
        return True
    return False


def _apply_changes(state: dict, changes: list[dict], *, rollback: bool = False) -> dict:
    """Apply an ANI payload, including its target and real rollback traversal."""
    out = _copy_state(state)
    stream = reversed(changes) if rollback else changes
    field = "rollback_commands" if rollback else "commands"
    for change in stream:
        for line in change[field]:
            assert _apply_line(out, change["target"], line), \
                f"simulator does not understand {change['target']}: {line}"
    return out


def _occupied(state: dict) -> dict:
    return {key: sorted(value) if isinstance(value, set) else value
            for key, value in state.items() if value}


def _assert_round_trip(name: str, plan, start: dict, expected: dict) -> list[dict]:
    """Assert both halves of the transaction against exact target-aware state."""
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    payload = plan.to_ani()
    assert "dropped_targets" not in payload, payload
    changes = payload["changes"]
    ended = _apply_changes(start, changes)
    assert _occupied(ended) == _occupied(expected), \
        f"{name}: device left holding {_occupied(ended)}, wanted {_occupied(expected)}"
    restored = _apply_changes(ended, changes, rollback=True)
    assert _occupied(restored) == _occupied(start), \
        f"{name}: rollback left {_occupied(restored)}, wanted {_occupied(start)}"
    print(f"  {name}")
    return changes


def _round_trip(name: str, before_ttl: str, after_ttl: str,
                start: dict, expected: dict) -> list[dict]:
    return _assert_round_trip(name, _plan(before_ttl, after_ttl, VYOS),
                              start, expected)


PAIR = """
:L3_fw-int_a a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{a}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_{za} .
:L3_fw-int_b a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{b}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_UPLINK .
"""

RULE_TTL = """
:FWRule_fw-int_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK ;
    :fw_order "10"^^xsd:integer ;
    :fw_action "accept" {states}.
"""

UPLINK = ";\n    :interfacePartOfZone :SecurityZone_fw-int_UPLINK "
FINANCE = _zone_key("fw-int", "FINANCE")
UP = _zone_key("fw-int", "UPLINK")
STATES = _state_key("fw-int", "FINANCE-TO-UPLINK", "10")
RULE_ACTION = _action_key("fw-int", "FINANCE-TO-UPLINK", "10")


def _rule(*states: str) -> str:
    return RULE_TTL.format(
        states="".join(f';\n    :fw_state "{value}" ' for value in states))


def _pair(a: str, b: str, za: str = "FINANCE") -> str:
    return PAIR.format(a=a, b=b, za=za)


def _without_admin(graph: str) -> str:
    """Keep a membership fixture about membership when its interface is renamed."""
    return graph.replace('    :interfaceAdminStatus "up" ', "    ")


ADMIN_KINDS = {"leaf1": "nokia_srlinux"}
ADMIN = _admin_key("leaf1", "ethernet-1/1")
SR_ENABLE = "set / interface ethernet-1/1 admin-state enable"
SR_DISABLE = "set / interface ethernet-1/1 admin-state disable"

ADMIN_GRAPH = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
{l1} a :L1Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :belongsTo :PhysicalChassis_leaf1{l1_status} .
{l2} a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_SRL_leaf1{l2_status} .
"""

DUPLICATE_ZONE_MEMBER = """
:L3_fw-int_alias a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1.30"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_FINANCE .
"""

UNCHANGED_ZONE_MEMBER = """
:L3_fw-int_eth7 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth7"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_FINANCE .
"""

NEW_ZONE = """
:SecurityZone_fw-int_QUARANTINE a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "QUARANTINE"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw-int .
"""

SR_ZONE_GRAPH = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:SecurityZone_leaf1_DMZ a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "DMZ"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_SRL_leaf1 .
:A_admin a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_leaf1 ; :interfaceAdminStatus "{admin}" .
:B_anchor a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_leaf1 ;
    :interfacePartOfZone :SecurityZone_leaf1_DMZ .
:Z_member a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/3"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_leaf1{membership} .
"""


def _status(value: str | None) -> str:
    return (f' ;\n    :interfaceAdminStatus "{value}"'
            if value is not None else "")


def _layers(l1: str, l2: str, l1_status: str | None,
            l2_status: str | None) -> str:
    return ADMIN_GRAPH.format(l1=l1, l2=l2,
                              l1_status=_status(l1_status),
                              l2_status=_status(l2_status))


def _alias_round_trip(name: str, l1: str, l2: str) -> list[dict]:
    plan = _plan(_layers(l1, l2, "down", None),
                 _layers(l1, l2, "up", "up"), ADMIN_KINDS)
    changes = _assert_round_trip(name, plan, {ADMIN: "disable"},
                                 {ADMIN: "enable"})
    forward = [line for change in changes for line in change["commands"]]
    rollback = [line for change in reversed(changes)
                for line in change["rollback_commands"]]
    assert forward == [SR_ENABLE], forward
    assert rollback == [SR_DISABLE], rollback
    return changes


def test_l1_l2_alias_when_asserted_claim_sorts_first() -> None:
    """The stated DOWN claim arrives before the alias with no source value."""
    _alias_round_trip("admin alias: asserted claim first", ":A_l1", ":Z_l2")


def test_l1_l2_alias_when_unstated_claim_sorts_first() -> None:
    """IRI order cannot let a made-up fallback undo override the stated DOWN."""
    _alias_round_trip("admin alias: unstated claim first", ":Z_l1", ":A_l2")


def test_equal_admin_claims_coalesce_to_one_native_mutation() -> None:
    plan = _plan(_layers(":A_l1", ":B_l2", "down", "down"),
                 _layers(":A_l1", ":B_l2", "up", "up"), ADMIN_KINDS)
    changes = _assert_round_trip(
        "admin alias: equal claims coalesce", plan,
        {ADMIN: "disable"}, {ADMIN: "enable"})
    forward = [line for change in changes for line in change["commands"]]
    rollback = [line for change in reversed(changes)
                for line in change["rollback_commands"]]
    assert forward == [SR_ENABLE], forward
    assert rollback == [SR_DISABLE], rollback


def test_conflicting_asserted_admin_states_are_refused() -> None:
    """One native leaf cannot satisfy L1=UP and L2=DOWN simultaneously."""
    plan = _plan(_layers(":A_l1", ":B_l2", "down", "down"),
                 _layers(":A_l1", ":B_l2", "up", "down"), ADMIN_KINDS)
    assert [item.iri for item in plan.unrepresentable] == [":A_l1", ":B_l2"], \
        [(item.iri, item.why) for item in plan.unrepresentable]
    assert all("conflicting values" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    payload = plan.to_ani()
    assert "dropped_targets" not in payload, payload
    changes = payload["changes"]
    assert changes == [], changes
    source = {ADMIN: "disable"}
    ended = _apply_changes(source, changes)
    restored = _apply_changes(ended, changes, rollback=True)
    assert _occupied(ended) == _occupied(source), ended
    assert _occupied(restored) == _occupied(source), restored
    print("  admin alias: conflicting target claims refused atomically")


def test_an_unchanged_occupant_makes_alias_lifecycle_a_native_noop() -> None:
    """Adding or removing a second owner must not mutate the occupied zone seat."""
    one, two = _graph(), _graph() + DUPLICATE_ZONE_MEMBER
    state = {FINANCE: {"eth1.30"}}
    for name, before, after in (
            ("alias added beside unchanged occupant", one, two),
            ("alias removed beside unchanged occupant", two, one)):
        changes = _assert_round_trip(name, _plan(before, after, VYOS), state, state)
        assert changes == [], f"{name}: {changes}"


def test_projection_loss_cannot_remove_an_unchanged_membership() -> None:
    """A malformed, delta-unaffected interface is not authority to edit its seat.

    Since 2026-08-31 a typed-to-bare transition is a diff boundary issue: the
    subject cannot be judged symmetrically, so the plan carries a named refusal
    and the apply boundary withholds the whole plan. Refusing the admin repair
    beside it is the price of not guessing. The membership deletion must still
    never render.
    """
    before = _graph() + UNCHANGED_ZONE_MEMBER
    after = before.replace(
        ":L3_fw-int_eth7 a :L3Interface, owl:NamedIndividual",
        ":L3_fw-int_eth7 a owl:NamedIndividual",
    ).replace(':interfaceAdminStatus "up"', ':interfaceAdminStatus "down"')
    plan = _plan(before, after, VYOS)
    named = [u for u in plan.unrepresentable if u.iri == ":L3_fw-int_eth7"]
    assert named and "could not judge" in named[0].why, plan.unrepresentable
    assert "rdf:type changed" in named[0].why, named[0].why
    assert "delete firewall zone FINANCE interface eth7" not in [
        line for change in plan.to_ani()["changes"] for line in change["commands"]
    ], plan.to_ani()


def test_label_swap_leaves_the_zone_whole() -> None:
    """Two interfaces exchanging names move no membership at all.

    The zone holds names, both names stay in it, and the device has no notion of
    which individual owns which. Per-individual reconciliation reads this as two
    independent seat moves and drops one of them on the floor.
    """
    _round_trip(
        "label swap: the zone keeps both members",
        _graph() + _pair("eth7", "eth8", za="UPLINK"),
        _graph() + _pair("eth8", "eth7", za="UPLINK"),
        {FINANCE: {"eth1.30"}, UP: {"eth7", "eth8"}},
        {FINANCE: {"eth1.30"}, UP: {"eth7", "eth8"}})


def test_rename_moves_the_seat() -> None:
    _round_trip(
        "rename: the zone follows the new name",
        _without_admin(_graph()),
        _without_admin(_graph()).replace('"eth1.30"@en', '"eth2.30"@en'),
        {FINANCE: {"eth1.30"}}, {FINANCE: {"eth2.30"}})


def test_zone_change_moves_the_member() -> None:
    before = _graph() + _pair("eth7", "eth8")
    after = _graph(membership=UPLINK) + _pair("eth7", "eth8")
    plan = _plan(before, after, VYOS)
    assert len(plan.commits) == 1, plan.commits
    changes = _assert_round_trip(
        "zone change: one atomic candidate with exact inverse", plan,
        {FINANCE: {"eth1.30", "eth7"}, UP: {"eth8"}},
        {FINANCE: {"eth7"}, UP: {"eth1.30", "eth8"}})
    membership_changes = [
        change for change in changes
        if any(MEMBER.match(line) for line in change["commands"])
    ]
    assert len(membership_changes) == 1, membership_changes
    assert membership_changes[0]["commands"] == [
        "set firewall zone UPLINK interface eth1.30",
        "delete firewall zone FINANCE interface eth1.30",
    ], membership_changes
    assert membership_changes[0]["rollback_commands"] == [
        "set firewall zone FINANCE interface eth1.30",
        "delete firewall zone UPLINK interface eth1.30",
    ], membership_changes


def test_one_native_interface_cannot_end_in_two_zones() -> None:
    two_zones = (";\n    :interfacePartOfZone :SecurityZone_fw-int_FINANCE ;\n"
                 "    :interfacePartOfZone :SecurityZone_fw-int_UPLINK ")
    plan = _plan(_graph(), _graph(membership=two_zones), VYOS)
    assert plan.unrepresentable, "one native interface cannot occupy two zones"
    assert any("more than one zone" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    assert plan.to_ani()["changes"] == [], plan.to_ani()


def test_membership_cannot_implicitly_create_a_zone_without_exact_inverse() -> None:
    before = _graph() + UNCHANGED_ZONE_MEMBER
    after = _graph(
        membership=";\n    :interfacePartOfZone :SecurityZone_fw-int_QUARANTINE "
    ) + UNCHANGED_ZONE_MEMBER + NEW_ZONE
    plan = _plan(before, after, VYOS)
    assert plan.unrepresentable, "implicit zone creation has no exact rollback"
    assert any("zone lifecycle" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    assert plan.to_ani()["changes"] == [], plan.to_ani()


def test_membership_addition_to_a_source_empty_zone_is_refused() -> None:
    plan = _plan(_graph(membership=""), _graph(), VYOS)
    assert plan.unrepresentable, "rollback would recreate an invalid empty zone"
    assert any("source members" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    assert plan.to_ani()["changes"] == [], plan.to_ani()


def test_backend_failure_is_attributed_to_the_failing_membership_owner() -> None:
    before = SR_ZONE_GRAPH.format(admin="up", membership="")
    after = SR_ZONE_GRAPH.format(
        admin="down",
        membership=";\n    :interfacePartOfZone :SecurityZone_leaf1_DMZ",
    )
    plan = _plan(before, after, ADMIN_KINDS)
    assert [item.iri for item in plan.unrepresentable] == [":Z_member"], [
        (item.iri, item.why) for item in plan.unrepresentable
    ]
    assert "zones are not modelled" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == [], plan.to_ani()


def test_rename_and_zone_change_together() -> None:
    _round_trip(
        "rename + zone change: the old name leaves, the new one arrives elsewhere",
        _without_admin(_graph()) + _pair("eth7", "eth8"),
        _without_admin(_graph(membership=UPLINK)).replace(
            '"eth1.30"@en', '"eth2.30"@en')
        + _pair("eth7", "eth8"),
        {FINANCE: {"eth1.30", "eth7"}, UP: {"eth8"}},
        {FINANCE: {"eth7"}, UP: {"eth2.30", "eth8"}})


def test_leaving_every_zone() -> None:
    _round_trip(
        "unassigned: the seat is vacated and the rollback restores it",
        _graph() + _pair("eth7", "eth8"),
        _graph(membership=" ") + _pair("eth7", "eth8"),
        {FINANCE: {"eth1.30", "eth7"}, UP: {"eth8"}},
        {FINANCE: {"eth7"}, UP: {"eth8"}})


def test_narrowing_the_state_set() -> None:
    """`established, related` down to `related`: the device must match one.

    A `set` on a multi-valued node adds, so the build alone cannot narrow.
    """
    _round_trip(
        "states narrowed: the dropped one is gone from the device",
        _graph(rule=_rule("established", "related")), _graph(rule=_rule("related")),
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept",
         STATES: {"established", "related"}},
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept", STATES: {"related"}})


def test_replacing_the_state_set() -> None:
    _round_trip(
        "states replaced: neither the old value nor a union survives",
        _graph(rule=_rule("established")), _graph(rule=_rule("related")),
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept", STATES: {"established"}},
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept", STATES: {"related"}})


def test_widening_the_state_set() -> None:
    _round_trip(
        "states widened: the added value joins the one already there",
        _graph(rule=_rule("related")), _graph(rule=_rule("established", "related")),
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept", STATES: {"related"}},
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept",
         STATES: {"established", "related"}})


def test_clearing_the_state_set() -> None:
    _round_trip(
        "states cleared: the node is emptied, not left half full",
        _graph(rule=_rule("established", "related")),
        _graph(rule=RULE_TTL.format(states="")),
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept",
         STATES: {"established", "related"}},
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept"})


def test_reinstalling_the_whole_rule() -> None:
    _round_trip(
        "rule reinstalled: it comes back stateful and the undo takes it away",
        _graph(), _graph(rule=_rule("established", "related")),
        {FINANCE: {"eth1.30"}},
        {FINANCE: {"eth1.30"}, RULE_ACTION: "accept",
         STATES: {"established", "related"}})


if __name__ == "__main__":
    test_l1_l2_alias_when_asserted_claim_sorts_first()
    test_l1_l2_alias_when_unstated_claim_sorts_first()
    test_equal_admin_claims_coalesce_to_one_native_mutation()
    test_conflicting_asserted_admin_states_are_refused()
    test_an_unchanged_occupant_makes_alias_lifecycle_a_native_noop()
    test_projection_loss_cannot_remove_an_unchanged_membership()
    test_label_swap_leaves_the_zone_whole()
    test_rename_moves_the_seat()
    test_zone_change_moves_the_member()
    test_one_native_interface_cannot_end_in_two_zones()
    test_membership_cannot_implicitly_create_a_zone_without_exact_inverse()
    test_membership_addition_to_a_source_empty_zone_is_refused()
    test_backend_failure_is_attributed_to_the_failing_membership_owner()
    test_rename_and_zone_change_together()
    test_leaving_every_zone()
    test_narrowing_the_state_set()
    test_replacing_the_state_set()
    test_widening_the_state_set()
    test_clearing_the_state_set()
    test_reinstalling_the_whole_rule()
    print("\ndevice state: every check passed")
