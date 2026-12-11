"""Two individuals contesting one place on the device.

Every emitter renders ONE individual, and each rendering here is correct on its
own. What no emitter can see is another individual moving into the place this one
is vacating, so the plan composes two locally-correct sequences into a corrupting
one:

    delete 10.0.0.1/24     <- IP_A leaving the value
    set 10.0.0.2/24        <- IP_A arriving at the other one
    delete 10.0.0.2/24     <- IP_B leaving the value A just took
    set 10.0.0.1/24        <- IP_B arriving

The interface ends up holding one address where the target graph describes two,
and the rollback is the same shape, so it loses one as well. Firewall rules
exchanging positions 10 and 20 are the same cycle, and so is a rule moving onto a
position an unchanged rule already holds -- except that one leaves no trace in the
command list at all, because the occupant is unchanged and emits nothing.

Ordering does not fix this in general. Vacate-before-populate repairs the swaps
and breaks zone membership, where the device refuses to commit an empty zone and
the install has to come first. Nor is a swap always a native no-op: the two
individuals may hang off different things. So the compiler refuses, names both
sides, and the run reports a gap instead of shipping a sequence that silently
drops half of what it was asked for.

What must NOT be refused is a single individual's own two-step -- clearing a
rule's state node before rebuilding it is how a multi-valued matcher narrows --
and the ordinary single-individual edits either side of these cases.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_audit_regressions import BASE as ADDR_BASE  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_audit_regressions import _plan as _addr_plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_zone import VYOS, _graph, _lines, _payload, _plan  # noqa: E402

# baseV2 states an address as a literal on its interface, so ``name`` no longer
# names an individual; two "exchanging" addresses are the same literal set.
ADDRESS = """
:L3_fw_eth1 :interfaceAddress "{value}" .
"""

RULE = """
:FWRule_{name} a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "{order}"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK ;
    :fw_order "{order}"^^xsd:integer ;
    :fw_action "{action}" .
"""


def _addresses(first: str, second: str) -> str:
    return (ADDR_BASE + ADDRESS.format(name="A", value=first)
            + ADDRESS.format(name="B", value=second))


def _rules(*rules: tuple[str, int, str]) -> str:
    return "".join(RULE.format(name=name, order=order, action=action)
                   for name, order, action in rules)

L1_L2_BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_SRL_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:L1_p a :L1Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :belongsTo :PhysicalChassis_leaf1{one} .
:L2_p a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_SRL_leaf1{two} .
"""

SRL = {"leaf1": "nokia_srlinux"}
DOWN = ' ;\n    :interfaceAdminStatus "down"'
UP = ' ;\n    :interfaceAdminStatus "up"'


def _layers(one: str, two: str) -> str:
    return L1_L2_BASE.format(one=one, two=two)


def _apply_addresses(state: set, lines: list) -> set:
    out = set(state)
    for line in lines:
        found = re.match(r"(set|delete) interfaces ethernet \S+ address (\S+)$", line)
        if found:
            verb, value = found.groups()
            out.add(value) if verb == "set" else out.discard(value)
    return out


def _apply_rules(state: dict, lines: list) -> dict:
    out = dict(state)
    for line in lines:
        found = re.match(r"set firewall ipv4 name \S+ rule (\d+) action (\S+)$", line)
        if found:
            out[found.group(1)] = found.group(2)
            continue
        found = re.match(r"delete firewall ipv4 name \S+ rule (\d+)$", line)
        if found:
            out.pop(found.group(1), None)
    return out


def test_two_addresses_exchanging_values_end_up_both_installed() -> None:
    """Exchanging the values leaves the interface's literal set, and the device, unchanged."""
    plan = _addr_plan(_addresses("10.0.0.1/24", "10.0.0.2/24"),
                      _addresses("10.0.0.2/24", "10.0.0.1/24"))
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    forward = [line for change in plan.to_ani()["changes"]
               for line in change["commands"]]
    assert forward == []
    ended = _apply_addresses({"10.0.0.1/24", "10.0.0.2/24"}, forward)
    assert ended == {"10.0.0.1/24", "10.0.0.2/24"}, ended
    print("  address swap: native member set is already exact, no command needed")


def test_one_address_changing_value_still_compiles() -> None:
    """The ordinary edit either side of the cycle must be untouched."""
    plan = _addr_plan(ADDR_BASE + ADDRESS.format(name="A", value="10.0.0.1/24"),
                      ADDR_BASE + ADDRESS.format(name="A", value="10.0.0.9/24"))
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = [line for change in plan.to_ani()["changes"]
               for line in change["commands"]]
    ended = _apply_addresses({"10.0.0.1/24"}, forward)
    assert ended == {"10.0.0.9/24"}, ended
    print("  one address moved: still one address, the new one")


def test_two_rules_exchanging_positions_keep_both() -> None:
    plan = _plan(_graph(rule=_rules(("A", 10, "accept"), ("B", 20, "drop"))),
                 _graph(rule=_rules(("A", 20, "accept"), ("B", 10, "drop"))),
                 VYOS)
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    forward = _lines(_payload(plan))
    ended = _apply_rules({"10": "accept", "20": "drop"},
                         forward)
    assert ended == {"10": "drop", "20": "accept"}, ended
    print("  rule position swap: both rules survive, exchanged")


def test_replacing_a_rule_with_a_differently_named_individual() -> None:
    """An agent writes its own IRIs, so a repair is often a removal and an addition.

    One position, one occupant on each side. The complete source-seat fixture makes
    destructive replacement compensable; without that evidence this must refuse.
    """
    plan = _plan(_graph(rule=_rules(("OLD", 10, "accept"))),
                 _graph(rule=_rules(("NEW", 10, "drop"))), VYOS)
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    forward = _lines(_payload(plan))
    assert forward[0].startswith("delete "), forward
    ended = _apply_rules({"10": "accept"}, forward)
    assert ended == {"10": "drop"}, ended
    print("  rule renamed by an agent: exact preimage cleared then installed")


def test_moving_onto_an_occupied_position_is_refused() -> None:
    """Ordering cannot help here: the target graph asks for two rules at one number.

    The occupant is unchanged, so it emits nothing and there is no command to order
    against. Caught in the graph instead, because SHACL has no cross-individual
    uniqueness constraint to catch it earlier.
    """
    plan = _plan(_graph(rule=_rules(("A", 10, "accept"), ("B", 20, "drop"))),
                 _graph(rule=_rules(("A", 20, "accept"), ("B", 20, "drop"))),
                 VYOS)
    assert plan.commands == [], [c.command for c in plan.commands]
    assert plan.unrepresentable, "one position holds one rule"
    assert "a position holds one rule" in plan.unrepresentable[0].why
    print("  occupied position: refused from the graph, not from the commands")


def test_a_rules_own_two_step_is_not_a_collision() -> None:
    """Clearing a node and rebuilding it is one individual's own sequence."""
    stateful = RULE.format(name="A", order=10, action="accept").replace(
        ':fw_action "accept" .', ':fw_action "accept" ;\n    :fw_state "established" ;'
                                 '\n    :fw_state "related" .')
    narrowed = RULE.format(name="A", order=10, action="accept").replace(
        ':fw_action "accept" .', ':fw_action "accept" ;\n    :fw_state "related" .')
    commands = _lines(_payload(_plan(_graph(rule=stateful), _graph(rule=narrowed), VYOS)))
    assert "delete firewall ipv4 name FINANCE-TO-UPLINK rule 10 state" in commands, commands
    assert "set firewall ipv4 name FINANCE-TO-UPLINK rule 10 state related" in commands, \
        commands
    print("  same individual clearing then rebuilding: untouched")


def test_a_layer_that_states_nothing_does_not_contradict_one_that_does() -> None:
    """L1 shut and L2 silent is ONE previous state, not two.

    `_rollback` restores enabled when the previous side states no admin status,
    which is a safe default rather than a reading of the device. Weighed against
    L1's actual `down` it looked like a contradiction and withdrew a repair the
    graph describes perfectly well.
    """
    plan = _plan(_layers(DOWN, ""), _layers(UP, UP), SRL)
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    changes = plan.to_ani()["changes"]
    assert [line for c in changes for line in c["commands"]] == [
        "set / interface ethernet-1/1 admin-state enable"], changes
    undos = [line for c in changes for line in c["rollback_commands"]]
    # Whichever individual compiled first, the leaf ends where the graph stated it.
    # The fallback compensation is dropped rather than composed with the asserted
    # one, so this does not come down to compilation order.
    assert undos == ["set / interface ethernet-1/1 admin-state disable"], undos
    print("  one layer silent: compiled, and the undo is the state that was stated")


def test_layers_that_agree_still_compile() -> None:
    plan = _plan(_layers(DOWN, DOWN), _layers(UP, UP), SRL)
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    changes = plan.to_ani()["changes"]
    assert [line for c in changes for line in c["rollback_commands"]] == [
        "set / interface ethernet-1/1 admin-state disable"], changes
    print("  layers agreeing: one line, one undo")


def test_two_asserted_and_different_undos_are_refused() -> None:
    """The audit itself, exercised directly.

    No emitter shipped here can produce this pair. An interface's admin state is a
    binary leaf, so two individuals rendering the same forward have both moved to
    the same value, which means both moved FROM the same value and undo it
    identically. The audit stays as a guard over `to_ani`'s duplicate-forward rule,
    and is tested where it can be reached rather than through a graph that cannot
    reach it.
    """
    from sut.KG_sparql_full.graph_management.kg2network.compile import _refuse_ambiguous_compensation
    from sut.KG_sparql_full.graph_management.kg2network.model import Command, Delta, Plan
    line = "set / interface ethernet-1/1 admin-state enable"
    plan = Plan(commands=[
        Command(target="leaf1", command=line, order=10, iri=":A", reason="",
                rollback="set / interface ethernet-1/1 admin-state disable"),
        Command(target="leaf1", command=line, order=10, iri=":B", reason="",
                rollback="delete / interface ethernet-1/1 admin-state"),
    ])
    _refuse_ambiguous_compensation(plan, Delta(changes=[]))
    assert plan.commands == [], [c.command for c in plan.commands]
    assert {u.iri for u in plan.unrepresentable} == {":A", ":B"}, plan.unrepresentable

    # And the same pair with one side marked as a fallback is left alone.
    plan = Plan(commands=[
        Command(target="leaf1", command=line, order=10, iri=":A", reason="",
                rollback="set / interface ethernet-1/1 admin-state disable"),
        Command(target="leaf1", command=line, order=10, iri=":B", reason="",
                rollback=line, rollback_inferred=True),
    ])
    _refuse_ambiguous_compensation(plan, Delta(changes=[]))
    assert len(plan.commands) == 2, plan.commands
    assert plan.unrepresentable == [], plan.unrepresentable
    print("  audit itself: two asserted undos refused, a fallback undo ignored")


def _without_l1(two: str) -> str:
    """The same device with no :L1Interface individual at all."""
    header = L1_L2_BASE.split(":L1_p a :L1Interface")[0]
    return header + """:L2_p a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_SRL_leaf1{two} .
""".format(two=two)


def test_the_audits_are_total_over_the_lifecycle() -> None:
    """Neither audit may raise, whatever mix of ADDED, REMOVED and MODIFIED it sees.

    They run after the per-change exception boundary has closed, so anything they
    raise escapes `compile_delta` entirely and takes a delta that had already
    compiled with it.

    Each row pins the plan rather than its type: a check that only asserts a list
    came back passes wholesale command loss.
    """
    absent = L1_L2_BASE.split(":L1_p a :L1Interface")[0]
    enable = "set / interface ethernet-1/1 admin-state enable"
    matrix = [
        ("L1 added beside a modified L2", _without_l1(DOWN), _layers(UP, UP),
         [enable], []),
        ("L1 removed beside a modified L2", _layers(DOWN, DOWN), _without_l1(UP),
         [enable], []),
        # With no source claim there is no exact admin state to restore. Native-seat
        # planning refuses instead of manufacturing an enabled rollback.
        ("both added", absent, _layers(UP, UP), [], [":L1_p", ":L2_p"]),
        ("both removed", _layers(UP, UP), absent, [], [":L1_p", ":L2_p"]),
    ]
    for name, before, after, expected, refused in matrix:
        plan = _plan(before, after, SRL)
        lines = [line for change in plan.to_ani()["changes"]
                 for line in change["commands"]]
        assert lines == expected, f"{name}: {lines}"
        assert sorted(u.iri for u in plan.unrepresentable) == sorted(refused), \
            f"{name}: {[u.iri for u in plan.unrepresentable]}"
        print(f"  lifecycle {name}: {len(lines)} commands, {len(refused)} refused")


if __name__ == "__main__":
    test_two_addresses_exchanging_values_end_up_both_installed()
    test_one_address_changing_value_still_compiles()
    test_two_rules_exchanging_positions_keep_both()
    test_replacing_a_rule_with_a_differently_named_individual()
    test_moving_onto_an_occupied_position_is_refused()
    test_a_rules_own_two_step_is_not_a_collision()
    test_a_layer_that_states_nothing_does_not_contradict_one_that_does()
    test_layers_that_agree_still_compile()
    test_two_asserted_and_different_undos_are_refused()
    test_the_audits_are_total_over_the_lifecycle()
    print("\ncollision: every check passed")
