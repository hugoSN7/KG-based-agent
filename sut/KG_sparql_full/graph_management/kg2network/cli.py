"""kg2network <faulty-graph> <resolved-graph> [--inventory devices.json]"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import (GraphContext, changes_between, compile_delta, device_configurations,
               diff, load, render)
from .model import Plan
from .backends import supported_kinds
from .emitters import covered_classes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kg2network", description=__doc__)
    ap.add_argument("faulty", type=Path, help="graph of the network as found")
    ap.add_argument("resolved", type=Path, nargs="?",
                    help="graph of the intended network; omit it to render `faulty` whole")
    ap.add_argument("--mode", choices=["delta", "full", "compare"], default="delta",
                    help="delta: commands to get from one graph to the other. "
                         "full: the whole network one graph describes. "
                         "compare: render both and report the difference per device.")
    ap.add_argument("--inventory", type=Path,
                    help='JSON mapping device name -> kind, e.g. {"leaf2": "nokia_srlinux"}')
    ap.add_argument("--next-hop-group-template", default="to-{gateway}")
    ap.add_argument("--json", type=Path, help="write the full plan here")
    ap.add_argument("-v", "--verbose", action="store_true")
    cli = ap.parse_args(argv)

    kinds: dict[str, str] = {}
    if cli.inventory:
        kinds = json.loads(cli.inventory.read_text())

    if cli.mode != "full" and cli.resolved is None:
        ap.error("--mode delta and --mode compare need a second graph")

    before = load(cli.faulty)
    after = load(cli.resolved) if cli.resolved else None

    def context_for(graph):
        return GraphContext(graph, kinds=kinds,
                            next_hop_group_template=cli.next_hop_group_template)

    # Every mode resolves each side against its own graph. A union context makes
    # conflicting literals collapse to whichever rdflib returns first, which silently
    # re-emits the pre-repair value in delta and blinds compare to in-place changes.
    ctx = context_for(before)
    ctx_after = context_for(after) if after is not None else None

    print(f"emitters    : {', '.join(covered_classes())}")
    print(f"backends    : {', '.join(supported_kinds())}")

    #: Individuals only one of the two graphs could render. Empty outside compare, where
    #: there is only one rendering and nothing to be one-sided about.
    compare_blind: set[str] = set()

    if cli.mode == "full":
        plan = render(before, ctx)
        payload = {"changes": []}
        print(f"graph       : {len(before)} triples")
        print(f"rendered    : {len(plan.commands)} command(s) over "
              f"{len(device_configurations(plan))} device(s)")
        print(f"structural  : {len(plan.structural)} individual(s) that configure nothing")
        print()
        for device, commands in device_configurations(plan).items():
            print(f"  [{device}]")
            for command in commands:
                print(f"      {command}")

    elif cli.mode == "compare":
        ctx_before = ctx
        report = changes_between(before, after, ctx_before, ctx_after)
        devices = report["devices"]
        plan = Plan(unrepresentable=report["unrepresentable"],
                    structural=report["structural"])
        # Only the one-sided entries make the comparison unsound; the rest are classes
        # no emitter covers on either side, which is the same coverage figure `full`
        # reports and not a reason to call this comparison failed.
        compare_blind = set(report["one_sided"])
        payload = {"changes": []}
        print(f"graphs      : {len(before)} -> {len(after)} triples")
        print(f"differing   : {len(devices)} device(s)")
        print()
        for device, entry in devices.items():
            print(f"  [{device}]")
            for command in entry["add"]:
                print(f"      + {command}")
            for command in entry["remove"]:
                print(f"      - {command}")
        if not devices:
            print("  (the two graphs render to the same network)")

    else:
        delta = diff(before, after)
        plan = compile_delta(delta, ctx, ctx_after)
        payload = plan.to_ani()
        print(f"graphs      : {len(before)} -> {len(after)} triples")
        print(f"changes     : {len(delta.changes)} "
              f"({sum(1 for c in delta.changes if c.kind.value == 'added')} added, "
              f"{sum(1 for c in delta.changes if c.kind.value == 'removed')} removed, "
              f"{sum(1 for c in delta.changes if c.kind.value == 'modified')} modified)")
        print(f"ignored     : {len(plan.ignored)} observed/deployment-default individuals")
        print()
        if payload["changes"]:
            print("commands:")
            for entry in payload["changes"]:
                print(f"  [{entry['target']}] {entry['reason']}")
                for command in entry["commands"]:
                    print(f"      + {command}")
                for command in entry["rollback_commands"]:
                    print(f"      - {command}")
        else:
            print("commands: none")

    if plan.unrepresentable:
        print()
        print(f"unrepresentable: {len(plan.unrepresentable)}")
        # The individuals that make a comparison untrustworthy come first: the long tail
        # of uncovered classes is identical in both graphs and reading past it to find
        # the one entry that matters is exactly what a reader will not do.
        ordered = sorted(plan.unrepresentable,
                         key=lambda i: (i.iri not in compare_blind, i.iri))
        for item in ordered[:20]:
            mark = "  <- differs between the two graphs" if item.iri in compare_blind else ""
            print(f"  {item.iri} [{item.kind}] {item.why}{mark}")
        if compare_blind:
            print(f"  ({len(compare_blind)} of these render on one side only)")

    # compare renders through its own two contexts, so the outer one has resolved
    # nothing and would report no ambiguity at all.
    reporting = ([ctx_before, ctx_after] if cli.mode == "compare" else [ctx])
    ambiguous = sorted({name for c in reporting for name in c.ambiguous_devices})
    if ambiguous:
        print()
        print(f"device ambiguous in the inventory, refused: {len(ambiguous)}")
        for name in ambiguous[:10]:
            print(f"  {name}")

    if cli.json:
        cli.json.write_text(json.dumps({
            "ani": payload,
            "unrepresentable": [vars(u) for u in plan.unrepresentable],
            "ignored": plan.ignored,
        }, indent=2), encoding="utf-8")
        print(f"\nplan written: {cli.json}")

    # Unrepresentable differences are the failure worth signalling: the graph moved and
    # the network would not follow. In compare that means the individuals only one side
    # could render -- a class neither graph expresses is a coverage gap both modes
    # report, and failing on it made compare exit 1 on pairs delta calls clean.
    if cli.mode == "compare":
        return 1 if compare_blind else 0
    return 1 if plan.unrepresentable else 0


if __name__ == "__main__":
    sys.exit(main())
