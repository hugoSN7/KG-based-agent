"""Ownership is a property of the graph, not of set iteration order.

The walk from an individual to its device follows a chain of predicates, and several
of those predicates are set-valued. It used to continue from one arbitrary member of a
fan-out, so which branch it took depended on hash order. Observed on a real episode
pair: the same two graphs compiled to 12 commands, or to 8 with one refusal, or to 4
with two, across runs of the same code on the same input.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

VYOS = {"fw": "vyos"}

#: One ruleset applied by two zone pairs. Only one of the pairs names zones that reach
#: a device, which is the shape that made the answer depend on which branch was taken.
FORK = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ; :hostedOn :PhysicalChassis_fw .

:SecurityZone_fw_GUEST a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "GUEST"@en ; :factKind "configuration" ; :zoneOnDevice :OS_VyOS_fw .
:SecurityZone_fw_DMZ a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "DMZ"@en ; :factKind "configuration" ; :zoneOnDevice :OS_VyOS_fw .

# A zone an agent minted that names no device. The walk reaches a dead end here.
:SecurityZone_orphan a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "ORPHAN"@en ; :factKind "configuration" .

:FirewallRuleset_MINTED a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "MINTED"@en ; :factKind "configuration" ; :rulesetDefaultAction "drop" .

:ZonePairPolicy_reaching a :ZonePairPolicy, owl:NamedIndividual ; :factKind "configuration" ;
    :policyFromZone :SecurityZone_fw_GUEST ;
    :policyToZone :SecurityZone_fw_DMZ ;
    :policyUsesRuleset :FirewallRuleset_MINTED .
:ZonePairPolicy_dead_end a :ZonePairPolicy, owl:NamedIndividual ; :factKind "configuration" ;
    :policyFromZone :SecurityZone_orphan ;
    :policyToZone :SecurityZone_orphan ;
    :policyUsesRuleset :FirewallRuleset_MINTED .
"""

RULE = """
:FirewallRule_MINTED_20 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "20"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_MINTED ;
    :fw_order "20"^^xsd:integer ; :fw_action "accept" .
"""


def _plan(before_ttl: str, after_ttl: str, kinds=VYOS):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def test_a_fan_out_is_followed_on_every_branch() -> None:
    plan = _plan(FORK, FORK + RULE)
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    commands = [c for ch in plan.to_ani()["changes"] for c in ch["commands"]]
    assert "set firewall ipv4 name MINTED rule 20 action accept" in commands, commands
    print("  fan-out: the branch that reaches a device is not lost to the one that does not")


def emit() -> None:
    """Print the compile result. Called in a child interpreter by the test below."""
    plan = _plan(FORK, FORK + RULE)
    print(len(plan.unrepresentable),
          sorted(c for ch in plan.to_ani()["changes"] for c in ch["commands"]))


def test_the_answer_does_not_move_with_hash_order() -> None:
    """The same compile in fresh interpreters under different hash seeds.

    PYTHONHASHSEED only takes effect at startup, so this has to be a subprocess. The
    child imports this module rather than being handed a script, which keeps the
    fixture in one place.
    """
    here = Path(__file__).resolve().parent
    code = ("import sys; sys.path.insert(0, %r); "
            "import test_kg2network_ownership_determinism as m; m.emit()" % str(here))
    answers = set()
    for seed in ("0", "1", "2", "3", "4", "5"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=env)
        assert out.returncode == 0, out.stderr[-500:]
        answers.add(out.stdout.strip())
    assert len(answers) == 1, answers
    print("  hash order: six seeds, one answer")


if __name__ == "__main__":
    test_a_fan_out_is_followed_on_every_branch()
    test_the_answer_does_not_move_with_hash_order()
    print("\nownership determinism: every check passed")
