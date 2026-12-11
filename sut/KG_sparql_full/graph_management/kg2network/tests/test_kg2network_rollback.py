"""Applying a plan and then its compensation must return the device to where it started.

Simulates a device as a set of configuration lines: a `set` adds, a `delete` removes
every line under that path. Crude, but enough to catch a compensation that is truncated,
mis-ordered, or self-cancelling, which is exactly what three of the reviewed defects were.
"""
from __future__ import annotations

import sys
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network.model import Command, Plan  # noqa: E402


def apply(state: set[str], commands: list[str]) -> set[str]:
    """A device as a path -> value store.

    `set <path> <value>` replaces the value at that path, because a configuration leaf
    holds one value: setting an action to accept and then to drop leaves drop, not both.
    Modelling it as a bare set of lines would let a compensation look correct while the
    device still carried the value it was supposed to have replaced.
    """
    out = set(state)
    for command in commands:
        if command.startswith("delete "):
            path = command[len("delete "):]
            out = {line for line in out if not line.startswith(f"set {path}")}
            continue
        path = command.rsplit(" ", 1)[0]
        out = {line for line in out if not line.startswith(path + " ")}
        out.add(command)
    return out


def _cycle(plan: Plan, start: set[str]) -> tuple[set[str], set[str]]:
    payload = plan.to_ani()
    after = set(start)
    for change in payload["changes"]:
        after = apply(after, change["commands"])
    restored = set(after)
    for change in payload["changes"]:
        restored = apply(restored, change["rollback_commands"])
    return after, restored


def test_rekeyed_route_ends_in_the_intended_state() -> None:
    start = {"set protocols static route 10.0.0.0/16 next-hop 10.255.255.2"}
    plan = Plan(commands=[
        Command("fw", "delete protocols static route 10.0.0.0/16",
                "set protocols static route 10.0.0.0/16 next-hop 10.255.255.2",
                "re-keyed", 30),
        Command("fw", "set protocols static route 10.0.0.0/16 next-hop 10.255.255.9",
                "delete protocols static route 10.0.0.0/16", "re-keyed", 30),
    ])
    after, restored = _cycle(plan, start)
    assert after == {"set protocols static route 10.0.0.0/16 next-hop 10.255.255.9"}, after
    assert restored == start, restored
    print("  re-keyed route    : forward reaches intent, rollback returns to start")


def test_multiline_firewall_rule_is_fully_restored() -> None:
    """A modified rule is replaced in both directions, so no dropped field survives."""
    from sut.KG_sparql_full.graph_management.kg2network.emitters.firewall import FirewallRuleEmitter
    base = "set firewall name LAN rule 20"
    delete = "delete firewall name LAN rule 20"
    # The old rule carried a source address; the new one drops it and adds a port. A
    # compensation that only re-set the old fields would leave the port behind.
    start = {f"{base} action drop", f"{base} protocol tcp",
             f"{base} source address 10.0.0.0/24"}
    forward = [delete, f"{base} action accept", f"{base} protocol tcp",
               f"{base} destination port 443"]
    undo = [delete, f"{base} action drop", f"{base} protocol tcp",
            f"{base} source address 10.0.0.0/24"]
    plan = Plan(commands=FirewallRuleEmitter._pair("fw", forward, undo, "widened"))

    payload = plan.to_ani()
    recorded = payload["changes"][0]["rollback_commands"]
    assert len(recorded) == len(undo), f"compensation truncated: {recorded}"
    assert payload["changes"][0]["commands"] == forward, "forward list altered"

    after, restored = _cycle(plan, start)
    assert f"{base} destination port 443" in after, after
    assert f"{base} source address 10.0.0.0/24" not in after, "dropped field survived"
    assert restored == start, f"\n  expected: {sorted(start)}\n  restored: {sorted(restored)}"
    print(f"  firewall rule     : replaced both ways, {len(recorded)} lines kept, restored")


def test_compensation_longer_than_forward_is_not_duplicated() -> None:
    """Surplus compensation rides on command=None, never on a repeated forward line."""
    from sut.KG_sparql_full.graph_management.kg2network.emitters.firewall import FirewallRuleEmitter
    forward = ["set firewall name LAN rule 20 action accept"]
    undo = ["delete firewall name LAN rule 20",
            "set firewall name LAN rule 20 action drop",
            "set firewall name LAN rule 20 protocol tcp"]
    commands = FirewallRuleEmitter._pair("fw", forward, undo, "x")
    payload = Plan(commands=commands).to_ani()["changes"][0]
    assert payload["commands"] == forward, f"forward duplicated: {payload['commands']}"
    assert len(payload["rollback_commands"]) == len(undo), payload["rollback_commands"]
    print("  surplus undo      : carried without duplicating a forward command")


def test_no_rollback_is_not_silently_dropped() -> None:
    plan = Plan(commands=[
        Command("leaf1", "set / network-instance default next-hop-groups group g "
                         "nexthop 1 ip-address 10.0.0.1 admin-state enable", None, "grp", 29),
        Command("leaf1", "set / network-instance default static-routes route 10.1.0.0/24 "
                         "next-hop-group g admin-state enable",
                "delete / network-instance default static-routes route 10.1.0.0/24", "rt", 30),
    ])
    payload = plan.to_ani()
    assert len(payload["changes"][0]["commands"]) == 2
    # One command carries no compensation, so the lists differ in length by design; what
    # matters is that the one that exists is recorded.
    assert len(payload["changes"][0]["rollback_commands"]) == 1
    print("  partial rollback  : recorded, not dropped")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\n롤백 왕복 검증 통과")
