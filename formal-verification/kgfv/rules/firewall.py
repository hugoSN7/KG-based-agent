"""Generic firewall rules: each first-match list (a ruleset applied by a
zone-pair policy) analysed over the packet space.

For two rules a before b of one ruleset that match a common packet:

* b is *dead* when every packet it matches is matched by a first -- or, when
  the two are not both ordered, when they match exactly the same packets;
* dead with opposite actions -> FW_POLICY_CONFLICT, dead with the same action
  -> FW_RULE_SHADOWED;
* otherwise opposite actions, both ordered -> FW_FIRST_MATCH_CONFLICT (the
  order decides), an order missing -> FW_ORDER_DEPENDENT.

The four categories are exclusive by construction (one owner per defect). An
accept rule no packet escapes is FW_ANY_ANY_PERMIT. ``covers`` and
``matches_all`` quantify over every packet (∀h), which Z3 decides on the
bit-vector header.

Rules: FW_ANY_ANY_PERMIT, FW_POLICY_CONFLICT, FW_RULE_SHADOWED,
FW_FIRST_MATCH_CONFLICT, FW_ORDER_DEPENDENT.
"""

from __future__ import annotations

import z3

from ..logic.dsl import Clause, Witness, rule


def _pair(N, kind: str):
    def bad(a, b, h, rs):
        ordered = z3.And(N.Ordered(a), N.Ordered(b))
        opposite = z3.Not(N.SameAction(a, b))
        dead = z3.Or(z3.And(ordered, N.covers(a, b)), z3.And(z3.Not(ordered), N.covers(a, b), N.covers(b, a)))
        common = z3.And(N.Listed(a, rs), N.Listed(b, rs), N.Before(a, b), N.match(a, h), N.match(b, h))
        category = {
            "conflict": z3.And(dead, opposite),
            "shadowed": z3.And(dead, z3.Not(opposite)),
            "first-match": z3.And(z3.Not(dead), opposite, ordered),
            "order": z3.And(z3.Not(dead), opposite, z3.Not(ordered)),
        }[kind]
        return z3.And(common, category)

    return bad


def _packet(w: Witness) -> str:
    p = w.packet or {}
    return f"{p.get('protocol')} {p.get('source_ip')} -> {p.get('destination_ip')}:{p.get('port')}"


def _rule_label(w: Witness, name: str) -> str:
    return f"'{w.label(name)}'"


@rule("FW_ANY_ANY_PERMIT")
def any_any(N) -> list[Clause]:
    """No accept rule of a first-match list matches every packet:
    ¬∃r,rs. Listed(r, rs) ∧ Accepting(r) ∧ ∀h. Match(r, h)."""
    return [
        Clause(
            "no-accept-all",
            "warn",
            over=[("r", "FirewallRule")],
            some=[("rs", "FirewallRuleset")],
            never=lambda r, rs: z3.And(N.Listed(r, rs), N.Accepting(r), N.matches_all(r)),
            message=lambda w: f"Rule {_rule_label(w, 'r')} ({w['rs']}) accepts every packet; no packet escapes it (Z3: UNSAT).",
        )
    ]


@rule("FW_POLICY_CONFLICT")
def policy_conflict(N) -> list[Clause]:
    """No rule is dead behind a rule of opposite action."""
    return [
        Clause(
            "no-dead-opposite", "fail",
            over=[("a", "FirewallRule"), ("b", "FirewallRule")], some=[("rs", "FirewallRuleset")], packet=True,
            never=_pair(N, "conflict"),
            message=lambda w: (
                f"In {w['rs']}, every packet rule {_rule_label(w, 'b')} matches is first matched by {_rule_label(w, 'a')} "
                f"(or both match exactly the same packets without a complete order), with opposite actions, e.g. {_packet(w)}."
            ),
        )
    ]


@rule("FW_RULE_SHADOWED")
def shadowed(N) -> list[Clause]:
    """No rule is dead behind a rule of the same action."""
    return [
        Clause(
            "no-dead-same", "warn",
            over=[("a", "FirewallRule"), ("b", "FirewallRule")], some=[("rs", "FirewallRuleset")], packet=True,
            never=_pair(N, "shadowed"),
            message=lambda w: (
                f"In {w['rs']}, every packet rule {_rule_label(w, 'b')} matches is first matched by {_rule_label(w, 'a')} "
                "with the same action: it never changes a verdict."
            ),
        )
    ]


@rule("FW_FIRST_MATCH_CONFLICT")
def first_match(N) -> list[Clause]:
    """No packet is matched by two ordered rules of opposite actions (unless
    one is dead, which FW_POLICY_CONFLICT owns)."""
    return [
        Clause(
            "no-ordered-overlap", "warn",
            over=[("a", "FirewallRule"), ("b", "FirewallRule")], some=[("rs", "FirewallRuleset")], packet=True,
            never=_pair(N, "first-match"),
            message=lambda w: (
                f"In {w['rs']}, packet {_packet(w)} matches {_rule_label(w, 'a')} before {_rule_label(w, 'b')} "
                "with opposite actions; changing their order changes the verdict."
            ),
        )
    ]


@rule("FW_ORDER_DEPENDENT")
def order_dependent(N) -> list[Clause]:
    """Overlapping rules of opposite actions are both ordered."""
    return [
        Clause(
            "ordered-overlap", "warn",
            over=[("a", "FirewallRule"), ("b", "FirewallRule")], some=[("rs", "FirewallRuleset")], packet=True,
            never=_pair(N, "order"),
            message=lambda w: (
                f"Rules {_rule_label(w, 'a')} and {_rule_label(w, 'b')} of {w['rs']} overlap (e.g. {_packet(w)}) with opposite "
                "actions but lack a complete fw_order: their first-match outcome is not stated by the KG."
            ),
        )
    ]
