"""The SR Linux backend must produce the syntax the shipped healthy states use.

`benchmarks/testbeds/containerlab/sme01-small/states/healthy.json` is a reviewed, applied
configuration, so it is ground truth for what the lab accepts. Comparing against it
catches a dialect drift that a unit test written from the same assumption would not.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402

HEALTHY = (Path(__file__).resolve().parents[5]
           / "benchmarks/testbeds/containerlab/sme01-small/states/healthy.json")

ROUTE_RE = re.compile(
    r"^set / network-instance (?P<ni>\S+) static-routes route (?P<prefix>\S+) "
    r"next-hop-group (?P<group>\S+) admin-state enable$")
GROUP_RE = re.compile(
    r"^set / network-instance (?P<ni>\S+) next-hop-groups group (?P<group>\S+) "
    r"nexthop (?P<index>\d+) ip-address (?P<address>\S+) admin-state enable$")


def _srl_commands() -> list[dict]:
    payload = json.loads(HEALTHY.read_text())
    return [c for c in payload["commands"] if c.get("mode") == "srl_cli"]


def test_static_route_matches_ground_truth() -> None:
    backend = backend_for("nokia_srlinux")
    checked = 0
    for entry in _srl_commands():
        match = ROUTE_RE.match(entry["command"])
        if not match:
            continue
        produced = backend.static_route(
            prefix=match["prefix"], next_hop=None, discard=False, group=match["group"])
        assert produced == entry["command"], (
            f"\n  ground truth: {entry['command']}\n  produced    : {produced}")
        checked += 1
    assert checked >= 4, f"expected several route commands in the healthy state, saw {checked}"
    print(f"  static_route      : {checked} commands match ground truth")


def test_next_hop_group_matches_ground_truth() -> None:
    backend = backend_for("nokia_srlinux")
    checked = 0
    for entry in _srl_commands():
        match = GROUP_RE.match(entry["command"])
        if not match:
            continue
        produced = backend.next_hop_group(
            group=match["group"], index=int(match["index"]), address=match["address"])
        assert produced == entry["command"], (
            f"\n  ground truth: {entry['command']}\n  produced    : {produced}")
        checked += 1
    assert checked >= 4, f"expected several group commands, saw {checked}"
    print(f"  next_hop_group    : {checked} commands match ground truth")


def test_blackhole_and_delete_are_wellformed() -> None:
    backend = backend_for("nokia_srlinux")
    # `route <p> blackhole` is not in this release's schema: the live leaf answers
    # "Parsing error: Unknown token 'blackhole'". The schema hangs blackhole under
    # next-hop-groups, so a discard is a route into the namespaced blackhole group,
    # which discard_group() defines.
    blackhole = backend.static_route(
        prefix="10.0.0.0/16", next_hop=None, discard=True, group=None)
    assert blackhole == (
        "set / network-instance default static-routes route 10.0.0.0/16 "
        f"next-hop-group {backend.DISCARD_GROUP} admin-state enable"), blackhole
    group_name, define = backend.discard_group()
    assert group_name == backend.DISCARD_GROUP
    assert define == (
        "set / network-instance default next-hop-groups group "
        f"{backend.DISCARD_GROUP} blackhole"), define
    delete = backend.delete_static_route(prefix="10.0.0.0/16")
    assert delete == "delete / network-instance default static-routes route 10.0.0.0/16"
    # ANI rejects a command carrying ';' or a newline; every emitted line must be single.
    for command in (blackhole, delete):
        assert ";" not in command and "\n" not in command
    print("  blackhole/delete  : well-formed, ANI-safe")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\n모든 문법 검증 통과")
