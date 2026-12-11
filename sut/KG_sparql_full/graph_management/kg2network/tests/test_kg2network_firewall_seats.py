"""Firewall rules are reconciled by their native seat, not their RDF identity.

The device has one ruleset called ``R`` and one rule at ``R/N`` regardless of how
many graph IRIs describe either object.  These regressions exercise the resulting
before/after state, including the compensating transaction, rather than accepting a
plausible-looking command list.
"""
from __future__ import annotations

import re
import sys
import tempfile
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)


PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def _device(name: str) -> str:
    return f"""
:PhysicalChassis_{name} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" .
:OS_{name} a :Device, owl:NamedIndividual ;
    rdfs:label "{name}_OS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{name} .
"""


def _ruleset(iri: str, label: str = "R", default: str = "drop") -> str:
    return f"""
{iri} a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{label}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "{default}" .
"""


def _rule(iri: str, ruleset: str, order: str, action: str,
          states: tuple[str, ...] = ()) -> str:
    state_text = "".join(f' ;\n    :fw_state "{state}"' for state in states)
    return f"""
{iri} a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "rule"@en ; :factKind "configuration" ;
    :ruleInRuleset {ruleset} ;
    :fw_order {order} ;
    :fw_action {action}{state_text} .
"""


def _graph(*parts: str) -> str:
    return PREFIXES + "".join(parts)


def _plan(before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "before.ttl").write_text(before_ttl, encoding="utf-8")
        (root / "after.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(root / "before.ttl"), load(root / "after.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx),
        )


@dataclass
class _RuleState:
    action: str | None = None
    states: set[str] = field(default_factory=set)


@dataclass
class _FirewallState:
    defaults: dict[tuple[str, str], str] = field(default_factory=dict)
    rules: dict[tuple[str, str, int], _RuleState] = field(default_factory=dict)


_RULE_ACTION = re.compile(
    r"set firewall ipv4 name (\S+) rule (\d+) action (\S+)$")
_RULE_STATE = re.compile(
    r"set firewall ipv4 name (\S+) rule (\d+) state (\S+)$")
_DELETE_STATE = re.compile(
    r"delete firewall ipv4 name (\S+) rule (\d+) state$")
_DELETE_RULE = re.compile(
    r"delete firewall ipv4 name (\S+) rule (\d+)$")
_DEFAULT = re.compile(
    r"set firewall ipv4 name (\S+) default-action (\S+)$")
_DELETE_RULESET = re.compile(r"delete firewall ipv4 name (\S+)$")


def _apply_line(state: _FirewallState, target: str, line: str) -> None:
    if match := _RULE_ACTION.fullmatch(line):
        ruleset, raw_order, action = match.groups()
        rule = state.rules.setdefault((target, ruleset, int(raw_order)), _RuleState())
        rule.action = action
        return
    if match := _RULE_STATE.fullmatch(line):
        ruleset, raw_order, value = match.groups()
        rule = state.rules.setdefault((target, ruleset, int(raw_order)), _RuleState())
        rule.states.add(value)
        return
    if match := _DELETE_STATE.fullmatch(line):
        ruleset, raw_order = match.groups()
        rule = state.rules.get((target, ruleset, int(raw_order)))
        if rule is not None:
            rule.states.clear()
        return
    if match := _DELETE_RULE.fullmatch(line):
        ruleset, raw_order = match.groups()
        state.rules.pop((target, ruleset, int(raw_order)), None)
        return
    if match := _DEFAULT.fullmatch(line):
        ruleset, default = match.groups()
        state.defaults[(target, ruleset)] = default
        return
    if match := _DELETE_RULESET.fullmatch(line):
        ruleset = match.group(1)
        state.defaults.pop((target, ruleset), None)
        for key in [key for key in state.rules
                    if key[0] == target and key[1] == ruleset]:
            state.rules.pop(key)
        return
    if line.startswith(("set firewall ipv4 name ",
                        "delete firewall ipv4 name ")):
        raise AssertionError(f"firewall simulator does not model {line!r}")


def _apply_changes(initial: _FirewallState, changes: list[dict],
                   *, rollback: bool = False) -> _FirewallState:
    state = deepcopy(initial)
    ordered = reversed(changes) if rollback else changes
    key = "rollback_commands" if rollback else "commands"
    for change in ordered:
        for line in change.get(key, []):
            _apply_line(state, change["target"], line)
    return state


def _assert_round_trip(plan, before: _FirewallState,
                       after: _FirewallState) -> None:
    assert plan.unrepresentable == [], [item.why for item in plan.unrepresentable]
    payload = plan.to_ani()
    assert "dropped_targets" not in payload, payload
    landed = _apply_changes(before, payload["changes"])
    assert landed == after
    restored = _apply_changes(landed, payload["changes"], rollback=True)
    assert restored == before


def _assert_no_native_change(plan) -> None:
    payload = plan.to_ani()
    assert payload.get("changes") == [], payload
    assert "dropped_targets" not in payload, payload


def _state(*rules: tuple[str, int, str, tuple[str, ...]],
           defaults: tuple[tuple[str, str, str], ...] = (("fw", "R", "drop"),)
           ) -> _FirewallState:
    return _FirewallState(
        defaults={(target, ruleset): default
                  for target, ruleset, default in defaults},
        rules={(target, "R", order): _RuleState(action, set(states))
               for target, order, action, states in rules},
    )


VYOS = {"fw": "vyos"}
FW_BASE = (_device("fw") + _ruleset(":RS_fw_R"))


def test_state_set_narrowing_has_an_exact_rollback() -> None:
    before = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "10", '"accept"',
              ("established", "related")),
    )
    after = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "10", '"accept"', ("related",)),
    )
    plan = _plan(before, after, VYOS)
    _assert_round_trip(
        plan,
        _state(("fw", 10, "accept", ("established", "related"))),
        _state(("fw", 10, "accept", ("related",))),
    )


def test_two_multiline_rules_swap_seats_and_rollback_exactly() -> None:
    before = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "10", '"accept"',
              ("established", "related")),
        _rule(":Rule_B", ":RS_fw_R", "20", '"drop"', ("invalid", "new")),
    )
    after = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "20", '"accept"',
              ("established", "related")),
        _rule(":Rule_B", ":RS_fw_R", "10", '"drop"', ("invalid", "new")),
    )
    plan = _plan(before, after, VYOS)
    _assert_round_trip(
        plan,
        _state(
            ("fw", 10, "accept", ("established", "related")),
            ("fw", 20, "drop", ("invalid", "new")),
        ),
        _state(
            ("fw", 20, "accept", ("established", "related")),
            ("fw", 10, "drop", ("invalid", "new")),
        ),
    )


def test_iri_only_ruleset_and_child_rename_is_a_native_noop() -> None:
    before = _graph(
        _device("fw"),
        _ruleset(":RS_fw_before"),
        _rule(":Rule_before", ":RS_fw_before", "10", '"accept"',
              ("established", "related")),
    )
    after = _graph(
        _device("fw"),
        _ruleset(":RS_fw_after"),
        _rule(":Rule_after", ":RS_fw_after", "10", '"accept"',
              ("established", "related")),
    )
    plan = _plan(before, after, VYOS)
    _assert_no_native_change(plan)
    native = _state(("fw", 10, "accept", ("established", "related")))
    _assert_round_trip(plan, native, native)


def test_move_onto_an_unchanged_occupants_seat_is_refused() -> None:
    before = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "10", '"accept"', ("established",)),
        _rule(":Rule_B", ":RS_fw_R", "20", '"drop"', ("invalid",)),
    )
    after = _graph(
        FW_BASE,
        _rule(":Rule_A", ":RS_fw_R", "20", '"accept"', ("established",)),
        _rule(":Rule_B", ":RS_fw_R", "20", '"drop"', ("invalid",)),
    )
    plan = _plan(before, after, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "two graph rules claim the native R/20 seat"


def test_distinct_ruleset_iris_with_one_native_name_collide() -> None:
    base = _graph(
        _device("fw"),
        _ruleset(":RS_fw_left"),
        _ruleset(":RS_fw_right"),
    )
    after = base + _rule(
        ":Rule_A", ":RS_fw_left", "10", '"accept"', ("established",)
    ) + _rule(
        ":Rule_B", ":RS_fw_right", "10", '"drop"', ("related",)
    )
    plan = _plan(base, after, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "RDF aliases do not create two native R/10 seats"


def test_literal_and_iri_ruleset_references_share_one_native_seat() -> None:
    base = _graph(_device("fw"), _ruleset(":RS_fw_R"))
    after = base + _rule(
        ":Rule_A", ":RS_fw_R", "10", '"accept"', ("established",)
    ) + _rule(
        ":Rule_fw_literal", '"R"', "10", '"drop"', ("related",)
    )
    plan = _plan(base, after, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "a uniquely resolved literal and IRI name one seat"


def test_equal_native_rule_seats_on_different_devices_are_distinct() -> None:
    base = _graph(
        _device("fw-a"),
        _device("fw-b"),
        _ruleset(":RS_fw-a_R"),
        _ruleset(":RS_fw-b_R"),
    )
    after = base + _rule(
        ":Rule_A", ":RS_fw-a_R", "10", '"accept"', ("established",)
    ) + _rule(
        ":Rule_B", ":RS_fw-b_R", "10", '"drop"', ("related",)
    )
    plan = _plan(before_ttl=base, after_ttl=after,
                 kinds={"fw-a": "vyos", "fw-b": "vyos"})
    defaults = (("fw-a", "R", "drop"), ("fw-b", "R", "drop"))
    _assert_round_trip(
        plan,
        _state(defaults=defaults),
        _state(
            ("fw-a", 10, "accept", ("established",)),
            ("fw-b", 10, "drop", ("related",)),
            defaults=defaults,
        ),
    )


def test_literal_ruleset_resolution_is_owner_local() -> None:
    base = _graph(
        _device("fw-a"),
        _device("fw-b"),
        _ruleset(":RS_fw-a_R"),
        _ruleset(":RS_fw-b_R"),
    )
    after = base + _rule(
        ":Rule_fw-a_local", '"R"', "10", '"accept"', ("established",)
    )
    plan = _plan(before_ttl=base, after_ttl=after,
                 kinds={"fw-a": "vyos", "fw-b": "vyos"})
    defaults = (("fw-a", "R", "drop"), ("fw-b", "R", "drop"))
    _assert_round_trip(
        plan,
        _state(defaults=defaults),
        _state(("fw-a", 10, "accept", ("established",)), defaults=defaults),
    )


def test_conflicting_duplicate_source_seat_cannot_be_rolled_back() -> None:
    base = _graph(_device("fw"), _ruleset(":RS_fw_R"))
    before = base + _rule(
        ":Rule_A", ":RS_fw_R", "10", '"accept"', ("established",)
    ) + _rule(
        ":Rule_B", ":RS_fw_R", "10", '"drop"', ("established",)
    )
    plan = _plan(before, base, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "the source graph gives no unique R/10 rollback"


def test_rule_cannot_be_added_to_a_ruleset_with_no_default() -> None:
    incomplete = """
:RS_fw_R a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "R"@en ; :factKind "configuration" .
"""
    before = _graph(_device("fw"), incomplete)
    after = before + _rule(
        ":Rule_A", ":RS_fw_R", "10", '"accept"', ("established",)
    )
    plan = _plan(before, after, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "a rule is unreadable without its terminal default"


@pytest.mark.parametrize("flow", ["any", "icmp"])
def test_concrete_port_without_transport_protocol_is_refused(flow: str) -> None:
    port = """
:Port_https a :PortObject, owl:NamedIndividual ;
    :port_spec "443" ; :factKind "configuration" .
"""
    rule = """
:Rule_bad a :FirewallRule, owl:NamedIndividual ;
    :factKind "configuration" ;
    :ruleInRuleset :RS_fw_R ; :fw_order 10 ; :fw_action "drop" ;
    :fw_flow "{flow}" ; :fwDestinationPort :Port_https .
""".format(flow=flow)
    before = _graph(FW_BASE, port)
    plan = _plan(before, before + rule, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable
    assert "protocol" in plan.unrepresentable[0].why.lower()


@pytest.mark.parametrize("action", ["teleport", "ACCEPT"])
def test_unknown_or_wrong_case_action_is_refused(action: str) -> None:
    before = _graph(FW_BASE)
    bad = _rule(":Rule_bad", ":RS_fw_R", "10", f'"{action}"')
    plan = _plan(before, before + bad, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable
    assert "action" in plan.unrepresentable[0].why.lower()


@pytest.mark.parametrize(
    ("rulesets", "rule"),
    [
        (
            _ruleset(":RS_fw_R"),
            _rule(":Rule_bad", ":RS_fw_R", "10", '"accept", "drop"'),
        ),
        (
            _ruleset(":RS_fw_R"),
            _rule(":Rule_bad", ":RS_fw_R", "10, 20", '"accept"'),
        ),
        (
            _ruleset(":RS_fw_R") + _ruleset(":RS_fw_S", label="S"),
            _rule(":Rule_bad", ":RS_fw_R, :RS_fw_S", "10", '"accept"'),
        ),
        (
            _ruleset(":RS_fw_R"),
            _rule(":Rule_bad", ":RS_fw_R", "10", '"accept"', ("ESTABLISHED",)),
        ),
    ],
    ids=("two-actions", "two-orders", "two-rulesets", "uppercase-state"),
)
def test_rule_cardinality_and_state_case_are_refused(rulesets: str,
                                                     rule: str) -> None:
    before = _graph(_device("fw"), rulesets)
    plan = _plan(before, before + rule, VYOS)
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "ambiguous or non-canonical rule must fail closed"


def test_source_unrenderable_cross_platform_move_refuses_the_whole_transition() -> None:
    common = (
        _device("leaf") + _device("fw")
        + _ruleset(":RS_leaf_R", default="accept")
        + _ruleset(":RS_fw_R")
    )
    before = _graph(
        common,
        _rule(":Rule_move", ":RS_leaf_R", "10", '"accept"', ("established",)),
    )
    after = _graph(
        common,
        _rule(":Rule_move", ":RS_fw_R", "10", '"accept"', ("established",)),
    )
    plan = _plan(before, after, {"leaf": "nokia_srlinux", "fw": "vyos"})
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "an unremovable source cannot become a target-only add"


def test_rekeyed_cross_device_move_is_still_one_refused_transition() -> None:
    common = (
        _device("fw-a") + _device("fw-b")
        + _ruleset(":RS_fw-a_R") + _ruleset(":RS_fw-b_R")
    )
    before = _graph(
        common,
        _rule(":Rule_old", ":RS_fw-a_R", "10", '"accept"', ("established",)),
    )
    after = _graph(
        common,
        _rule(":Rule_new", ":RS_fw-b_R", "10", '"accept"', ("established",)),
    )
    plan = _plan(before, after, {"fw-a": "vyos", "fw-b": "vyos"})
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "changing RDF identity must not bypass move safety"


def test_rekeyed_and_edited_cross_device_move_is_refused() -> None:
    common = (
        _device("fw-a") + _device("fw-b")
        + _ruleset(":RS_fw-a_R") + _ruleset(":RS_fw-b_R")
    )
    before = _graph(
        common,
        _rule(":Rule_old", ":RS_fw-a_R", "10", '"accept"', ("established",)),
    )
    after = _graph(
        common,
        _rule(":Rule_new", ":RS_fw-b_R", "20", '"drop"', ("new",)),
    )
    plan = _plan(before, after, {"fw-a": "vyos", "fw-b": "vyos"})
    _assert_no_native_change(plan)
    assert plan.unrepresentable, "editing a freshly keyed rule must not hide its move"


def test_planning_failure_names_the_failing_seat_and_withheld_sibling() -> None:
    incomplete = """
:RS_leaf_Z a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "Z"@en ; :factKind "configuration" .
"""
    before = _graph(
        _device("fw"), _device("leaf"),
        _ruleset(":RS_fw_A", label="A", default="drop"),
        _ruleset(":RS_leaf_Z", label="Z", default="accept"),
    )
    after = _graph(
        _device("fw"), _device("leaf"),
        _ruleset(":RS_fw_A", label="A", default="accept"),
        incomplete,
    )
    plan = _plan(before, after, {"fw": "vyos", "leaf": "nokia_srlinux"})
    _assert_no_native_change(plan)
    failures = {item.iri: item.why for item in plan.unrepresentable}
    assert set(failures) == {":RS_leaf_Z", ":RS_fw_A"}
    assert "deleting a ruleset default" in failures[":RS_leaf_Z"]
    assert "withheld" in failures[":RS_fw_A"]
    assert ":RS_leaf_Z" in failures[":RS_fw_A"]
