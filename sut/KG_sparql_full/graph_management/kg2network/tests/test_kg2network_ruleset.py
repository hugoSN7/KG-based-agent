"""A :FirewallRuleset change must reach the device, not veto the plan.

The class carries `:rulesetDefaultAction`, so it was deliberately kept out of
STRUCTURAL -- but until the ruleset emitter existed, that honesty meant every
ruleset-touching delta was Unrepresentable and apply_graph refused the whole plan. The
drop-traffic fault family makes this concrete: the fault installs a guard ruleset, so
the repair the graph describes is that ruleset's removal.

What is checked here:

  - a default-action flip compiles to one `default-action` line, with the old value as
    its rollback;
  - a removed ruleset compiles to `delete firewall ipv4 name ...`, with its recreation
    as rollback, and the removal sorts after its own rules' removals;
  - a ruleset with no stated default refuses to invent one (Unrepresentable);
  - on a platform whose parsers never produce rulesets (SR Linux), the change surfaces
    as Unrepresentable instead of guessing at a syntax no shipped state exercises.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.application_evidence_fixture import (  # noqa: E402
    fixture_application_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

VYOS = {"firewall": "vyos"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_firewall a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "firewall"@en ; :factKind "configuration" .

:OS_VyOS_firewall a :Device, owl:NamedIndividual ;
    rdfs:label "firewall_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_firewall .
"""

RULESET = """
:FirewallRuleset_firewall_GUARD a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "GUARD"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "{action}" .
"""

SILENT_RULESET = """
:FirewallRuleset_firewall_GUARD a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "GUARD"@en ; :factKind "configuration" .
"""

RULE = """
:FirewallRule_firewall_GUARD_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "GUARD-10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_firewall_GUARD ;
    :fw_order "10"^^xsd:integer ;
    :fw_action "drop" .
"""

APPLICATION_RULESET = """
:FirewallRuleset_firewall_POLICY a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""

APPLICATION_HOOK = """
:HookPolicy_firewall_forward-filter-10 a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-10"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :hookOrder "10"^^xsd:integer ;
    :policyUsesRuleset "{name}" ;
    :policyAppliesAt :OS_VyOS_firewall .
"""


def _plan(before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "after.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            application_evidence=fixture_application_evidence(
                before_ctx, after_ctx),
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def _payload(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return plan.to_ani()["changes"]


def test_default_action_flip_compiles_with_its_undo() -> None:
    changes = _payload(_plan(BASE + RULESET.format(action="return"),
                             BASE + RULESET.format(action="drop"), VYOS))
    commands = [line for change in changes for line in change["commands"]]
    rollbacks = [line for change in changes for line in change["rollback_commands"]]
    assert "set firewall ipv4 name GUARD default-action drop" in commands, commands
    assert "set firewall ipv4 name GUARD default-action return" in rollbacks, rollbacks
    print("  default-action flip: forward drop, rollback return")


def test_removed_ruleset_deletes_after_its_rules() -> None:
    changes = _payload(_plan(BASE + RULESET.format(action="return") + RULE, BASE, VYOS))
    commands = [line for change in changes for line in change["commands"]]
    rollbacks = [line for change in changes for line in change["rollback_commands"]]
    delete_rule = "delete firewall ipv4 name GUARD rule 10"
    delete_set = "delete firewall ipv4 name GUARD"
    assert delete_rule in commands and delete_set in commands, commands
    assert commands.index(delete_rule) < commands.index(delete_set), \
        "the ruleset must not be deleted out from under its own rules' removals"
    assert "set firewall ipv4 name GUARD default-action return" in rollbacks, rollbacks
    print("  removal            : rules first, then the ruleset; recreation recorded")


def test_a_default_is_never_invented() -> None:
    plan = _plan(BASE, BASE + SILENT_RULESET, VYOS)
    assert plan.unrepresentable, \
        "a ruleset with no stated default compiled anyway -- to which action?"
    assert "default is undefined" in plan.unrepresentable[0].why, plan.unrepresentable
    print("  no default action  : refused rather than invented")


def test_srlinux_ruleset_is_unrepresentable_not_guessed() -> None:
    plan = _plan(BASE + RULESET.format(action="return"),
                 BASE + RULESET.format(action="drop"),
                 {"firewall": "nokia_srlinux"})
    assert plan.unrepresentable, "an SR Linux ruleset compiled to guessed syntax"
    assert "not modelled for SR Linux" in plan.unrepresentable[0].why, \
        plan.unrepresentable
    print("  SR Linux           : surfaces as Unrepresentable, no guessed syntax")


def test_a_rename_takes_the_old_name_off_the_device() -> None:
    """A label edit under a stable IRI is a rename, not a fresh ruleset.

    Without the old-name delete, the device kept ruleset GUARD configured -- empty
    but still carrying its default action, and still live wherever it is bound.
    """
    renamed = RULESET.format(action="return").replace('rdfs:label "GUARD"@en',
                                                      'rdfs:label "SAFE"@en')
    changes = _payload(_plan(BASE + RULESET.format(action="return"),
                             BASE + renamed, VYOS))
    commands = [line for change in changes for line in change["commands"]]
    rollbacks = [line for change in changes for line in change["rollback_commands"]]
    assert "set firewall ipv4 name SAFE default-action return" in commands, commands
    assert "delete firewall ipv4 name GUARD" in commands, commands
    # The reversed compensation recreates the old name and removes the new one.
    assert "set firewall ipv4 name GUARD default-action return" in rollbacks, rollbacks
    assert "delete firewall ipv4 name SAFE" in rollbacks, rollbacks
    print("  rename             : old name deleted, rollback restores it")


def test_a_first_stated_default_compiles_instead_of_vetoing() -> None:
    """before silent, after stated: the forward needs only after-side data.

    The no-op probe renders the before side, which cannot state a default; that
    failure must read as "the sides differ", not as Unrepresentable.
    """
    plan = _plan(BASE + SILENT_RULESET, BASE + RULESET.format(action="drop"), VYOS)
    assert plan.unrepresentable == [], plan.unrepresentable
    commands = [line for change in plan.to_ani()["changes"]
                for line in change["commands"]]
    assert "set firewall ipv4 name GUARD default-action drop" in commands, commands
    print("  silent -> stated   : compiles, no veto")


def test_added_ruleset_rollback_deletes_children_first() -> None:
    """Forward is parent-then-rule; the reversal is rule-then-parent.

    Parent-first removal takes the rules down with the ruleset, and the child's own
    rollback delete then addresses a path VyOS already removed ("Nothing to delete",
    which the failure markers do not catch).
    """
    changes = _payload(_plan(BASE, BASE + RULESET.format(action="return") + RULE, VYOS))
    commands = [line for change in changes for line in change["commands"]]
    rollbacks = [line for change in changes for line in change["rollback_commands"]]
    assert commands.index("set firewall ipv4 name GUARD default-action return") \
        < commands.index("set firewall ipv4 name GUARD rule 10 action drop"), commands
    assert rollbacks.index("delete firewall ipv4 name GUARD rule 10") \
        < rollbacks.index("delete firewall ipv4 name GUARD"), rollbacks
    print("  added w/ rules     : container first, compensation children-first")


def test_retarget_prepares_then_binds_then_vacates_the_old_ruleset() -> None:
    """A native name cannot disappear before its surviving hook stops naming it."""
    before = (BASE + APPLICATION_RULESET.format(name="OLD")
              + APPLICATION_HOOK.format(name="OLD"))
    after = (BASE + APPLICATION_RULESET.format(name="NEW")
             + APPLICATION_HOOK.format(name="NEW"))
    changes = _payload(_plan(before, after, VYOS))
    commands = [line for change in changes for line in change["commands"]]
    prepare = commands.index("set firewall ipv4 name NEW default-action drop")
    bind = commands.index(
        "set firewall ipv4 forward filter rule 10 jump-target NEW")
    vacate = commands.index("delete firewall ipv4 name OLD")
    assert prepare < bind < vacate, commands
    rollbacks = [line for change in changes for line in change["rollback_commands"]]
    recreate = rollbacks.index("set firewall ipv4 name OLD default-action drop")
    rebind = rollbacks.index(
        "set firewall ipv4 forward filter rule 10 jump-target OLD")
    remove_new = rollbacks.index("delete firewall ipv4 name NEW")
    assert recreate < rebind < remove_new, rollbacks


def test_vacate_is_refused_while_a_label_application_still_names_the_seat() -> None:
    """A literal application is not in the IRI reference closure of a rename."""
    before = (BASE + APPLICATION_RULESET.format(name="OLD")
              + APPLICATION_HOOK.format(name="OLD"))
    after = (BASE + APPLICATION_RULESET.format(name="NEW")
             + APPLICATION_HOOK.format(name="OLD"))
    plan = _plan(before, after, VYOS)
    assert plan.unrepresentable, plan.to_ani()
    assert "resolves to no configured ruleset" in plan.unrepresentable[-1].why
    assert "OLD" in plan.unrepresentable[-1].why


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nfirewall ruleset: every check passed")
