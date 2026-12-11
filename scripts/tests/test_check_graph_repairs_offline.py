"""The offline bench of KG_sparql_full's graph repairs: the perfect edit is the fault and nothing else, it passes the
subject's own checks, and its plan is read against the restore as the device would run it."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
import rdflib

from scripts import check_graph_repairs_offline as bench
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg

RECORDS = bench.ROOT / "sut" / "KG_sparql_full" / "tests" / "fixtures" / "campus_small_devices"
NS = rdflib.Namespace(sparql.FULL.namespace)
#: The real remove_ip fault on the firewall's eth2.140 (report 6271), as the graph shows it.
REMOVE_IP = ("DELETE DATA { :L3Interface_firewall_eth2_140 :interfaceAddress \"10.0.4.1/24\" ; "
             ":interfaceInSubnet :Subnet_10_0_4_0_24 }")


def _records(*folders: str) -> dict[str, dict]:
    data: dict[str, dict] = {}
    for folder in folders:
        data.update({path.name.removesuffix(".json.gz"): json.loads(gzip.decompress(path.read_bytes()))
                     for path in sorted((RECORDS / folder).glob("*.json.gz"))})
    return data


@pytest.fixture(scope="module")
def healthy() -> rdflib.Graph:
    return sparql.read_turtle(sparql.HEALTHY)


def _faulty(healthy: rdflib.Graph) -> rdflib.Graph:
    faulty = wg.copy_graph(healthy)
    faulty.update("PREFIX : <" + sparql.FULL.namespace + ">\n" + REMOVE_IP)
    return faulty


def test_the_perfect_edit_is_the_fault_and_sets_the_deployments_identity_aside(healthy) -> None:
    faulty = _faulty(healthy)
    # Another deployment: one interface's MAC address drawn anew, and one observed table read at another instant.
    mac = next(faulty.subjects(rdflib.RDF.type, NS.MACAddress))
    label = next(faulty.objects(mac, rdflib.RDFS.label))
    faulty.set((mac, rdflib.RDFS.label, rdflib.Literal("aa:c1:ab:00:00:01")))
    observed = next(faulty.subjects(NS.factKind, rdflib.Literal("observed")))
    faulty.add((observed, rdflib.RDFS.comment, rdflib.Literal("read later")))

    removed, added, aside = bench.perfect_edit(faulty, healthy)
    assert removed == set()
    assert {(s.split("#")[-1], p.split("#")[-1]) for s, p, _ in added} == {
        ("L3Interface_firewall_eth2_140", "interfaceAddress"), ("L3Interface_firewall_eth2_140", "interfaceInSubnet")}
    assert aside == 2, f"the MAC label {label} and its replacement are set aside, the observed fact is not edited"


def test_the_perfect_edit_passes_the_subjects_checks_and_compiles_to_the_restore(healthy, tmp_path) -> None:
    faulty = _faulty(healthy)
    faulty_directory = tmp_path / "faulty"
    faulty_directory.mkdir()
    (faulty_directory / "graph.ttl").write_text(faulty.serialize(format="turtle"), encoding="utf-8")
    removed, added, _ = bench.perfect_edit(faulty, healthy)

    after, write = bench.checked_write(faulty, bench.update_text(removed, added), shacl=False)
    assert after is not None, write
    assert write["added"] == 2 and write["removed"] == 0
    evidence = _records("healthy", "remove_ip_firewall_eth2_140")
    outcome, answer = bench.compile_edit(faulty_directory, after, tmp_path, evidence)
    assert outcome == "compiled", answer.get("error")
    plan = {change["target"]: change["commands"] for change in answer["payload"]["changes"]}
    assert bench.match(plan, {"firewall": ["set interfaces ethernet eth2 vif 140 address 10.0.4.1/24"]}) == "exact"


def test_an_edit_the_write_checks_refuse_is_said_with_its_kind(healthy) -> None:
    # A string where the ontology wants an integer, on a node of the wrong class: refused, and the kind says by what.
    after, write = bench.checked_write(healthy, 'INSERT DATA { :Device_firewall :interfaceMtu "1500" }', shacl=False)
    assert after is None and write["kind"] and write["refusal"]


def test_a_plan_is_read_against_the_restore_as_the_device_runs_it() -> None:
    restore = {"wan-edge": ["ip address add 10.1.0.1/24 dev eth2"]}
    assert bench.match({"wan-edge": ["ip address add 10.1.0.1/24 dev eth2"]}, restore) == "exact"
    assert bench.match({"wan-edge": ["ip address replace 10.1.0.1/24 dev eth2"]}, restore) == "equivalent"
    assert bench.match({"wan-edge": ["ip link set eth2 up"]}, restore) == "same_devices"
    assert bench.match({"firewall": ["ip address replace 10.1.0.1/24 dev eth2"]}, restore) == "different"
    assert bench.match({}, restore) == "different"


def test_the_results_are_found_by_name(tmp_path: Path) -> None:
    run = tmp_path / "run"
    (run / "devices" / "x" / "firewall").mkdir(parents=True)
    for name in ("connectivity-remove_ip-m1-seed1-0123456789ab.json", "connectivity-remove_ip-m1-seed1"
                 "-0123456789ab.report.json", "run.json", "devices/x/manifest.json"):
        (run / name).write_text("{}", encoding="utf-8")
    assert [path.name for path in bench.results_in([tmp_path])] == [
        "connectivity-remove_ip-m1-seed1-0123456789ab.json"]


def test_the_table_counts_each_family_once_per_episode() -> None:
    table = bench.family_table([
        {"family": "connectivity.remove_ip", "outcome": "compiled", "match": "exact"},
        {"family": "connectivity.remove_ip", "outcome": "compiler_refused"},
        {"family": "connectivity.disable_interface", "outcome": "invisible"}])
    assert table["connectivity.remove_ip"]["episodes"] == 2
    assert table["connectivity.remove_ip"]["exact"] == 1
    assert "| connectivity.disable_interface | 1 | 1 |" in bench.markdown(table)
