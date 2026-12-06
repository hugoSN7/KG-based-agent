"""Run the first-order verification of a KG.

1. KG -> OWL: the KG files and the closure of their imports (``ontology.py``).
2. OWL -> first-order theory Δ (``signature.py``, ``theory.py``); Z3 checks
   that Δ is consistent and that it satisfies the ontology's Horn axioms and
   integrity constraints (``constraints.py``).
3. Roles: the User Services and DMZ/Internet firewalls are definite
   descriptions ιx.C(x); Z3 shows existence and uniqueness before the role
   constant is bound.
4. Every rule of ``kgfv/rules`` is decided by Z3 (``prove.py``).

Results go into the ``ValidationResult`` shared with the structural checks
of ``validators.py``: findings, counterexamples, and
``analysis["fol"]`` / ``analysis["hld_compliance"]``.
"""

from __future__ import annotations

import importlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import z3

from ..catalog import FOL_RULE_IDS, HLD_RULE_IDS, RULES as RULE_META, SEVERITY_RANK
from ..model import ValidationResult
from .constraints import Violation, check_constraints
from .datatypes import ip_text, prefix_text
from .dsl import RULES, Witness
from .network import Network
from .ontology import Catalog, Ontology, load_ontology
from .printer import show
from .prove import ClauseOutcome, Prover
from .signature import Signature, build_signature
from .theory import Theory

RULE_ORDER = FOL_RULE_IDS
ROLE_TEXT = {
    "usf": "User Services firewall (a firewall terminating the population VLANs)",
    "dzf": "DMZ/Internet firewall (a firewall routing to a next hop no KG device owns)",
    "internet": "internet edge (a route towards a next hop no KG device owns)",
    "mgmt": "management network (a subnet every chassis is attached to)",
}


@dataclass
class RuleRecord:
    rule_id: str
    status: str
    applicable: bool
    reason: str = ""
    outcomes: list[ClauseOutcome] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0


@dataclass
class FolRun:
    ontology: Ontology
    signature: Signature
    theory: Theory
    network: Network
    prover: Prover
    consistent: bool
    horn_violations: list[str]
    violations: list[Violation]
    constraint_counts: dict[str, int]
    roles: dict[str, Any]
    preconditions: dict[str, bool]
    records: dict[str, RuleRecord] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)


def verify_kg(
    kg_dir: Path,
    result: ValidationResult,
    catalog: Catalog | None = None,
    mode: str = "ground",
    timeout_ms: int = 300_000,
    explain: bool = True,
    only: set[str] | None = None,
    validation_axioms: bool = True,
    jobs: int = 1,
) -> FolRun:
    importlib.import_module("kgfv.rules")  # registers every rule

    times: dict[str, float] = {}
    clock = time.perf_counter()
    onto = load_ontology(kg_dir, catalog, validation=validation_axioms)
    sig = build_signature(onto)
    theory = Theory(onto, sig)
    network = Network(theory, mode)
    prover = Prover(network, timeout_ms=timeout_ms, explain=explain)
    times["translation"] = round(time.perf_counter() - clock, 3)
    for diag in onto.diagnostics + theory.diagnostics:
        result.add_finding(diag.severity, diag.rule_id, diag.message, diag.evidence)

    clock = time.perf_counter()
    consistent = prover.check() == z3.sat
    run = FolRun(onto, sig, theory, network, prover, consistent, [], [], {}, {}, {})
    if not consistent:
        result.add_finding("fail", "THEORY_INCONSISTENT", "The first-order theory of the KG is unsatisfiable; no rule can be decided.")
        _record_analysis(run, result)
        return run
    run.horn_violations = theory.verify_horn()
    for name in run.horn_violations:
        result.add_finding("fail", "THEORY_NOT_CLOSED", f"The closed model does not satisfy the Horn axiom {name} (translation error).")
    run.violations, run.constraint_counts = check_constraints(prover)
    for v in run.violations:
        result.add_finding(
            "fail", v.rule_id, f"The KG violates {v.axiom}: " + ", ".join(f"{k} = {val}" for k, val in v.witness.items()) + ".",
            [{"subject": val, "predicate": v.axiom, "object": k} for k, val in v.witness.items()],
        )
    times["theory_checks"] = round(time.perf_counter() - clock, 3)

    clock = time.perf_counter()
    _resolve_roles(run)
    times["roles"] = round(time.perf_counter() - clock, 3)

    clock = time.perf_counter()
    if jobs > 1:
        from .parallel import Options, decide_rules  # it imports this module

        options = Options(kg_dir, catalog, mode, timeout_ms, explain, validation_axioms)
        run.records = decide_rules(run, result, options, only, jobs)
    else:
        for rule_id in RULE_ORDER:
            if only is not None and rule_id not in only:
                continue
            spec = RULES[rule_id]
            record = _run_rule(run, spec, result)
            run.records[rule_id] = record
    times["rules"] = round(time.perf_counter() - clock, 3)
    run.seconds = times
    _record_analysis(run, result)
    return run


# ---------------------------------------------------------------------- #
def _resolve_roles(run: FolRun) -> None:
    N, P, T = run.network, run.prover, run.theory
    firewalls = P.members(N.Firewall, "PhysicalChassis")
    usf = P.members(N.UserFw, "PhysicalChassis")
    dzf = P.members(N.InternetFw, "PhysicalChassis")
    roles: dict[str, Any] = {"firewalls": firewalls, "user_firewall_candidates": usf, "internet_firewall_candidates": dzf}
    for name, cands in (("usf", usf), ("dzf", dzf)):
        if len(cands) == 1:
            P.add(N.bind_role(name, cands[0]))
    roles["user_services_firewall"] = N.bound_roles.get("usf")
    roles["dmz_internet_firewall"] = N.bound_roles.get("dzf")
    pre = {
        "firewall": bool(firewalls),
        "usf": "usf" in N.bound_roles,
        "dzf": "dzf" in N.bound_roles,
        "internet": P.satisfiable(N.exists([("r", "Route")], lambda r: N.ExtRoute(r))),
        "mgmt": P.satisfiable(N.exists([("s", "Subnet")], lambda s: N.Mgmt(s))),
        # Both roles bound to different chassis: the rules relating two firewalls apply.
        "distinct": "usf" in N.bound_roles and "dzf" in N.bound_roles and N.bound_roles["usf"] != N.bound_roles["dzf"],
    }
    forwarders = P.members(lambda c: N.exists([("r", "Route")], lambda r: z3.And(
        N.StaticEntry(c, r), z3.Not(N.Discard(r)), N.exists([("c2", "PhysicalChassis")], lambda c2: N.NHDev(r, c2)))), "PhysicalChassis")
    N.forwarders = len(forwarders)
    N.path_steps = len(forwarders) + 1
    roles["forwarding_devices"] = forwarders
    roles["path_bound"] = N.path_steps
    vlan_number = {args[0]: args[1] for args in T._sorted_ext("vlanNumber")}
    roles["population_vlans"] = [str(vlan_number.get(v, T.labels.get(v, v))) for v in P.members(N.PopVlan, "VLANid")]
    nets = lambda names: [_net(T, s) for s in names]  # noqa: E731
    roles["population_subnets"] = nets(P.members(N.Pop, "Subnet"))
    roles["management_subnets"] = nets(P.members(N.Mgmt, "Subnet")) if pre["mgmt"] else []
    roles["internet_zones"] = P.members(N.InternetZone, "SecurityZone")
    roles["local_zones"] = P.members(N.LocalZone, "SecurityZone")
    if pre["usf"] and pre["dzf"]:
        roles["inter_firewall_subnets"] = nets(P.members(N.InterFw, "Subnet"))
    if pre["dzf"]:
        roles["dmz_subnets"] = nets(P.members(N.Dmz, "Subnet"))
    run.roles = roles
    run.preconditions = pre


def _net(T: Theory, subnet: str) -> str:
    for args in T.lookup("subnetPrefix", {0: subnet}):
        return prefix_text(args[1], args[2])
    return subnet


def _run_rule(run: FolRun, spec, result: ValidationResult) -> RuleRecord:
    start = time.perf_counter()
    rule_id = spec.rule_id
    if rule_id in HLD_RULE_IDS and not run.preconditions["firewall"]:
        reason = "No device runs a TrafficFiltering process in the KG; the HLD rule does not apply."
        result.add_finding("info", rule_id, reason)
        return RuleRecord(rule_id, "info", False, reason)
    missing = [req for req in spec.requires if not run.preconditions.get(req)]
    if "distinct" in missing and {"usf", "dzf"} & set(missing):
        missing.remove("distinct")  # an underived role already says why
    if missing:
        reasons = []
        for req in missing:
            if req == "distinct":
                reasons.append(
                    f"The User Services and DMZ/Internet firewalls are one chassis ({run.roles['user_services_firewall']}): "
                    "the rule relates two firewalls and does not apply."
                )
                continue
            found = {"usf": run.roles.get("user_firewall_candidates"), "dzf": run.roles.get("internet_firewall_candidates")}.get(req)
            suffix = f"; found {len(found)}" if found is not None else ""
            reasons.append(f"Cannot derive the {ROLE_TEXT[req]}{suffix}: the rule does not apply.")
        for reason in reasons:
            result.add_finding("info", rule_id, reason)
        return RuleRecord(rule_id, "info", False, " ".join(reasons))
    record = RuleRecord(rule_id, "pass", True)
    run.prover.reset()
    for clause in spec.build(run.network):
        outcome = run.prover.run(rule_id, clause)
        record.outcomes.append(outcome)
        if outcome.status == "error":
            message = f"Z3 could not decide clause '{clause.name}': {outcome.error}"
            result.add_finding("error", rule_id, message)
            record.findings.append({"severity": "error", "message": message})
        elif outcome.status == "violated":
            for finding in _findings(clause, outcome):
                result.add_finding(clause.severity, rule_id, finding["message"], finding["evidence"])
                record.findings.append({"severity": clause.severity, "message": finding["message"]})
            for w in outcome.witnesses:
                if w.packet is not None or rule_id == "DP_FORWARDING_LOOP":
                    result.add_counterexample(rule_id, f"{clause.name}: counterexample found by Z3.", _counterexample(w))
    severities = [f["severity"] for f in record.findings]
    if severities:
        record.status = max(severities, key=lambda s: SEVERITY_RANK.get(s, 0))
    else:
        result.pass_check()
    record.seconds = round(time.perf_counter() - start, 3)
    return record


def _findings(clause, outcome: ClauseOutcome) -> list[dict[str, Any]]:
    if clause.aggregate:
        evidence = [e for w in outcome.witnesses[:5] for e in _evidence(w)]
        message = clause.message(outcome.witnesses) if clause.message else f"{len(outcome.witnesses)} violation(s) of {clause.name}."
        return [{"message": message, "evidence": evidence[:12]}]
    out = []
    for w in outcome.witnesses:
        message = clause.message(w) if clause.message else f"Violation of {clause.name}: {w.values}"
        out.append({"message": message, "evidence": _evidence(w)[:12]})
    if outcome.truncated:
        out.append({"message": f"(more violations of {clause.name} were not enumerated)", "evidence": []})
    return out


def _evidence(w: Witness) -> list[dict[str, str]]:
    core = w.extra.get("evidence") or []
    if core:
        return [{"subject": s, "predicate": p, "object": o} for s, p, o in core]
    return [{"subject": str(v) if not isinstance(v, int) else ip_text(v) if v > 65535 else str(v), "predicate": "witness", "object": k}
            for k, v in w.values.items()]


def _counterexample(w: Witness) -> dict[str, Any]:
    model: dict[str, Any] = {"clause": w.clause}
    for name, value in w.values.items():
        model[name] = ip_text(value) if isinstance(value, int) and value > 65535 else value
    if w.packet is not None:
        model["witness_packet"] = w.packet
    return model


def _record_analysis(run: FolRun, result: ValidationResult) -> None:
    rules: dict[str, Any] = {}
    for rule_id, record in run.records.items():
        meta = RULE_META.get(rule_id, {})
        checked = list(dict.fromkeys(t for o in record.outcomes for t in o.checked))
        subjects = {s for s, _, o in checked} | {o for _, _, o in checked}
        clauses = []
        for o in record.outcomes:
            clauses.append({
                "name": o.clause.name,
                "severity": o.clause.severity,
                "status": o.status,
                "vacuous": o.vacuous,
                "witnesses": len(o.witnesses),
                "truncated": o.truncated,
                "seconds": o.seconds,
                "formula": _formula_text(run, o),
                "error": o.error,
            })
        rules[rule_id] = {
            "status": record.status,
            "applicable": record.applicable,
            "reason": record.reason,
            "title": meta.get("title", rule_id),
            "source_rule": meta.get("source", ""),
            "doc": RULES[rule_id].doc if rule_id in RULES else "",
            "clauses": clauses,
            "checked_triples": [{"subject": s, "predicate": p, "object": o} for s, p, o in checked],
            "fact_kinds": {s: v for s in sorted(subjects) for (_, v) in run.theory.lookup("factKind", {0: s})[:1]} if subjects else {},
            "findings": record.findings,
            "seconds": record.seconds,
        }
    result.analysis["fol"] = {
        "consistent": run.consistent,
        "translation": {
            "ontology": run.ontology.summary(),
            "signature": {k: v for k, v in run.signature.summary().items() if k != "untranslated_axioms"},
            "theory": run.theory.summary(),
            "horn_axioms_violated": run.horn_violations,
            "integrity_constraints_checked": run.constraint_counts,
        },
        "roles": run.roles,
        "preconditions": run.preconditions,
        "rules": rules,
        "seconds": run.seconds,
    }
    result.analysis["hld_compliance"] = {
        "roles": run.roles,
        "rules": {rid: rec for rid, rec in rules.items() if rid in HLD_RULE_IDS},
    }


def _formula_text(run: FolRun, outcome: ClauseOutcome) -> str:
    try:
        built = run.prover.build(outcome.clause, symbolic=True)
    except Exception as exc:  # printing must never hide a verdict
        return f"<formula unavailable: {exc}>"
    return show(built.formula)
