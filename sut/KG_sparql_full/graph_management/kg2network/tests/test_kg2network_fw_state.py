"""A rule's connection states must survive the round trip to the device.

`:fw_state` reached the ontology and the VyOS parser after the rest of the rule
did. Until the compiler read it, a rule the graph described in full still came
out of this compiler without it, and on the shipped firewall that is not a lost
detail but an inverted rule: every one of the 20 rulesets on sme01-fw opens with

    set firewall ipv4 name <R> rule 10 action accept
    set firewall ipv4 name <R> rule 10 state established
    set firewall ipv4 name <R> rule 10 state related

and nothing else -- no source, no destination, no port, no protocol -- above a
`default-action drop`. Rendered without the two state lines, rule 10 reads
"accept anything from anywhere", it is first, and first match wins: the
ruleset's real policy and its default both become unreachable. A repair that
reinstalls rule 10 would open the firewall it was asked to fix.

What is checked here:

  - a rule the graph gives states installs them, in the spelling the shipped
    healthy state uses;
  - the states are absent from the command list when the graph states none, and
    no "any" is invented for them;
  - a graph that drops the states clears the node on the device rather than
    leaving the old ones behind;
  - the rollback of that puts both states back;
  - a state netfilter does not track is refused rather than interpolated into a
    device path;
  - SR Linux refuses a stateful rule instead of installing a wider one.
"""
from __future__ import annotations

import sys
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_zone import (  # noqa: E402
    HEALTHY, RULESET, VYOS, _graph, _lines, _payload, _plan,
)

SRLINUX = {"fw-int": "nokia_srlinux"}

STATES = ';\n    :fw_state "established" ; :fw_state "related" '

RULE = """
:FWRule_fw-int_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw-int_FINANCE-TO-UPLINK ;
    :fw_order "10"^^xsd:integer ;
    :fw_action "accept" {states}.
"""

ESTABLISHED = "set firewall ipv4 name FINANCE-TO-UPLINK rule 10 state established"
RELATED = "set firewall ipv4 name FINANCE-TO-UPLINK rule 10 state related"
ACCEPT = "set firewall ipv4 name FINANCE-TO-UPLINK rule 10 action accept"


def _rule(states: str = STATES) -> str:
    return RULE.format(states=states)


def test_reference_spelling_is_the_shipped_one() -> None:
    state = HEALTHY.read_text(encoding="utf-8")
    assert ESTABLISHED in state, f"the shipped state no longer spells {ESTABLISHED!r}"
    assert RELATED in state, f"the shipped state no longer spells {RELATED!r}"
    # The premise of this whole file: the rule these states sit on carries no
    # other matcher, and the ruleset below it drops by default.
    assert "set firewall ipv4 name FINANCE-TO-UPLINK default-action drop" in state
    print("  reference: state spelling and the drop default match healthy.json")


def test_reinstalling_a_rule_carries_its_states() -> None:
    changes = _payload(_plan(_graph(), _graph(rule=_rule()), VYOS))
    commands = _lines(changes)
    assert ACCEPT in commands, commands
    assert ESTABLISHED in commands, commands
    assert RELATED in commands, commands
    print("  rule_missing repair: the accept comes back with both states")


def test_a_rule_without_states_invents_none() -> None:
    commands = _lines(_payload(_plan(_graph(), _graph(rule=_rule(states="")), VYOS)))
    assert ACCEPT in commands, commands
    assert not any(" state " in line for line in commands), commands
    print("  no states stated: none installed, and no 'any' invented")


def test_dropping_the_states_clears_them_on_the_device() -> None:
    """The states leaving the graph must leave the device too.

    Same slot, so the rule is edited rather than rebuilt: the accept is
    overwritten and only the matchers the target graph dropped are cleared.
    Without `state` among those matchers the device keeps matching on it, and
    the graph and the device disagree about what the rule does.
    """
    changes = _payload(_plan(_graph(rule=_rule()), _graph(rule=_rule(states="")), VYOS))
    commands = _lines(changes)
    clear = "delete firewall ipv4 name FINANCE-TO-UPLINK rule 10 state"
    assert clear in commands, commands
    assert commands.index(clear) < commands.index(ACCEPT), commands
    rollbacks = _lines(changes, "rollback_commands")
    assert ESTABLISHED in rollbacks, rollbacks
    assert RELATED in rollbacks, rollbacks
    print("  states dropped: node cleared, rollback restores both")


def test_an_untracked_state_is_refused() -> None:
    plan = _plan(_graph(), _graph(rule=_rule(states=';\n    :fw_state "bogus" ')), VYOS)
    assert plan.unrepresentable, "an unknown state must not reach a device path"
    assert "netfilter does not track" in plan.unrepresentable[0].why
    print("  unknown state: refused, not interpolated")


def test_srlinux_refuses_a_stateful_rule() -> None:
    """SR Linux ACLs have no connection tracking, so the states cannot be dropped.

    Installing the entry without them would be the same inversion by another
    route: the rule reaches the device matching more than the graph says.
    """
    plan = _plan(_graph(ruleset=RULESET, pair=""),
                 _graph(ruleset=RULESET, pair="", rule=_rule()), SRLINUX)
    assert plan.unrepresentable, "a stateless platform must refuse, not widen"
    assert "stateless" in plan.unrepresentable[0].why
    print("  srlinux: stateful rule refused instead of installed wider")


if __name__ == "__main__":
    test_reference_spelling_is_the_shipped_one()
    test_reinstalling_a_rule_carries_its_states()
    test_a_rule_without_states_invents_none()
    test_dropping_the_states_clears_them_on_the_device()
    test_an_untracked_state_is_refused()
    test_srlinux_refuses_a_stateful_rule()
    print("\nfw_state: every check passed")
