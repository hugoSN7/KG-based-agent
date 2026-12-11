"""A zone-model change must reach the device with the exact reference spelling.

The filtering family (zone_policy_enforcement) degrades one object of the zone model:
a pair's ruleset binding detached (m1), a shadowing deny rule injected (m2), an
interface unassigned from its zone (m3). Until the zone emitters existed, m1 vetoed
the whole plan as Unrepresentable and m3 compiled to silence.

What is checked here:

  - the detached binding compiles back to the byte-exact reference line, sorted after
    the ruleset it names;
  - the unassigned interface compiles back to its `zone ... interface` line;
  - a removal releases the binding BEFORE the ruleset it names is deleted, because
    the device refuses to delete a ruleset a zone pair still references;
  - the shadow rule's removal needs no new code (the FirewallRule emitter owns it);
  - a pair that names no ruleset is refused, and platforms without zones refuse;
  - the reference spelling this file asserts is actually the shipped healthy state's.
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
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_admin_evidence,
    fixture_zone_membership_evidence,
)

HEALTHY = Path(__file__).resolve().parents[5] / \
    "benchmarks" / "testbeds" / "containerlab" / "sme01-fw" / "states" / "healthy.json"

VYOS = {"fw-int": "vyos"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw-int a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw-int"@en ; :factKind "configuration" .

:OS_VyOS_fw-int a :Device, owl:NamedIndividual ;
    rdfs:label "fw-int_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw-int .

:SecurityZone_fw-int_FINANCE a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "FINANCE"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw-int .

:SecurityZone_fw-int_UPLINK a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "UPLINK"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw-int .

:L3_fw-int_eth1_30 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1.30"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfaceAdminStatus "up" {membership}.
"""

RULESET = """
:FirewallRuleset_fw-int_FINANCE-TO-UPLINK a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "FINANCE-TO-UPLINK"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""

UPLINK_MEMBER = """
:L3_fw-int_eth2 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_UPLINK .
"""

FINANCE_ANCHOR = """
:L3_fw-int_eth7 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth7"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_FINANCE .
"""

PAIR = """
:ZonePairPolicy_fw-int_FINANCE_UPLINK a :ZonePairPolicy, owl:NamedIndividual ;
    :factKind "configuration" ;
    :policyFromZone :SecurityZone_fw-int_FINANCE ;
    :policyToZone :SecurityZone_fw-int_UPLINK ;
    :policyUsesRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK .
"""

SHADOW_RULE = """
:FWRule_fw-int_FINANCE_UPLINK_1 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "1"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK ;
    :fw_order "1"^^xsd:integer ;
    :fw_action "drop" .
"""

IN_ZONE = ";\n    :interfacePartOfZone :SecurityZone_fw-int_FINANCE "

BINDING_LINE = "set firewall zone UPLINK from FINANCE firewall name FINANCE-TO-UPLINK"
MEMBER_LINE = "set firewall zone FINANCE interface eth1.30"


def _graph(membership: str = IN_ZONE, uplink_member: str = UPLINK_MEMBER,
           ruleset: str = RULESET, pair: str = PAIR, rule: str = "") -> str:
    return (BASE.format(membership=membership) + uplink_member
            + ruleset + pair + rule)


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
                before_ctx, after_ctx),
            admin_evidence=fixture_admin_evidence(
                before_ctx, after_ctx),
            zone_membership_evidence=fixture_zone_membership_evidence(
                before_ctx, after_ctx))


def _payload(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return plan.to_ani()["changes"]


def _lines(changes, key="commands"):
    return [line for change in changes for line in change[key]]


def test_reference_spelling_is_the_shipped_one() -> None:
    state = HEALTHY.read_text(encoding="utf-8")
    assert BINDING_LINE in state, \
        f"the shipped healthy state no longer spells {BINDING_LINE!r}"
    assert '"set firewall zone FINANCE interface eth1.30"' in state or \
        MEMBER_LINE in state, "membership spelling drifted"
    assert "set firewall zone UPLINK interface eth2" in state, \
        "the UPLINK fixture member no longer matches healthy.json"
    print("  reference: binding and membership spellings match healthy.json")


def test_detached_binding_compiles_after_its_ruleset() -> None:
    # The real m1 graph loses the pair AND the ruleset behind it (the parser joins
    # rules through the binding), so the repair adds both -- container first.
    changes = _payload(_plan(_graph(ruleset="", pair=""), _graph(), VYOS))
    commands = _lines(changes)
    assert BINDING_LINE in commands, commands
    ruleset_line = "set firewall ipv4 name FINANCE-TO-UPLINK default-action drop"
    assert ruleset_line in commands, commands
    assert commands.index(ruleset_line) < commands.index(BINDING_LINE), \
        f"the binding must follow the ruleset it names: {commands}"
    rollbacks = _lines(changes, "rollback_commands")
    assert "delete firewall zone UPLINK from FINANCE" in rollbacks, rollbacks
    print("  m1: binding restored byte-exact, ruleset first")


def test_unassigned_interface_compiles_its_membership() -> None:
    changes = _payload(_plan(_graph(membership="") + FINANCE_ANCHOR,
                             _graph() + FINANCE_ANCHOR, VYOS))
    commands = _lines(changes)
    assert commands == [MEMBER_LINE], commands
    rollbacks = _lines(changes, "rollback_commands")
    assert "delete firewall zone FINANCE interface eth1.30" in rollbacks, rollbacks
    print("  m3: membership restored, rollback removes it")


def test_removal_releases_binding_before_ruleset() -> None:
    changes = _payload(_plan(_graph(), _graph(ruleset="", pair=""), VYOS))
    commands = _lines(changes)
    release = "delete firewall zone UPLINK from FINANCE"
    ruleset_delete = "delete firewall ipv4 name FINANCE-TO-UPLINK"
    assert release in commands and ruleset_delete in commands, commands
    assert commands.index(release) < commands.index(ruleset_delete), \
        f"the device refuses to delete a ruleset a pair still names: {commands}"
    print("  removal: binding released before its ruleset")


def test_shadow_rule_is_the_firewall_emitters_business() -> None:
    changes = _payload(_plan(_graph(rule=SHADOW_RULE), _graph(), VYOS))
    commands = _lines(changes)
    assert "delete firewall ipv4 name FINANCE-TO-UPLINK rule 1" in commands, commands
    print("  m2: shadow rule removed by the existing FirewallRule emitter")


def test_pair_without_ruleset_is_refused() -> None:
    orphan = PAIR.replace(
        ":policyUsesRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK .",
        ":factKind \"configuration\" .").replace(
        ':factKind "configuration" ;\n    :factKind', ':factKind')
    plan = _plan(_graph(pair=""), _graph(pair=orphan), VYOS)
    assert plan.unrepresentable, "a pair binding nothing must not be invented"
    assert "ruleset" in plan.unrepresentable[0].why
    print("  orphan pair: refused")


def test_admin_state_does_not_ride_along_with_membership() -> None:
    # The real graphs carry :interfaceAdminStatus on every zoned interface; an
    # unchanged admin line riding the membership repair poisoned the commit batch
    # (and its dotted spelling was not even a valid config path).
    changes = _payload(_plan(_graph(membership="") + FINANCE_ANCHOR,
                             _graph() + FINANCE_ANCHOR, VYOS))
    commands = _lines(changes)
    assert commands == [MEMBER_LINE], \
        f"membership-only repair must not co-emit admin state: {commands}"
    print("  co-emission: unchanged admin state suppressed")


def test_subinterface_admin_state_spells_vif() -> None:
    shut = _graph().replace(':interfaceAdminStatus "up"',
                            ':interfaceAdminStatus "down"')
    changes = _payload(_plan(_graph(), shut, VYOS))
    commands = _lines(changes)
    assert commands == ["set interfaces ethernet eth1 vif 30 disable"], commands
    print("  vif: subinterface admin path spelled as the applied config does")


def test_modified_pair_with_unrenderable_before_is_refused() -> None:
    orphan_before = _graph(pair=PAIR.replace(
        ";\n    :policyUsesRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK", ""))
    plan = _plan(orphan_before, _graph(), VYOS)
    assert plan.unrepresentable
    assert "states no :policyUsesRuleset" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == []


def test_last_member_unassignment_is_refused() -> None:
    solo = """
:L3_fw-int_eth9 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth9"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int {member}.
"""
    before = _graph(uplink_member="") + solo.format(
        member=";\n    :interfacePartOfZone :SecurityZone_fw-int_UPLINK ")
    after = _graph(uplink_member="") + solo.format(member="")
    plan = _plan(before, after, VYOS)
    assert plan.unrepresentable, "emptying a zone must be refused, not shipped"
    assert "last member" in plan.unrepresentable[0].why
    print("  last member: refused loudly instead of failing the batch")


def test_rule_protocol_any_emits_no_protocol_line() -> None:
    any_rule = SHADOW_RULE.replace(':fw_action "drop" .',
                                   ':fw_action "drop" ;\n    :fw_flow "any" .')
    changes = _payload(_plan(_graph(), _graph(rule=any_rule), VYOS))
    commands = _lines(changes)
    assert not any("protocol any" in line for line in commands), commands
    assert any("rule 1 action drop" in line for line in commands), commands
    print("  protocol any: the unconstrained matcher emits no protocol line")


def test_intra_zone_pair_spells_intra_zone_filtering() -> None:
    intra = PAIR.replace(":policyToZone :SecurityZone_fw-int_UPLINK",
                         ":policyToZone :SecurityZone_fw-int_FINANCE")
    changes = _payload(_plan(_graph(pair=""), _graph(pair=intra), VYOS))
    commands = _lines(changes)
    assert ("set firewall zone FINANCE intra-zone-filtering "
            "firewall name FINANCE-TO-UPLINK") in commands, commands
    print("  intra-zone: from==to spelled as intra-zone-filtering")


def test_agent_literal_zone_and_ruleset_names_resolve() -> None:
    literal_pair = PAIR.replace(
        ":policyUsesRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK",
        ':policyUsesRuleset "FINANCE-TO-UPLINK"').replace(
        ":policyToZone :SecurityZone_fw-int_UPLINK", ':policyToZone "UPLINK"')
    changes = _payload(_plan(_graph(pair=""), _graph(pair=literal_pair), VYOS))
    assert BINDING_LINE in _lines(changes), _lines(changes)
    print("  agent literals: zone and ruleset names resolve by unique label")


def test_platforms_without_zones_are_refused() -> None:
    plan = _plan(_graph(pair=""), _graph(), {"fw-int": "nokia_srlinux"})
    assert plan.unrepresentable, "SR Linux must refuse zones, not guess"
    print("  srlinux: refused")


RENAMED = ('rdfs:label "eth1.30"@en', 'rdfs:label "eth2.30"@en')


def test_member_rename_moves_the_seat() -> None:
    """A zone holds a NAME, so renaming the member moves the membership.

    Reconciled by zone alone this reads as no change -- FINANCE on both sides --
    and the device is left pointing the zone at a port that no longer exists.
    """
    # Isolate the membership seat. Renaming a separately asserted admin leaf is an
    # interface-removal problem with no exact source default, covered by admin tests.
    before = _graph().replace('    :interfaceAdminStatus "up" ', "    ")
    after = before.replace(*RENAMED)
    plan = _plan(before, after, VYOS)
    assert plan.unrepresentable == [], plan.unrepresentable
    changes = _payload(plan)
    commands = _lines(changes)
    add = "set firewall zone FINANCE interface eth2.30"
    drop = "delete firewall zone FINANCE interface eth1.30"
    assert add in commands, commands
    assert drop in commands, commands
    # Add first: a zone the device holds must never be left without a member,
    # which it refuses to commit.
    assert commands.index(add) < commands.index(drop), commands
    rollbacks = _lines(changes, "rollback_commands")
    assert "set firewall zone FINANCE interface eth1.30" in rollbacks, rollbacks
    assert "delete firewall zone FINANCE interface eth2.30" in rollbacks, rollbacks
    assert rollbacks.index("set firewall zone FINANCE interface eth1.30") < \
        rollbacks.index("delete firewall zone FINANCE interface eth2.30"), rollbacks
    print("  rename: the seat moves, added before released, undone in reverse")


def test_member_rename_is_not_reported_as_a_removal() -> None:
    """The rename must not come back as "removing an interface".

    With no membership command in the forward, `compile_delta` sees the before
    side rendering onto this device and the after side onto nothing, reads that
    as the individual having MOVED off the device, and replays a removal the
    emitter refuses. The refusal names the wrong change, and it is reachable
    only through this bug: with the admin status absent there is no other
    command to keep the device in the forward.
    """
    plain = _graph().replace('    :interfaceAdminStatus "up" ', "    ")
    plan = _plan(plain, plain.replace(*RENAMED), VYOS)
    assert plan.unrepresentable == [], \
        f"a rename is not a removal: {plan.unrepresentable}"
    commands = _lines(_payload(plan))
    assert "set firewall zone FINANCE interface eth2.30" in commands, commands
    assert "delete firewall zone FINANCE interface eth1.30" in commands, commands
    print("  rename: not mistaken for a device move")


def test_rename_crosses_the_seat_it_does_not_share() -> None:
    """Renamed AND moved to another zone: neither half may borrow the other name.

    The release names the zone the PREVIOUS graph gave and the name the device is
    holding; the install names the new zone and the new name. Code that addresses
    both seats with the after label deletes a member that was never configured.
    """
    # FINANCE keeps a second member, so leaving it is not the last-member case
    # this file refuses elsewhere; the point here is which name each half uses.
    stays = """
:L3_fw-int_eth7 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth7"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_FINANCE .
"""
    before = _graph().replace('    :interfaceAdminStatus "up" ', "    ") + stays
    after = _graph(
        membership=";\n    :interfacePartOfZone :SecurityZone_fw-int_UPLINK "
    ).replace('    :interfaceAdminStatus "up" ', "    ").replace(*RENAMED) + stays
    changes = _payload(_plan(before, after, VYOS))
    membership = [line for line in _lines(changes) if "zone" in line and "interface" in line]
    assert membership == ["set firewall zone UPLINK interface eth2.30",
                          "delete firewall zone FINANCE interface eth1.30"], membership
    print("  rename + move: each seat named through its own graph")


def test_renaming_a_zones_only_member_is_not_a_last_member_refusal() -> None:
    """Renaming the sole member keeps the zone occupied, so it must not refuse.

    The refusal exists for a member leaving a zone for good. A rename puts one
    back under the new name, and the install is ordered ahead of the release, so
    the zone is never empty -- not even between two lines of the same batch.
    """
    solo = """
:L3_fw-int_eth9 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw-int ;
    :interfacePartOfZone :SecurityZone_fw-int_UPLINK .
"""
    plan = _plan(_graph(uplink_member="") + solo.format(name="eth9"),
                 _graph(uplink_member="") + solo.format(name="eth8"), VYOS)
    assert plan.unrepresentable == [], plan.unrepresentable
    commands = _lines(_payload(plan))
    add = "set firewall zone UPLINK interface eth8"
    drop = "delete firewall zone UPLINK interface eth9"
    assert commands.index(add) < commands.index(drop), commands
    print("  sole member renamed: allowed, and the zone never empties")


if __name__ == "__main__":
    test_reference_spelling_is_the_shipped_one()
    test_detached_binding_compiles_after_its_ruleset()
    test_unassigned_interface_compiles_its_membership()
    test_removal_releases_binding_before_ruleset()
    test_shadow_rule_is_the_firewall_emitters_business()
    test_pair_without_ruleset_is_refused()
    test_admin_state_does_not_ride_along_with_membership()
    test_subinterface_admin_state_spells_vif()
    test_modified_pair_with_unrenderable_before_is_refused()
    test_last_member_unassignment_is_refused()
    test_rule_protocol_any_emits_no_protocol_line()
    test_intra_zone_pair_spells_intra_zone_filtering()
    test_agent_literal_zone_and_ruleset_names_resolve()
    test_platforms_without_zones_are_refused()
    test_member_rename_moves_the_seat()
    test_member_rename_is_not_reported_as_a_removal()
    test_rename_crosses_the_seat_it_does_not_share()
    test_renaming_a_zones_only_member_is_not_a_last_member_refusal()
    print("\nzone: every check passed")
