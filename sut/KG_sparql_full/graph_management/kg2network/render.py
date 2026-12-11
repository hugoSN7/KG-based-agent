"""Render a whole network from one knowledge graph.

The primary direction: a graph in, the complete configuration of every device out. The
delta path in `diff`/`compile` answers a different question (what must change to get
from one graph to another) and this answers the original one (what does this graph say
the network is).

Both run on the same emitters. An emitter turns one individual into commands, and a full
render is every individual treated as newly added, so covering a new ontology class
extends both paths at once and they cannot drift apart.

Two ways to reach a change set, and they are not redundant:

    render(after) - render(before)   compare the produced configurations
    compile(diff(before, after))     compare the graphs, then produce

The first is what a reviewer can read against a device's running config; the second
touches only what moved and is what an incremental apply wants. Disagreement between
them is a defect in one of the two, which is why `changes_between` exists.
"""
from __future__ import annotations

from typing import Any

from rdflib import Graph

from .compile import compile_delta
from .context import GraphContext
from .diff import _individuals
from .model import Change, ChangeKind, CompilePurpose, Delta, Plan


def render(graph: Graph, ctx: GraphContext) -> Plan:
    """Every command this graph implies, for every device it describes.

    A full render is a projection artifact, and says so: the exactness audit of
    the delta-apply path treats every individual as an authored edit, which for a
    whole graph would refuse every descriptive fact no backend expresses.
    """
    individuals, ignored = _individuals(graph)
    delta = Delta(
        changes=[Change(ChangeKind.ADDED, None, individual)
                 for _, individual in sorted(individuals.items())],
        ignored=sorted(ignored),
    )
    return compile_delta(delta, ctx, ctx, purpose=CompilePurpose.FULL_RENDER)


def device_configurations(plan: Plan, skip: set[str] | None = None) -> dict[str, list[str]]:
    """The rendered plan as one ordered command list per device.

    `skip` drops the commands of named individuals. `changes_between` uses it to keep
    individuals only one side could render out of the comparison.
    """
    grouped: dict[str, list[str]] = {}
    for command in sorted(plan.commands, key=lambda c: (c.target, c.order)):
        # A Command may carry only a compensating line (command is None); it is not part
        # of the configuration this graph describes.
        if command.command is None:
            continue
        if skip and command.iri in skip:
            continue
        grouped.setdefault(command.target, []).append(command.command)
    return grouped


def changes_between(before: Graph, after: Graph, ctx_before: GraphContext,
                    ctx_after: GraphContext) -> dict[str, Any]:
    """Difference between two rendered networks, per device.

    Each graph is rendered through **its own** context. Sharing one context, or building
    it from the union of both graphs, makes the comparison blind to exactly what it
    exists to catch: `rdflib.Graph.value` returns an arbitrary one of two conflicting
    objects, so a next hop changed from .1 to .99, a route moved between devices, or a
    destination prefix rewritten all render identically on both sides and the mode
    reports "no difference" at exit 0.

    Set semantics rather than a line diff: a device's configuration is a set of paths, so
    a command that merely moved in the ordering is not a change while one that appears or
    disappears is. Ordering within a device is preserved in `add` so the result stays
    applicable.

    The two plans' diagnostics are carried out with the report. Dropping them would hide
    the individuals neither side could express, which is the one thing a reader must not
    mistake for "nothing to do".
    """
    old_plan = render(before, ctx_before)
    new_plan = render(after, ctx_after)
    # An individual that renders on one side and raises on the other would otherwise
    # show up as a pure add or a pure remove, indistinguishable from a change the
    # network actually made. Its lines are withheld from the diff and it is reported as
    # a one-sided gap instead, because what the two graphs say about it is unknown, not
    # different.
    blind = ({item.iri for item in old_plan.unrepresentable}
             ^ {item.iri for item in new_plan.unrepresentable})
    old_config = device_configurations(old_plan, skip=blind)
    new_config = device_configurations(new_plan, skip=blind)

    devices: dict[str, dict] = {}
    for device in sorted(set(old_config) | set(new_config)):
        old_commands = old_config.get(device, [])
        new_commands = new_config.get(device, [])
        old_set, new_set = set(old_commands), set(new_commands)
        added = [c for c in new_commands if c not in old_set]
        removed = [c for c in old_commands if c not in new_set]
        if added or removed:
            devices[device] = {"add": added, "remove": removed}

    # An individual neither side can express appears in both plans; report it once.
    seen: set[tuple[str, str]] = set()
    unrepresentable = []
    for item in old_plan.unrepresentable + new_plan.unrepresentable:
        key = (item.iri, item.why)
        if key not in seen:
            seen.add(key)
            unrepresentable.append(item)

    return {
        "devices": devices,
        "unrepresentable": unrepresentable,
        # Only these make the comparison itself unsound. The rest are individuals neither
        # graph can express, which is a coverage figure, not a difference in the network.
        "one_sided": sorted(blind),
        "structural": sorted(set(old_plan.structural) | set(new_plan.structural)),
    }
