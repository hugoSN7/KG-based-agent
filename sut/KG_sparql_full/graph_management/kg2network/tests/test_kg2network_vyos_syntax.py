"""The VyOS backend's firewall output must byte-match the reviewed applied config.

Same methodology as the SR Linux syntax test: the ground truth is not vendor
documentation but `benchmarks/testbeds/containerlab/sme01-fw/states/healthy.json`, a state the lab is
known to accept and converge on. Every named-ruleset line there carries `firewall ipv4`,
because the bare `set firewall name ...` tree is VyOS 1.3 and the lab's 1.5 image
rejects it as an invalid path -- a batch that would read back as a failed command.

What is checked here, against the healthy state's own lines:

  - `default-action` lines are reproduced by `firewall_ruleset` byte for byte;
  - `rule N action` and `rule N protocol` lines are reproduced by `firewall_rule`;
  - nothing the backend emits carries a `;` or a newline (one native command each).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/ -> <sut>/ -> sut/ -> bench root.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402

HEALTHY = Path(__file__).resolve().parents[5] / \
    "benchmarks" / "testbeds" / "containerlab" / "sme01-fw" / "states" / "healthy.json"

DEFAULT_ACTION = re.compile(r"^set firewall ipv4 name (\S+) default-action (\S+)$")
RULE_ACTION = re.compile(r"^set firewall ipv4 name (\S+) rule (\d+) action (\S+)$")
RULE_PROTOCOL = re.compile(r"^set firewall ipv4 name (\S+) rule (\d+) protocol (\S+)$")


def _vyos_lines() -> list[str]:
    state = json.loads(HEALTHY.read_text(encoding="utf-8"))
    return [entry["command"] for entry in state["commands"]
            if entry["mode"] == "vyos_cli"]


def test_ruleset_default_action_matches_ground_truth() -> None:
    backend = backend_for("vyosnetworks_vyos")
    checked = 0
    for line in _vyos_lines():
        match = DEFAULT_ACTION.match(line)
        if not match:
            continue
        produced = backend.firewall_ruleset(ruleset=match.group(1),
                                            default_action=match.group(2))
        assert produced == line, (produced, line)
        checked += 1
    assert checked >= 5, f"only {checked} default-action lines found; wrong file?"
    print(f"  default-action     : {checked} healthy lines reproduced byte for byte")


def test_rule_action_and_protocol_match_ground_truth() -> None:
    backend = backend_for("vyosnetworks_vyos")
    actions = protocols = 0
    for line in _vyos_lines():
        match = RULE_ACTION.match(line)
        if match:
            produced = backend.firewall_rule(
                ruleset=match.group(1), order=int(match.group(2)),
                action=match.group(3), protocol=None, destination_port=None,
                source=None, destination=None)[0]
            assert produced == line, (produced, line)
            actions += 1
        match = RULE_PROTOCOL.match(line)
        if match:
            produced = backend.firewall_rule(
                ruleset=match.group(1), order=int(match.group(2)),
                action="accept", protocol=match.group(3), destination_port=None,
                source=None, destination=None)[1]
            assert produced == line, (produced, line)
            protocols += 1
    assert actions >= 5, f"only {actions} rule-action lines found; wrong file?"
    assert protocols >= 1, "no rule-protocol line found; wrong file?"
    print(f"  rules              : {actions} action + {protocols} protocol lines match")


def test_no_line_smuggles_a_second_command() -> None:
    backend = backend_for("vyosnetworks_vyos")
    lines = [backend.firewall_ruleset(ruleset="LAN", default_action="drop"),
             backend.delete_firewall_ruleset(ruleset="LAN"),
             *backend.firewall_rule(ruleset="LAN", order=20, action="accept",
                                    protocol="tcp", destination_port="443",
                                    source="0.0.0.0/0", destination="0.0.0.0/0"),
             *backend.delete_firewall_rule(ruleset="LAN", order=20)]
    for line in lines:
        assert ";" not in line and "\n" not in line, line
    print("  ANI shape          : one native command per line")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nvyos syntax: every check passed")
