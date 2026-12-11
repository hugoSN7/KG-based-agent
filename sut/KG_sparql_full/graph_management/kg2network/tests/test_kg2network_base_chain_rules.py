"""Rules written straight into a VyOS base chain.

`firewall ipv4 forward filter` holds three kinds of thing: its default action, the
jumps it hands packets to named rulesets with, and rules that accept or drop on
their own (`rule 10 action accept`). The parser reaches the graph with the chain as a
:FirewallRuleset applied by a rankless :HookPolicy of the same name, its jumps as
ranked hooks, and its own rules as :FirewallRule individuals of that ruleset. Those
rules sit below the chain on the device, never below `firewall ipv4 name`, and one
rule number of the chain is either a jump or a rule.

A chain may also state no default-action at all (the drop-traffic fault's guard
chain holds only a jump): the platform's default then applies, and the graph says so
by stating none.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import (  # noqa: E402
    ApplicationNativeEvidence, VyOSBaseChainSeat, VyOSBaseChainValue)
from sut.KG_sparql_full.graph_management.kg2network.backends.vyos import VyOSBackend  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.firewall_evidence import firewall_native_evidence  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RuleSeat, _project  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.application_evidence_fixture import (  # noqa: E402
    fixture_application_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

VYOS = {"fw": "vyos"}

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
"""

#: The chain as the parser writes it: the ruleset named `<chain>-<table>` and the
#: rankless hook of the same name applying it at the device.
CHAIN = """
:FWRuleset_fw_BaseChain_forward-filter a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration"{default} .
:HookPolicy_fw_forward-filter a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :policyUsesRuleset :FWRuleset_fw_BaseChain_forward-filter ;
    :policyAppliesAt :OS_VyOS_fw .
"""

RULE = """
:FWRule_fw_BaseChain_forward-filter_{order} a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "forward-filter-{order}"@en ; :factKind "configuration" ;
    :ruleInRuleset :FWRuleset_fw_BaseChain_forward-filter ;
    :fw_order "{order}"^^xsd:integer ;
    :fw_action "{action}"{extra} .
"""

JUMP = """
:HookPolicy_fw_forward-filter-{order} a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-{order}"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :hookOrder "{order}"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_fw_GUARD ;
    :policyAppliesAt :OS_VyOS_fw .
"""


def chain(default: str | None = "drop") -> str:
    return CHAIN.format(default=f' ; :rulesetDefaultAction "{default}"' if default else "")


def rule(order: int, action: str, extra: str = "") -> str:
    return RULE.format(order=order, action=action, extra=extra)


def _contexts(before_ttl: str, after_ttl: str):
    tmp = tempfile.mkdtemp()
    base = Path(tmp)
    (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
    (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
    before, after = load(base / "b.ttl"), load(base / "a.ttl")
    return before, after, GraphContext(before, kinds=VYOS), GraphContext(after, kinds=VYOS)


def _plan(before_ttl: str, after_ttl: str, *, firewall_evidence=None,
          application_evidence=None):
    before, after, before_ctx, after_ctx = _contexts(before_ttl, after_ttl)
    return compile_delta(
        diff(before, after), before_ctx, after_ctx,
        application_evidence=(application_evidence
                              or fixture_application_evidence(before_ctx, after_ctx)),
        firewall_evidence=(firewall_evidence
                           or fixture_firewall_evidence(before_ctx, after_ctx)))


def _ani(plan, key="commands"):
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def test_a_direct_rule_is_seated_below_its_chain() -> None:
    _before, after, _bctx, actx = _contexts(BASE, BASE + chain() + rule(10, "accept"))
    seats = {record.seat for record in _project(actx).rules.values()}
    assert seats == {RuleSeat("fw", "forward filter", 10)}, seats


def test_adding_a_direct_rule_writes_it_into_the_chain() -> None:
    plan = _plan(BASE + chain(), BASE + chain() + rule(10, "accept"))
    assert _ani(plan) == ["set firewall ipv4 forward filter rule 10 action accept"]
    assert _ani(plan, "rollback_commands") == ["delete firewall ipv4 forward filter rule 10"]
    assert all(" name " not in line for line in _ani(plan))


def test_a_direct_rule_keeps_its_matchers() -> None:
    extra = ' ; :fw_flow "icmp"'
    plan = _plan(BASE + chain(), BASE + chain() + rule(20, "drop", extra))
    assert _ani(plan) == [
        "set firewall ipv4 forward filter rule 20 action drop",
        "set firewall ipv4 forward filter rule 20 protocol icmp",
    ]


def test_changing_a_direct_rule_patches_it_in_place() -> None:
    plan = _plan(BASE + chain() + rule(10, "accept"), BASE + chain() + rule(10, "drop"))
    commands = _ani(plan)
    assert "set firewall ipv4 forward filter rule 10 action drop" in commands, commands
    assert all("ipv4 name" not in line for line in commands), commands


def test_removing_a_direct_rule_deletes_it_from_the_chain() -> None:
    plan = _plan(BASE + chain() + rule(10, "accept"), BASE + chain())
    assert _ani(plan) == ["delete firewall ipv4 forward filter rule 10"]
    assert _ani(plan, "rollback_commands") == ["set firewall ipv4 forward filter rule 10 action accept"]


def test_removing_the_chain_default_deletes_the_leaf() -> None:
    """The repair of `forward filter default-action drop`: the graph stops stating it."""
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    plan = _plan(BASE + chain("drop"), BASE + chain(None),
                 application_evidence=ApplicationNativeEvidence(
                     vyos_base_chains={seat: VyOSBaseChainValue("drop")}))
    assert _ani(plan) == ["delete firewall ipv4 forward filter default-action"]
    assert _ani(plan, "rollback_commands") == ["set firewall ipv4 forward filter default-action drop"]


def test_a_default_set_on_a_chain_that_had_none_is_installed_from_vacancy() -> None:
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    plan = _plan(BASE + chain(None) + rule(10, "accept"), BASE + chain("drop") + rule(10, "accept"),
                 application_evidence=ApplicationNativeEvidence(vyos_base_chains={seat: None}))
    assert _ani(plan) == ["set firewall ipv4 forward filter default-action drop"]


def test_a_chain_without_default_takes_rules() -> None:
    plan = _plan(BASE + chain(None), BASE + chain(None) + rule(10, "accept"))
    assert _ani(plan) == ["set firewall ipv4 forward filter rule 10 action accept"]


def test_a_rule_and_a_jump_on_one_number_are_refused() -> None:
    plan = _plan(BASE + chain(None) + JUMP.format(order=10),
                 BASE + chain(None) + JUMP.format(order=10) + rule(10, "accept"))
    assert plan.unrepresentable, "two graph facts on one rule number must not both compile"
    assert any("is also the jump" in u.why for u in plan.unrepresentable), \
        [u.why for u in plan.unrepresentable]


def test_rules_and_jumps_on_distinct_numbers_coexist() -> None:
    plan = _plan(BASE + chain(None) + JUMP.format(order=10),
                 BASE + chain(None) + JUMP.format(order=10) + rule(5, "accept"))
    assert _ani(plan) == ["set firewall ipv4 forward filter rule 5 action accept"]


# --------------------------------------------------------------------------- #
# Evidence read from the device's running configuration
# --------------------------------------------------------------------------- #
def _running(table: dict) -> dict:
    return {"fw": {"kind": "vyos", "ok": True,
                   "running": {"firewall": {"ipv4": {"forward": {"filter": table}}}}}}


def test_the_running_chain_proves_a_direct_rule_and_a_vacant_number() -> None:
    _b, _a, bctx, actx = _contexts(BASE + chain() + rule(10, "accept"),
                                   BASE + chain() + rule(10, "accept") + rule(20, "drop"))
    evidence = firewall_native_evidence(
        _running({"default-action": "drop", "rule": {"10": {"action": "accept"}}}), bctx, actx)
    assert evidence.rules[RuleSeat("fw", "forward filter", 10)].value.action == "accept"
    assert evidence.rules[RuleSeat("fw", "forward filter", 20)] is None


def test_a_jump_on_the_number_is_not_mistaken_for_vacancy() -> None:
    before_ttl = BASE + chain()
    after_ttl = BASE + chain() + rule(10, "accept")
    _b, _a, bctx, actx = _contexts(before_ttl, after_ttl)
    evidence = firewall_native_evidence(
        _running({"default-action": "drop",
                  "rule": {"10": {"action": "jump", "jump-target": "GUARD"}}}), bctx, actx)
    observed = evidence.rules[RuleSeat("fw", "forward filter", 10)]
    assert observed is not None and observed.value.action == "jump"
    plan = _plan(before_ttl, after_ttl, firewall_evidence=evidence)
    assert plan.unrepresentable, "a direct rule must not overwrite the device's jump"


def test_named_ruleset_commands_refuse_a_base_chain() -> None:
    backend = VyOSBackend()
    for call in (lambda: backend.firewall_ruleset(ruleset="forward filter", default_action="drop"),
                 lambda: backend.delete_firewall_ruleset(ruleset="forward filter"),
                 lambda: backend.firewall_ruleset_path(ruleset="forward filter")):
        try:
            call()
        except ValueError as exc:
            assert "base chain" in str(exc)
        else:
            raise AssertionError("a base chain was addressed as a named ruleset")
    assert backend.firewall_rule_path(ruleset="forward filter", order=5) == (
        "firewall", "ipv4", "forward", "filter", "rule", "5")
    assert backend.delete_firewall_rule(ruleset="GUARD", order=5) == [
        "delete firewall ipv4 name GUARD rule 5"]
