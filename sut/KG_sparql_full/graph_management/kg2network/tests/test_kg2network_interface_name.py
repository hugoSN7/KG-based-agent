"""An interface name is a path into the device's configuration tree.

The read tools hand an agent a disambiguated display string so it can tell two ports
of the same name apart, `ethernet-1/30 subinterface 0 @ leaf1_SRLinux`. Observed live:
an agent wrote that string back as the name of an interface node, and the compiler
rendered it straight into `set / interface ... admin-state enable`. SR Linux happened
to reject the '@', so nothing was misconfigured, but a name that parses would have
addressed something the graph never named.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_admin_evidence,
)

SRL = {"leaf1": "nokia_srlinux"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRLinux"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
"""

IFACE = """
:L3_leaf1_port a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{label}"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRL_leaf1 ;
    :interfaceAdminStatus "{state}" .
"""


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
            admin_evidence=fixture_admin_evidence(before_ctx, after_ctx))


def _lines(plan):
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    return [line for change in plan.to_ani()["changes"] for line in change["commands"]]


def test_a_real_interface_name_still_compiles() -> None:
    """Calibration. Every shape the shipped graphs use has to keep working."""
    for name in ("ethernet-1/1", "ethernet-1/10.0", "mgmt0", "eth2", "eth1.10"):
        before = BASE + IFACE.format(label=name, state="down")
        after = BASE + IFACE.format(label=name, state="up")
        commands = _lines(_plan(before, after))
        assert commands and all(name.split(".")[0] in line for line in commands), \
            (name, commands)
    print("  real names: all five shipped shapes still compile")


def test_a_display_string_written_back_as_a_name_is_refused() -> None:
    before = BASE + IFACE.format(
        label="ethernet-1/30 subinterface 0 @ leaf1_SRLinux", state="down")
    after = BASE + IFACE.format(
        label="ethernet-1/30 subinterface 0 @ leaf1_SRLinux", state="up")
    plan = _plan(before, after)
    assert plan.unrepresentable, "a display string must not reach the device"
    why = plan.unrepresentable[0].why
    assert "not an interface name" in why, why
    print("  display string: refused instead of rendered into a command")


def test_prose_is_refused_too() -> None:
    for junk in ("the uplink port", "ethernet-1/1;reboot", "port <eth1>"):
        after = BASE + IFACE.format(label=junk, state="up")
        plan = _plan(BASE, after)
        assert plan.unrepresentable, f"{junk!r} must not reach the device"
    print("  prose and punctuation: refused")


def test_the_literal_spelling_is_checked_too() -> None:
    """Agents write a name where the ontology asks for a reference.

    Both the address and the hook emitters accept that, which is right -- it is what
    agents actually do. Guarding only the reference path left the literal one open,
    and an adversarial pass reproduced the same command through it.
    """
    from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
    assert GraphContext.is_interface_name("ethernet-1/30")
    assert not GraphContext.is_interface_name("ethernet-1/30.0 @ leaf1_SRLinux")

    poisoned = BASE + IFACE.format(
        label="ethernet-1/30.0 @ leaf1_SRLinux", state="up") + """
:IP_leaf1_addr a :L3Address, owl:NamedIndividual ;
    rdfs:label "10.0.0.1/24"@en ; :factKind "configuration" ;
    :hasIpValue "10.0.0.1/24" ;
    :ipAttachedTo "ethernet-1/30.0 @ leaf1_SRLinux" .
"""
    plan = _plan(BASE, poisoned)
    for line in [c for ch in plan.to_ani()["changes"] for c in ch["commands"]]:
        assert "@" not in line, line
    print("  literal path: the display string never reaches a command")


def test_a_trailing_newline_cannot_split_one_command_into_two() -> None:
    """Python's `$` matches before a trailing newline, so `\\Z` is the right anchor.

    A label ending in a newline passed the first version of this rule and would have
    been written into `set / interface <name> admin-state enable`, splitting one
    command into two lines. Asserted against the checker directly: Turtle has no way
    to hold a raw newline in a short string, so the graph route cannot express it.
    """
    from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
    assert GraphContext.is_interface_name("ethernet-1/1")
    assert not GraphContext.is_interface_name("ethernet-1/1\n")
    assert not GraphContext.is_interface_name("ethernet-1/1\nsecond")
    print("  trailing newline: refused")


def test_a_zone_name_is_not_judged_by_the_interface_rule() -> None:
    """`_zones` reads a :SecurityZone, whose name follows no interface spelling."""
    zoned = BASE + """
:SecurityZone_leaf1_DMZ a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "DMZ"@en ; :factKind "configuration" ; :zoneOnDevice :OS_SRL_leaf1 .
""" + IFACE.format(label="eth1.10", state="up").replace(
        ':interfaceAdminStatus "up"',
        ':interfaceAdminStatus "up" ;\n    :interfacePartOfZone :SecurityZone_leaf1_DMZ')
    plan = _plan(BASE, zoned, kinds={"leaf1": "vyos"})
    assert not any("is not an interface name" in u.why for u in plan.unrepresentable), \
        [u.why for u in plan.unrepresentable]
    print("  zone name: judged by its own rule, not the interface one")


if __name__ == "__main__":
    test_a_real_interface_name_still_compiles()
    test_a_display_string_written_back_as_a_name_is_refused()
    test_prose_is_refused_too()
    test_the_literal_spelling_is_checked_too()
    test_a_trailing_newline_cannot_split_one_command_into_two()
    test_a_zone_name_is_not_judged_by_the_interface_rule()
    print("\ninterface name: every check passed")
