"""Explicit native evidence for positive firewall compiler fixtures."""
from __future__ import annotations

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import (
    FirewallNativeEvidence,
    FirewallRuleNativeValue,
    FirewallRulesetNativeValue,
    RuleSeat,
    RuleValue,
    RulesetSeat,
    _project,
    _reduce_rules,
    _reduce_rulesets,
)


def _rule_leaves(value: RuleValue):
    leaves: list[tuple[tuple[str, ...], str | None]] = [
        (("action",), value.action),
    ]
    if value.protocol is not None:
        leaves.append((("protocol",), value.protocol))
    if value.destination_port is not None:
        leaves.append((("destination", "port"), value.destination_port))
    if value.source is not None:
        leaves.append((("source", "address"), value.source))
    if value.destination is not None:
        leaves.append((("destination", "address"), value.destination))
    leaves.extend((("state", state), None) for state in value.state)
    return tuple(sorted(leaves, key=lambda leaf: (leaf[0], leaf[1] or "")))


def _srl_rule_leaves(value: RuleValue):
    """The same rule as the SR Linux evidence reader flattens it."""
    leaves: list[tuple[tuple[str, ...], str | None]] = [
        (("action", value.action), None),
    ]
    if value.protocol is not None:
        leaves.append((("match", "ipv4", "protocol"), value.protocol))
    if value.destination_port is not None:
        leaves.append((("match", "transport", "destination-port", "value"),
                       value.destination_port))
    if value.source is not None:
        leaves.append((("match", "ipv4", "source-ip", "prefix"), value.source))
    if value.destination is not None:
        leaves.append((("match", "ipv4", "destination-ip", "prefix"), value.destination))
    return tuple(sorted(leaves, key=lambda leaf: (leaf[0], leaf[1] or "")))


_SRL_KINDS = frozenset({"nokia_srlinux"})


def _rule_native(seat: RuleSeat, value: RuleValue,
                 before: GraphContext) -> FirewallRuleNativeValue:
    if before.kind_of(seat.target) in _SRL_KINDS:
        return FirewallRuleNativeValue(value, _srl_rule_leaves(value), platform="srlinux")
    return FirewallRuleNativeValue(value, _rule_leaves(value))


def fixture_firewall_evidence(
        before: GraphContext, after: GraphContext) -> FirewallNativeEvidence:
    """Declare that source native state equals RDF and new seats are vacant.

    This is deliberately test-only.  Production obtains the same shape from structured
    ``get_running_config`` data and treats every missing key as unknown.
    """
    old_projection, new_projection = _project(before), _project(after)
    old_rules, _old_rule_conflicts = _reduce_rules(old_projection.rules)
    new_rules, _new_rule_conflicts = _reduce_rules(new_projection.rules)
    old_rulesets, _old_ruleset_conflicts = _reduce_rulesets(
        old_projection.rulesets)
    new_rulesets, _new_ruleset_conflicts = _reduce_rulesets(
        new_projection.rulesets)

    rules: dict[RuleSeat, FirewallRuleNativeValue | None] = {
        seat: _rule_native(seat, record.value, before)
        for seat, record in old_rules.items()
    }
    for seat in new_rules:
        rules.setdefault(seat, None)

    rulesets: dict[RulesetSeat, FirewallRulesetNativeValue | None] = {}
    for seat, record in old_rulesets.items():
        # An SR Linux filter has no default-action leaf (the evidence reader
        # yields leaves=() with the implicit "accept"); VyOS carries the leaf.
        if before.kind_of(seat.target) in _SRL_KINDS or record.default_action is None:
            leaves = ()
        else:
            leaves = ((("default-action",), record.default_action),)
        rulesets[seat] = FirewallRulesetNativeValue(
            default_action=record.default_action,
            leaves=leaves,
            rule_orders=frozenset(
                rule_seat.order for rule_seat in old_rules
                if rule_seat.target == seat.target
                and rule_seat.ruleset == seat.name),
        )
    for seat in new_rulesets:
        rulesets.setdefault(seat, None)
    return FirewallNativeEvidence(rules=rules, rulesets=rulesets)


__all__ = ["fixture_firewall_evidence"]
