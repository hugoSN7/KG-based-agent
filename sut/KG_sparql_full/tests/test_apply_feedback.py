"""What a refused apply tells the model (`graph_management/apply_feedback`): each problem of the compiler's refusal
stated in the graph's terms, filed under a kind, with no correction beside it.

Each rule recognises a family of the compiler's reasons by a fragment kg2network's source writes literally: a
rewording there fails here. The refusals of the edits the compiler cannot write (test_graph_compile's REFUSED and
ROOTLESS) are compiled on campus_small's records and each must land in a rule of the expected kind.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import apply_feedback as feedback
from sut.KG_sparql_full.graph_management.kg2network.model import (Change, ChangeKind, Individual,
                                                                     Unrepresentable)
from sut.KG_sparql_full.tests.test_graph_compile import (REFUSED, ROOTLESS, _commissioning, compile_edit, records,
                                                         with_update)

KG2NETWORK = Path(feedback.__file__).resolve().parent / "kg2network"

#: The kind of each refused edit's problems: what no edit of the graph can carry, and the graph's own errors.
REFUSED_KINDS = {
    "vyos_shaping": {"not_expressible"},
    "linux_forwarding": {"not_expressible"},
    "access_port_made_trunk": {"not_expressible"},
    "subnet_not_the_address_network": {"graph_error"},
    "duplicate_address": {"graph_error"},
}


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


def _source() -> str:
    return "\n".join(path.read_text() for path in sorted(KG2NETWORK.rglob("*.py")) if "tests" not in path.parts)


@pytest.mark.parametrize("rule", feedback.RULES, ids=lambda rule: rule.name)
def test_every_rule_is_anchored_in_the_compilers_own_words(rule):
    assert rule.anchor in _source(), f"{rule.name}: the compiler no longer writes {rule.anchor!r}"
    assert rule.kind in feedback.KIND_ORDER


def test_the_rules_have_distinct_names():
    names = [rule.name for rule in feedback.RULES]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_each_refusal_of_an_edit_the_compiler_cannot_write_is_stated_under_its_kind(healthy, name):
    update, _phrase = REFUSED[name]
    compiled = compile_edit(healthy, with_update(healthy, update), records())
    problems = feedback.explain_unrepresentable(compiled.plan.unrepresentable, compiled.delta.changes)
    assert problems and {problem["kind"] for problem in problems} == REFUSED_KINDS[name]
    for problem in problems:
        assert problem["rule"] and problem["problem"] and problem["nodes"]
        # A problem says what is wrong, never what to do instead.
        assert not any(word in problem["problem"] for word in ("Undo", "Set ", "Delete ", "Use the", "instead"))


#: Commissioning edits the compiler refuses (vlan/switch_commissioning with its gateway side): the repair the healthy
#: graph is, but for one thing, and the rule and kind that thing lands in.
COMMISSIONING_REFUSALS = {
    "vif_without_membership": ("DELETE DATA { :L2Interface_firewall_eth1 :interfaceMode \"trunk\" ; "
                               ":trunkAllowedVlan :VLANid_100, :VLANid_110 . }", "graph_error"),
    "vif_vlan": ("DELETE DATA { :L3Interface_firewall_eth1_100 :onVlan :VLANid_100 } ; "
                 "INSERT DATA { :L3Interface_firewall_eth1_100 :onVlan :VLANid_110 }", "graph_error"),
    "vif_port": ("DELETE DATA { :L3Interface_firewall_eth1_100 :boundToL2 :L2Interface_firewall_eth1 } ; "
                 "INSERT DATA { :L3Interface_firewall_eth1_100 :boundToL2 :L2Interface_firewall_eth2 }", "graph_error"),
    "vif_created_down": ("DELETE DATA { :L3Interface_firewall_eth1_100 :interfaceAdminStatus \"up\" } ; "
                         "INSERT DATA { :L3Interface_firewall_eth1_100 :interfaceAdminStatus \"down\" }",
                         "not_expressible"),
    "vyos_port_mode": ("DELETE DATA { :L2Interface_firewall_eth1 :trunkAllowedVlan :VLANid_100, :VLANid_110 . }",
                       "graph_error"),
}


@pytest.mark.parametrize("rule", sorted(COMMISSIONING_REFUSALS))
def test_each_commissioning_refusal_is_stated_under_its_rule(healthy, rule):
    update, kind = COMMISSIONING_REFUSALS[rule]
    faulted, data = _commissioning(healthy)
    compiled = compile_edit(faulted, with_update(healthy, update), data)
    problems = feedback.explain_unrepresentable(compiled.plan.unrepresentable, compiled.delta.changes)
    assert rule in {problem.get("rule") for problem in problems}, problems
    for problem in problems:
        assert problem["kind"] != "unclassified", problem
        assert not any(word in problem["problem"] for word in ("Undo", "Set ", "Delete ", "Use the", "instead"))
    assert {problem["kind"] for problem in problems if problem.get("rule") == rule} == {kind}


def test_a_class_without_its_root_on_the_device_is_not_expressible(healthy):
    data = records()
    data["wan-edge"]["running"]["interfaces"]["eth2"].update(
        {"class": "", "filter": "", "qdisc": "qdisc noqueue 0: root refcnt 2\n"})
    compiled = compile_edit(with_update(healthy, ROOTLESS["one_class"]), healthy, data)
    problems = feedback.explain_unrepresentable(compiled.plan.unrepresentable, compiled.delta.changes)
    assert {problem["rule"] for problem in problems} == {"qos_root"}
    assert {problem["kind"] for problem in problems} == {"not_expressible"}


def test_a_reason_no_rule_knows_is_passed_through_in_the_compilers_words():
    item = Unrepresentable(iri=feedback.NS + "Thing_x", classes=(":Thing",), kind="modified",
                           why="ValueError: something new happened on " + feedback.NS + "Thing_x")
    [problem] = feedback.explain_unrepresentable([item], [])
    assert problem == {"nodes": [":Thing_x"], "kind": "unclassified",
                       "problem": "something new happened on :Thing_x"}


def test_reasons_shared_by_nodes_are_one_problem_unless_they_name_no_node():
    shared = "VLAN lifecycle is not modelled"
    items = [Unrepresentable(iri=f":VLANid_{n}", classes=(":VLANid",), kind="added", why=shared) for n in (1, 2)]
    [problem] = feedback.explain_unrepresentable(items, [])
    assert problem["nodes"] == [":VLANid_1", ":VLANid_2"]
    why = "predicate(s) :routeMetric changed in the graph but are not represented by this compiler"
    items = [Unrepresentable(iri=f":Route_{n}", classes=(":Route",), kind="modified", why=why) for n in (1, 2)]
    problems = feedback.explain_unrepresentable(items, [])
    assert [problem["nodes"] for problem in problems] == [[":Route_1"], [":Route_2"]]
    assert problems[0]["problem"] == ("The compiler writes nothing for this edit of :Route_1 (:routeMetric: a static "
                                      "route is written without a metric).")


def test_the_edit_a_problem_is_about_is_described():
    configuration = {":factKind": ("configuration",)}
    before = Individual(":Route_r", frozenset({":Route"}), {":routeNextHop": ("10.0.0.1",), **configuration})
    after = Individual(":Route_r", frozenset({":Route"}), {":routeNextHop": ("10.0.0.9",), **configuration})
    assert feedback.describe_edit(Change(ChangeKind.MODIFIED, before, after)) == {
        "node": ":Route_r", "class": [":Route"], "change": "modified",
        "changed": {":routeNextHop": {"was": "10.0.0.1", "now": "10.0.0.9"}}}
    added = feedback.describe_edit(Change(ChangeKind.ADDED, None, after))
    assert added["facts"] == {":factKind": "configuration", ":routeNextHop": "10.0.0.9"}
    assert feedback.describe_edit(Change(ChangeKind.MODIFIED, before, before)) is None


def test_record_reprs_are_read_out_and_the_refusal_lists_its_problems():
    assert feedback.plain("RuleSeat(target='firewall', ruleset='TRUST-DMZ', order=10)") == (
        "rule 10 of ruleset TRUST-DMZ on firewall")
    problems = [{"nodes": [f":N_{n}"], "kind": "graph_error", "problem": f"problem {n}"} for n in range(8)]
    text = feedback.refusal_text("Nothing was sent.", problems, limit=6)
    assert text.splitlines()[0] == "Nothing was sent." and text.splitlines()[1] == "1. :N_0: problem 0"
    assert text.splitlines()[-1] == "... and 2 more under `problems`."


def test_an_apply_call_is_recorded_with_its_outcome_and_the_kinds_refused():
    refused = {"ok": False, "problems": [{"kind": "graph_error"}, {"kind": "graph_error"}, {"kind": "not_expressible"}],
               "commands": 0, "devices": [], "compared_with": "x"}
    assert feedback.apply_call_record("compiler_refused", False, refused) == {
        "outcome": "compiler_refused", "dry_run": False, "kinds": {"graph_error": 2, "not_expressible": 1},
        "commands": 0, "devices": [], "compared_with": "x"}
    sent = {"ok": True, "graph_plan": {"commands": 2, "devices": ["firewall"], "compared_with": "x"}}
    assert feedback.apply_call_record("applied", False, sent)["commands"] == 2
    assert set(feedback.APPLY_OUTCOMES) >= {"applied", "device_failed", "previewed", "compiler_refused",
                                            "already_applied", "not_edited", "nothing_new", "no_graph",
                                            "not_validated", "not_rebuilt"}
