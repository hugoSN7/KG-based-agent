""":zoneDefaultAction, the first thing a :SecurityZone individual configures itself.

The class was structural because everything about a zone lived on its members: an
interface joins it, a pair binds a ruleset through it, and VyOS creates the zone node
as a side effect of the first member. The terminal action is different. It says what
happens to traffic arriving at the zone that no pair covers, no member states it, and a
zone defaulting to drop and one defaulting to accept are the same graph without it.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import ChangeKind  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import ZONE_DEFAULT, ZONE_MEMBERSHIP  # noqa: E402

VYOS = {"fw": "vyos"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
"""

ZONE = """
:SecurityZone_fw_DMZ a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "DMZ"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_VyOS_fw{action} .
"""

STATES = ' ;\n    :zoneDefaultAction "{action}"'


def _plan(before_ttl: str, after_ttl: str):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        return compile_delta(diff(before, after),
                             GraphContext(before, kinds=VYOS),
                             GraphContext(after, kinds=VYOS))


def _lines(plan, key="commands"):
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def _zone(action: str | None) -> str:
    return BASE + ZONE.format(action=STATES.format(action=action) if action else "")


def test_a_zone_that_states_no_action_still_configures_nothing() -> None:
    """The reading this class had while it was structural has to survive."""
    assert _lines(_plan(BASE, _zone(None))) == []
    print("  no action: nothing emitted, as before the property existed")


def test_stating_a_default_action_reaches_the_device() -> None:
    plan = _plan(_zone(None), _zone("drop"))
    assert _lines(plan) == ["set firewall zone DMZ default-action drop"], _lines(plan)
    assert _lines(plan, "rollback_commands") == \
        ["delete firewall zone DMZ default-action"], _lines(plan, "rollback_commands")
    print("  stated: set, undone by removing it")


def test_changing_the_action_replaces_it_and_restores_the_old_one() -> None:
    plan = _plan(_zone("drop"), _zone("reject"))
    assert _lines(plan) == ["set firewall zone DMZ default-action reject"], _lines(plan)
    assert _lines(plan, "rollback_commands") == \
        ["set firewall zone DMZ default-action drop"], _lines(plan, "rollback_commands")
    print("  changed: replaced in place, the previous action comes back")


def test_accept_is_not_a_zone_default() -> None:
    """`accept` terminates a ruleset, not a zone.

    A zone default that accepted everything no pair named would empty the zone model of
    meaning, and the VyOS zone command does not take it. Refused rather than emitted:
    a refusal is answerable, a rejected line on a box is not.
    """
    plan = _plan(_zone("drop"), _zone("accept"))
    assert plan.unrepresentable, "accept must not reach a zone default"
    assert "not one of" in plan.unrepresentable[0].why, plan.unrepresentable[0].why
    print("  accept: refused, it belongs to a ruleset default")


def test_removing_the_action_removes_it_from_the_device() -> None:
    """The MODIFIED path renders each side as an addition and compares the lists.

    An emitter that raised for the side configuring nothing aborted that comparison
    before the real render, and removing a zone's default action compiled to silence.
    """
    plan = _plan(_zone("drop"), _zone(None))
    assert _lines(plan) == ["delete firewall zone DMZ default-action"], _lines(plan)
    assert _lines(plan, "rollback_commands") == \
        ["set firewall zone DMZ default-action drop"], _lines(plan, "rollback_commands")
    print("  removed: withdrawn from the device, not silently dropped")


def test_an_action_the_zone_model_does_not_have_is_refused() -> None:
    plan = _plan(_zone(None), _zone("maybe"))
    assert plan.unrepresentable, "an unknown terminal action must not reach the device"
    why = plan.unrepresentable[0].why
    assert "not one of" in why, why
    print("  unknown action: refused; it decides whether traffic is delivered")


def test_the_zone_exists_before_its_default_is_set() -> None:
    assert ZONE_MEMBERSHIP < ZONE_DEFAULT, (ZONE_MEMBERSHIP, ZONE_DEFAULT)
    print("  ordering: a member creates the zone before the default lands on it")


if __name__ == "__main__":
    test_a_zone_that_states_no_action_still_configures_nothing()
    test_stating_a_default_action_reaches_the_device()
    test_changing_the_action_replaces_it_and_restores_the_old_one()
    test_accept_is_not_a_zone_default()
    test_removing_the_action_removes_it_from_the_device()
    test_an_action_the_zone_model_does_not_have_is_refused()
    test_the_zone_exists_before_its_default_is_set()
    print("\nzone default action: every check passed")
