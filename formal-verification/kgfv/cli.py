from __future__ import annotations

import argparse
from pathlib import Path

from .extractor import extract_facts
from .rdfutil import load_ttl_dir
from .reporting import severity_counts, write_reports
from .validators import run_all_validations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kgfv")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--kg-dir", required=True, type=Path, help="directory containing the KG's .ttl files")
        sub.add_argument("--out", required=True, type=Path, help="output report directory")
        sub.add_argument("--catalog", type=Path, help="ontology catalog (default: KGFV_CATALOG or formal-verification/ontology-catalog.yml)")
        sub.add_argument("--no-validation-axioms", action="store_true", help="do not load the ontology's validation axioms")

    verify = subparsers.add_parser("verify", help="verify a KG: structural checks, then every rule decided by Z3")
    common(verify)
    verify.add_argument("--quantifiers", choices=("ground", "native"), default="ground",
                        help="unfold quantifiers over the closed world's finite extensions (default) or leave them to Z3")
    verify.add_argument("--rule-timeout", type=int, default=300, help="Z3 timeout per query, in seconds (a timeout is an error, never a pass)")
    verify.add_argument("--no-explain", action="store_true", help="skip the unsat cores that list the facts each verdict uses")
    verify.add_argument("--only", help="comma-separated rule IDs to decide (default: every rule)")
    verify.add_argument("--jobs", type=int, choices=range(1, 5), default=1, metavar="{1,2,3,4}",
                        help="processes deciding the rules; more than one repeats the translation in each (default: 1, in this process)")
    verify.add_argument("--strict-exit-code", action="store_true", help="return exit code 1 when fail- or error-severity findings are produced")

    owl = subparsers.add_parser("owl", help="export the KG with its import closure as OWL (RDF/XML), and the translation report")
    common(owl)

    lift = subparsers.add_parser(
        "lift-simple",
        help="lift a KG written in the simple ontology (KG_simple_context) to the multi-layer ontology the rules are written in",
    )
    lift.add_argument("simple", nargs="+", type=Path, help="Turtle file(s) of the simple KG, or directories holding them")
    lift.add_argument("--out", required=True, type=Path,
                      help="directory to write the lifted KG into (instances_lifted.ttl, lift_report.json); then kgfv verify --kg-dir it")

    args = parser.parse_args(argv)
    if args.command == "verify":
        return _verify(args)
    if args.command == "owl":
        return _owl(args)
    if args.command == "lift-simple":
        return _lift_simple(args)
    parser.error(f"unknown command: {args.command}")
    return 2


def _lift_simple(args: argparse.Namespace) -> int:
    from .simple_lift import lift, load_simple, write_lifted

    lifted = lift(load_simple(args.simple))
    path = write_lifted(lifted, args.out)
    report = lifted.report()
    print(f"Lifted KG written to: {path} ({report['triples']} triples)")
    for name, info in report["conventions"].items():
        print(f"  convention {name}: {info['facts']} fact(s)")
    for warning in lifted.warnings:
        print(f"  warning: {warning}")
    print(f"Next: kgfv verify --kg-dir {args.out} --out <report dir>")
    return 0


def _verify(args: argparse.Namespace) -> int:
    from .logic.export import write_artifacts
    from .logic.ontology import Catalog
    from .logic.run import verify_kg

    graph, files = load_ttl_dir(args.kg_dir)
    facts = extract_facts(graph, args.kg_dir, files)
    result = run_all_validations(facts)
    catalog = Catalog.load(args.catalog) if args.catalog else None
    run = verify_kg(
        args.kg_dir,
        result,
        catalog=catalog,
        mode=args.quantifiers,
        timeout_ms=args.rule_timeout * 1000,
        explain=not args.no_explain,
        only=set(args.only.split(",")) if args.only else None,
        validation_axioms=not args.no_validation_axioms,
        jobs=args.jobs,
    )
    write_reports(args.out, facts, result)
    write_artifacts(args.out, run)

    counts = severity_counts(result)
    print(
        "KG verification complete: "
        f"{counts['fail']} fail, {counts['warn']} warn, {counts['unknown']} unknown, "
        f"{counts['info']} info, {counts['error']} error, "
        f"{result.passed_checks} passed checks, {len(result.counterexamples)} counterexamples."
    )
    print(f"First-order verification: {sum(run.seconds.values()):.1f} s ({', '.join(f'{k} {v:.1f} s' for k, v in run.seconds.items())}).")
    print(f"Reports written to: {args.out}")

    if args.strict_exit_code and (counts["fail"] or counts["error"]):
        return 1
    return 0


def _owl(args: argparse.Namespace) -> int:
    import json

    from .logic.ontology import Catalog, load_ontology
    from .logic.signature import build_signature
    from .logic.theory import Theory

    catalog = Catalog.load(args.catalog) if args.catalog else None
    onto = load_ontology(args.kg_dir, catalog, validation=not args.no_validation_axioms)
    sig = build_signature(onto)
    theory = Theory(onto, sig)
    path = onto.export(args.out / "owl")
    report = {
        "ontology": onto.summary(),
        "signature": sig.summary(),
        "theory": theory.summary(),
        "diagnostics": [d.__dict__ for d in onto.diagnostics + theory.diagnostics],
    }
    (args.out / "translation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"OWL ontology written to: {path}")
    return 0
