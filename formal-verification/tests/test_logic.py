"""KG -> OWL -> first-order theory -> Z3 (kgfv/logic): translation and decision."""

from __future__ import annotations

import random
import subprocess
import sys
from pathlib import Path

import pytest
import z3

from fol_fixtures import HEADER, NS, fol, requires_ontology, statuses, write_kg
from kgfv.logic.dsl import Clause
from kgfv.logic.network import Network
from kgfv.logic.ontology import load_ontology
from kgfv.logic.printer import show
from kgfv.logic.prove import Prover
from kgfv.logic.signature import build_signature
from kgfv.logic.theory import Theory

pytestmark = requires_ontology


def theory(tmp_path: Path, body: str, header: str = HEADER) -> Theory:
    onto = load_ontology(write_kg(tmp_path, body, header))
    return Theory(onto, build_signature(onto))


def diagnostics(T: Theory) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for d in T.onto.diagnostics + T.diagnostics:
        out.setdefault(d.rule_id, []).append(d.message)
    return out


# --------------------------------------------------------------------------- #
# KG -> OWL
# --------------------------------------------------------------------------- #
def test_imports_follow_the_catalog_and_the_namespace_import_is_reported(tmp_path: Path):
    header = HEADER.replace(":fixture a owl:Ontology ; owl:imports <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management> .",
                            f":fixture a owl:Ontology ; owl:imports <{NS}> .")
    T = theory(tmp_path, ":c a :PhysicalChassis .\n", header)
    assert "KG_IMPORT_IRI_MISMATCH" in diagnostics(T)
    loaded = set(T.onto.loaded)
    assert "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management" in loaded
    assert any("gufo" in iri for iri in loaded)
    assert "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-axiomes" in loaded


def test_kg_without_imports_assumes_the_default_ontology(tmp_path: Path):
    header = f"@prefix : <{NS}> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
    T = theory(tmp_path, ":c a :PhysicalChassis .\n", header)
    assert "KG_IMPORT_MISSING" in diagnostics(T)
    assert T.holds("PhysicalChassis", "c")


def test_undeclared_and_deprecated_terms_are_reported(tmp_path: Path):
    body = ":z a :SecurityZone .\n:r a :FirewallRule ; :fromZone :z .\n:n a :NATRule ; :natFromZone :z .\n"
    T = theory(tmp_path, body)
    found = diagnostics(T)
    assert any(m.startswith("fromZone") for m in found["KG_UNDECLARED_TERM"])
    assert any(m.startswith("natFromZone") for m in found["KG_DEPRECATED_TERM"])
    assert "fromZone" not in T.decls


# --------------------------------------------------------------------------- #
# OWL -> first-order theory
# --------------------------------------------------------------------------- #
SMALL = """
:c1 a :PhysicalChassis .
:os1 :hostedOn :c2 .
:p1 a :L1Interface ; :belongsTo :c1 ; :isWiredTo :p2 .
:p2 :belongsTo :c2 .
:g1 a :AddressGroup .
"""


def test_horn_axioms_derive_types_and_close_symmetric_properties(tmp_path: Path):
    T = theory(tmp_path, SMALL)
    # Domain and range type the individuals; SubClassOf lifts the SubKind.
    assert T.holds("VirtualMachine", "os1") and T.holds("PhysicalChassis", "c2")
    assert T.holds("L1Interface", "p2")
    assert T.holds("AddressObject", "g1")
    assert T.holds("isWiredTo", "p2", "p1")
    # Closed world: nothing else.
    assert not T.holds("PhysicalChassis", "os1")
    solver = T.solver()
    assert solver.check(z3.Not(T.atom("VirtualMachine", "os1"))) == z3.unsat
    assert solver.check(T.atom("L3Interface", "p1")) == z3.unsat


def test_closed_model_is_the_least_model_of_the_horn_completion(tmp_path: Path):
    T = theory(tmp_path, SMALL)
    assert T.consistent()
    assert T.verify_horn() == []
    assert T.verify_least_model() == []


def test_literals_are_interpreted(tmp_path: Path):
    body = """
:sn a :Subnet ; rdfs:label "10.1.0.0/16" .
:a a :L3Address ; :hasIpValue "10.1.2.3" .
:bad a :L3Address ; :hasIpValue "10.1.2.300" .
:o a :AddressObject ; :addr_prefix "10.9.0.5" .
:p a :PortObject ; :port_spec "1024-2048" .
:r a :FirewallRule ; :fw_flow "tcp_udp" ; :fw_action "permit" ; :fw_order "7" .
:v a :VLANid ; :vlanNumber "30" .
"""
    T = theory(tmp_path, body)
    assert T.holds("subnetPrefix", "sn", 0x0A010000, 0x0A01FFFF, 16)
    assert T.holds("hasIpValue_ipv4", "a", 0x0A010203)
    assert not any(args[0] == "bad" for args in T.ext["hasIpValue_ipv4"])
    assert T.holds("addr_prefix_range", "o", 0x0A090005, 0x0A090005, 32)
    assert T.holds("port_spec_range", "p", 1024, 2048)
    assert T.holds("fw_flow_proto", "r", 6) and T.holds("fw_flow_proto", "r", 17)
    assert T.holds("fw_action_value", "r", "accept")
    assert T.holds("fw_order", "r", 7) and T.holds("vlanNumber", "v", 30)
    found = diagnostics(T)
    assert any("hasIpValue" in m for m in found["KG_UNINTERPRETED_LITERAL"])
    assert "KG_LABEL_INTERPRETED" in found


def test_integrity_constraints_report_violations(tmp_path: Path):
    body = """
:c1 a :PhysicalChassis . :c2 a :PhysicalChassis .
:os :hostedOn :c1, :c2 .
:p a :L1Interface ; :isWiredTo :p .
:x a :L1Interface, :PhysicalChassis .
"""
    _, run = fol(tmp_path, body, only=set())
    kinds = {(v.rule_id, v.axiom.split("(")[0]) for v in run.violations}
    assert ("OWL_FUNCTIONAL_VIOLATION", "FunctionalProperty") in kinds
    assert ("OWL_IRREFLEXIVE_VIOLATION", "IrreflexiveProperty") in kinds
    assert ("OWL_DISJOINT_VIOLATION", "AllDisjointClasses") in kinds


# --------------------------------------------------------------------------- #
# Deciding clauses
# --------------------------------------------------------------------------- #
CHASSIS = """
:c1 a :PhysicalChassis . :c2 a :PhysicalChassis . :c3 a :PhysicalChassis .
:p1 a :L1Interface ; :belongsTo :c1 ; :isWiredTo :p2 .
:p2 a :L1Interface ; :belongsTo :c2 .
:p3 a :L1Interface ; :belongsTo :c3 .
"""


@pytest.fixture
def prover(tmp_path: Path):
    T = theory(tmp_path, CHASSIS)
    N = Network(T)
    return N, Prover(N)


def test_never_clause_lists_every_counterexample(prover):
    N, P = prover
    clause = Clause("cabled", "warn", over=[("p", "L1Interface")],
                    never=lambda p: z3.Not(N.some("isWiredTo", (p, None))))
    outcome = P.run("TEST", clause)
    assert outcome.status == "violated"
    assert [w["p"] for w in outcome.witnesses] == ["p3"]
    assert "∃" in show(outcome.formula) or "¬" in show(outcome.formula)


def test_always_clause_with_inner_quantifier_is_proved(prover):
    N, P = prover
    clause = Clause("has-port", "fail", over=[("c", "PhysicalChassis")],
                    always=lambda c: N.some("belongsTo", (None, c)))
    outcome = P.run("TEST", clause)
    assert outcome.status == "pass" and not outcome.vacuous
    assert {t[1] for t in outcome.checked} == {"belongsTo"}


def test_clause_over_an_empty_class_holds_vacuously(prover):
    N, P = prover
    clause = Clause("routes", "fail", over=[("r", "Route")], always=lambda r: z3.BoolVal(False))
    outcome = P.run("TEST", clause)
    assert outcome.status == "pass" and outcome.vacuous


def test_exists_clause_is_decided_tuple_by_tuple(prover):
    N, P = prover

    def linked(c):
        other = z3.FreshConst(N.T.Ind, "c")
        return [other], N.Link(c, other)

    clause = Clause("linked", "warn", over=[("c", "PhysicalChassis")], exists=linked)
    outcome = P.run("TEST", clause)
    assert sorted(w["c"] for w in outcome.witnesses) == ["c3"]


def test_reachability_matches_breadth_first_search(tmp_path: Path):
    rng = random.Random(7)
    n = 7
    edges = {tuple(sorted(rng.sample(range(n), 2))) for _ in range(6)}
    lines = [f":c{i} a :PhysicalChassis ." for i in range(n)]
    for k, (a, b) in enumerate(sorted(edges)):
        lines.append(f":e{k}a a :L1Interface ; :belongsTo :c{a} ; :isWiredTo :e{k}b .")
        lines.append(f":e{k}b a :L1Interface ; :belongsTo :c{b} .")
    T = theory(tmp_path, "\n".join(lines) + "\n")
    N = Network(T)
    P = Prover(N, explain=False)
    adjacency = {i: set() for i in range(n)}
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    for start in range(n):
        seen, todo = {start}, [start]
        while todo:
            for nxt in adjacency[todo.pop()] - seen:
                seen.add(nxt)
                todo.append(nxt)
        for end in range(n):
            assert P.satisfiable(N.Reach(T.const[f"c{start}"], T.const[f"c{end}"])) == (end in seen), (start, end)


# --------------------------------------------------------------------------- #
# Modes, explanations and exports on the compliant campus
# --------------------------------------------------------------------------- #
CHEAP_RULES = {"HLD_DZF_INTER_DMZ_ENFORCEMENT", "HLD_P1_POPULATIONS_EXPLICIT", "HLD_USF_QOS", "HLD_LAN_DHCP_ENABLED",
               "FW_RULE_SHADOWED", "HLD_RAT_SECURITY_ISOLATION", "HLD_P1_MGMT_CONTROLLED"}


def test_native_quantifiers_agree_with_the_ground_unfolding(tmp_path: Path):
    from test_hld_compliance import COMPLIANT

    _, ground = fol(tmp_path / "ground", COMPLIANT, only=CHEAP_RULES)
    _, native = fol(tmp_path / "native", COMPLIANT, only=CHEAP_RULES, mode="native")
    assert statuses(ground) == statuses(native)


def test_explanations_name_the_facts_a_proof_uses(tmp_path: Path):
    from test_hld_compliance import COMPLIANT

    result, _ = fol(tmp_path, COMPLIANT, only={"HLD_P1_DEFAULT_DENY"}, explain=True)
    checked = result.analysis["hld_compliance"]["rules"]["HLD_P1_DEFAULT_DENY"]["checked_triples"]
    assert {"subject": "rsUOut", "predicate": "rulesetDefaultAction", "object": "drop"} in checked


def test_exported_queries_replay_in_z3(tmp_path: Path):
    from kgfv.logic.export import write_artifacts
    from test_hld_compliance import COMPLIANT

    _, run = fol(tmp_path / "kg", COMPLIANT, only={"HLD_DZF_INTER_DMZ_ENFORCEMENT", "HLD_P1_MGMT_CONTROLLED", "DHCP_DNS_UNREACHABLE"})
    out = tmp_path / "out"
    write_artifacts(out, run)
    theory_text = (out / "fol" / "theory.smt2").read_text()

    def replay(name: str) -> str:
        # In a separate process, as an external tool would: parsing the files
        # in this process would leave their declarations in Z3's global
        # context and slow every later test down.
        script = "import sys, z3; s = z3.Solver(); s.set('timeout', 120000); s.from_string(sys.stdin.read()); print(s.check())"
        text = theory_text + (out / "fol" / "queries" / f"{name}.smt2").read_text().replace("(check-sat)", "")
        return subprocess.run([sys.executable, "-c", script], input=text, capture_output=True, text=True, check=True).stdout.strip()

    assert replay("HLD_DZF_INTER_DMZ_ENFORCEMENT__policy-per-dmz-pair") == "unsat"
    assert replay("HLD_P1_MGMT_CONTROLLED__management-only-on-firewalls") == "sat"
    # An exists clause holding: every variable of its ∃ is bound in the export,
    # or a free one (a packet field) would give a spurious counterexample.
    assert replay("DHCP_DNS_UNREACHABLE__dns-reached") == "unsat"
    assert (out / "owl" / "kg.owl").exists()
    assert "∀" in (out / "fol" / "formulas.md").read_text()
