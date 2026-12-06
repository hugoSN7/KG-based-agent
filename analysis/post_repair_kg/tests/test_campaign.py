"""campaign.py: the cells it finds and the bilan it writes, without a lab."""
from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("post_repair_campaign", HERE / "campaign.py")
campaign = importlib.util.module_from_spec(_spec)
sys.modules["post_repair_campaign"] = campaign
_spec.loader.exec_module(campaign)


def row(plate: str, success: bool, worse: list[str], *, state: str = "done", faithful: bool = True,
        sut: str = "s", undecided: tuple[str, ...] = ()) -> dict:
    return {
        "plate": plate, "family": ".".join(plate.split(".")[:2]), "state": state,
        "cell": {"model": "m", "topology": "campus_x", "sut": sut},
        "judge": {"success": success},
        "replay": {"changes": 2, "same_outcome": 2 if faithful else 1},
        "fidelity": {"available": True, "after_sut": {"devices": 3, "matching": 3}},
        "against_healthy": {"rules_worse": [{"rule_id": r} for r in worse], "more_findings": [],
                            "undecided": [{"rule_id": r, "healthy": "pass", "post_repair": "error"} for r in undecided],
                            "findings_of_flagged_rules": [{"message": f"{r} says so"} for r in worse]},
        "seconds": 300.0,
        "kgfv": {} if state == "done" else None,
    }


def test_cells_are_found_in_the_campaign_first_layout(tmp_path, monkeypatch):
    for model, topology, sut in (("a", "campus_small", "langchain"), ("a", "campus_medium", "kg")):
        records = tmp_path / "c1" / model / topology / sut / "high" / "records"
        records.mkdir(parents=True)
        (records / "x.json").write_text("{}")
    (tmp_path / "c1" / "a" / "campus_small" / "empty").mkdir()
    monkeypatch.setattr(campaign.validate, "CAMPAIGNS", tmp_path)
    assert [(c["model"], c["topology"], c["sut"]) for c in campaign.cells("c1")] == [
        ("a", "campus_medium", "kg"), ("a", "campus_small", "langchain")]
    assert [c["sut"] for c in campaign.cells("c1", "campus_small")] == ["langchain"]
    assert {c["layout"] for c in campaign.cells("c1")} == {campaign.validate.LAYOUT_CAMPAIGN_FIRST}


def test_cells_are_found_in_the_exported_layout(tmp_path, monkeypatch):
    """<model>/<campaign>/<sut>/<intent>/records, as the web interface exports a campaign: the topology is
    the testbed the records ran on."""
    for sut, lab in (("dumb_baseline", "campus_small"), ("kg", "campus_medium-b")):
        records = tmp_path / "gpt-x" / "c2" / sut / "medium" / "records"
        records.mkdir(parents=True)
        (records / "p.json").write_text(
            '{"convergence_result": {"observation": {"lab_name": "%s"}}}' % lab)
    (tmp_path / "gpt-x" / "c2" / "empty").mkdir()
    (tmp_path / "other").mkdir()
    monkeypatch.setattr(campaign.validate, "CAMPAIGNS", tmp_path)
    monkeypatch.setattr(campaign.validate, "known_testbeds",
                        lambda: {"campus_small": None, "campus_medium": None})
    found = campaign.cells("c2")
    assert [(c["model"], c["topology"], c["sut"]) for c in found] == [
        ("gpt-x", "campus_small", "dumb_baseline"), ("gpt-x", "campus_medium", "kg")]
    assert {c["layout"] for c in found} == {campaign.validate.LAYOUT_MODEL_FIRST}
    assert [c["sut"] for c in campaign.cells("c2", "campus_medium")] == ["kg"]
    assert campaign.out_dir("c2", found[0]) == (
        campaign.validate.DEFAULT_OUT / "c2" / "gpt-x" / "campus_small" / "dumb_baseline")


def test_the_bilan_crosses_the_judge_with_kgfv(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    rows = [
        row("connectivity.disable_routing.high.m2", False, ["HLD_P1_PERMITS_ENFORCED"]),
        row("connectivity.disable_routing.m1", True, []),
        row("qos.wan_shaping_policy_repair.low.m1", False, [], sut="t"),
        row("dhcp_dns.dhcp_provisioning.high.m2", True, ["DHCP_DNS_UNREACHABLE"], faithful=False),
        row("dhcp_dns.dhcp_provisioning.high.m3", True, [], state="pending", sut="u"),
    ]
    text = campaign.bilan_markdown("c1", rows)
    assert "# kgfv report — campaign c1" in text and "**4 of 5 episodes verified**" in text
    assert "| s | success (2) | 1 (50%) | 1 (50%) | 0 (0%) |" in text
    assert "| s | failure (1) | 0 (0%) | 1 (100%) | 0 (0%) |" in text
    assert "| t | success (0) | 0 | 0 | 0 |" in text
    assert "| t | failure (1) | 1 (100%) | 0 (0%) | 0 (0%) |" in text
    assert "| u | success (0) | 0 | 0 | 0 |" in text  # a subject with nothing verified yet keeps its rows
    assert "| **all** | success (2) | 1 (50%) | 1 (50%) | 0 (0%) |" in text
    assert "| **all** | failure (2) | 1 (50%) | 1 (50%) | 0 (0%) |" in text
    assert "| `HLD_P1_PERMITS_ENFORCED` | 1 | 0 | 1 |" in text
    assert "| `connectivity.disable_routing` | 2 | 1 | 1 | 0 | 0 | 0 |" in text
    assert "## Judge success, rule worse for kgfv (1)" in text and "DHCP_DNS_UNREACHABLE says so" in text
    assert "- m / campus_x / s — `dhcp_dns.dhcp_provisioning.high.m2`: writes 1/2, devices 3/3" in text
    assert "| `qos.wan_shaping_policy_repair` | 1 |" in text
    assert "## Replays that differ from the record (1)" in text


def test_a_rule_z3_did_not_decide_is_neither_worse_nor_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    rows = [
        row("dhcp_dns.dhcp_provisioning.high.m1", True, [], undecided=("HLD_DZF_USER_TO_DMZ_BOTH_FW",)),
        row("connectivity.remove_ip.high.m2", True, ["IP_INVALID_ADDRESS"], undecided=("DHCP_DNS_UNREACHABLE",)),
        row("connectivity.remove_ip.high.m3", True, []),
    ]
    text = campaign.bilan_markdown("c1", rows)
    # One undecided, one worse (a worse rule decides it, whatever else Z3 left open), one clean.
    assert "| s | success (3) | 1 (33%) | 1 (33%) | 1 (33%) |" in text
    assert "| m | campus_x | s | 3/3 | 3 | 1 | 1 | 0 | 0 | 1 | 0 | 0 |" in text
    assert "## Judge success, rule worse for kgfv (1)" in text
    assert "`dhcp_dns.dhcp_provisioning.high.m1`" not in text.split("## Judge success, rule worse for kgfv")[1]
    undecided = text.split("## Rules Z3 did not decide")[1]
    assert "| `DHCP_DNS_UNREACHABLE` | 1 | 1 | 0 |" in undecided
    assert "| `HLD_DZF_USER_TO_DMZ_BOTH_FW` | 1 | 1 | 0 |" in undecided
    assert "| `HLD_DZF_USER_TO_DMZ_BOTH_FW`" not in text.split("## Rules worse than at the healthy state")[1].split("##")[0]
    assert "| `dhcp_dns.dhcp_provisioning` | 1 | 1 | 0 | 0 | 0 | 1 |" in text


def two_episodes(_campaign: str) -> list[dict]:
    return [row("connectivity.disable_routing.high.m2", False, ["HLD_P1_PERMITS_ENFORCED"]),
            row("qos.wan_shaping_policy_repair.low.m1", False, [], state="failed")]


def test_the_bilan_and_its_csv_are_written_together(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path / "manual")
    monkeypatch.setattr(campaign, "_rows", two_episodes)
    out = tmp_path / "out"
    written = campaign.write_bilan("c1", out, figures=False)
    assert written == out / "bilan_kgfv.md"
    assert sorted(p.name for p in out.iterdir()) == ["bilan_kgfv.md", "episodes.csv"]
    text = written.read_text()
    assert "**1 of 2 episodes verified**" in text and "## Episodes not verified (1)" in text
    assert "one row per episode in `episodes.csv`" in text and "## Figures" not in text
    with open(out / "episodes.csv", newline="") as f:
        episodes = list(csv.DictReader(f))
    assert [e["state"] for e in episodes] == ["done", "failed"]
    assert (episodes[0]["quadrant"], episodes[0]["rules_worse"], episodes[0]["variant"]) == \
        ("failure_worse", "HLD_P1_PERMITS_ENFORCED", "m2")
    assert episodes[1]["kgfv_verdict"] == "" and episodes[1]["kgfv_fail"] == ""


def test_the_bilan_goes_to_a_folder_named_after_the_campaign():
    assert campaign.default_out("main01") == HERE / "main01"


def test_the_figures_are_drawn_beside_the_bilan(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    pytest.importorskip("matplotlib")
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path / "manual")
    monkeypatch.setattr(campaign, "_rows", two_episodes)
    written = campaign.write_bilan("c1", tmp_path / "out")
    names = sorted(p.name for p in (tmp_path / "out" / "figures").iterdir())
    assert names == sorted(f"{n}.{x}" for n in ("01_verdicts", "02_rules", "03_families") for x in ("png", "pdf"))
    assert "## Figures" in written.read_text() and "![02_rules](figures/02_rules.png)" in written.read_text()


def test_an_empty_campaign_says_nothing_is_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    text = campaign.bilan_markdown("c1", [row("a.b.m1", True, [], state="pending")])
    assert "**0 of 1 episodes verified**" in text and "No episode is verified yet." in text


def timed(plate: str, topology: str, triples: int, per_rule: dict[str, float], kgfv_seconds: float) -> dict:
    episode = row(plate, True, [])
    episode["cell"] = {**episode["cell"], "topology": topology}
    episode.update(graph={"triples": triples}, kgfv_seconds=kgfv_seconds,
                   z3={"rules": sum(per_rule.values()), "per_rule": per_rule})
    return episode


def test_the_duration_gives_z3_per_topology_and_per_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    monkeypatch.setattr(campaign, "Z3_RULES", 1)
    rows = [timed("a.b.m1", "campus_large", 4775, {"SLOW": 200.0, "R2": 40.0, "R3": 10.0}, 270.0),
            timed("a.b.m1", "campus_small", 2563, {"SLOW": 40.0, "R2": 30.0, "R3": 10.0}, 90.0),
            timed("a.b.m2", "campus_small", 2571, {"SLOW": 60.0, "R2": 20.0, "R3": 20.0}, 110.0)]
    text = campaign.bilan_markdown("c1", rows).split("### Z3")[1]
    # Smallest graph first, whatever the topologies' names.
    assert text.index("| campus_small | 2 | 2,567 | 90 s (80–100) | 90 s | 100 s | 90% |") \
        < text.index("| campus_large | 1 | 4,775 | 250 s (250–250) | 250 s | 270 s | 93% |")
    assert "| rule | campus_small | campus_large |" in text
    assert "| `SLOW` | 50.0 s (56%) | 200.0 s (80%) |" in text
    assert "| the 2 other rules | 40.0 s (44%) | 50.0 s (20%) |" in text
    csv_row = campaign.episode_row(rows[0])
    assert (csv_row["kgfv_seconds"], csv_row["z3_seconds"]) == (270.0, 250.0)


def test_a_run_without_z3_times_has_no_z3_section(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    text = campaign.bilan_markdown("c1", [row("a.b.m1", True, [])])
    assert "## Duration" in text and "### Z3" not in text
    assert campaign.episode_row(row("a.b.m1", True, []))["z3_seconds"] == ""


def test_the_bilan_can_keep_to_some_subjects(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path / "manual")
    monkeypatch.setattr(campaign, "_rows", lambda _c: [row("a.b.m1", True, [], sut="kept"),
                                                       row("a.b.m1", False, [], sut="left")])
    written = campaign.write_bilan("c1", tmp_path / "out", figures=False, suts=["kept"])
    assert "**1 of 1 episodes verified**" in written.read_text() and "| left |" not in written.read_text()


def test_z3_seconds_are_read_from_fol_results(tmp_path):
    (tmp_path / "fol_results.json").write_text(
        '{"seconds": {"rules": 12.5, "roles": 3.0}, "rules": {"A": {"seconds": 12.0}, "B": {"seconds": 0.5}, "C": {}}}')
    assert campaign.validate.z3_seconds(tmp_path) == {"rules": 12.5, "per_rule": {"A": 12.0, "B": 0.5}}
    (tmp_path / "fol_results.json").write_text('{"rules": {}}')
    assert campaign.validate.z3_seconds(tmp_path) is None
    assert campaign.validate.z3_seconds(tmp_path / "absent") is None


def test_cells_are_found_when_their_intent_folders_hold_repeats(tmp_path, monkeypatch):
    """<campaign>/<model>/<topology>/<sut>/<intent>/r1/records (main09)."""
    for sut in ("full_baseline", "KG_full_context"):
        records = tmp_path / "c9" / "m" / "campus_small" / sut / "medium" / "r1" / "records"
        records.mkdir(parents=True)
        (records / "x.json").write_text("{}")
    monkeypatch.setattr(campaign.validate, "CAMPAIGNS", tmp_path)
    assert [c["sut"] for c in campaign.cells("c9")] == ["KG_full_context", "full_baseline"]


def test_the_bilan_reads_the_repeats_one_by_one(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.validate, "DEFAULT_OUT", tmp_path)
    plate = "combined.disable_interface__wrong_routing_table.m1"
    rows = []
    for repeat, success, worse, state in (("r1", True, [], "done"), ("r2", False, ["R1", "R2"], "done"),
                                          ("r3", True, ["R1"], "done"), ("r10", False, [], "pending")):
        rows.append({**row(plate, success, worse, state=state), "repeat": repeat, "intent": "medium"})
    rows.append(row("qos.x.high.m1", True, []))  # an episode without repeats has no row there
    text = campaign.bilan_markdown("c9", rows)
    repeats = text.split("## Repeat by repeat")[1].split("\n## ")[0]
    assert f"| m | `{plate}` | s | S F S F | C W W · | 2/3 | `R1` (2), `R2` (1) |" in repeats
    assert "qos.x.high.m1" not in repeats
    assert f"- m / campus_x / s — `{plate}` (r3): `R1`" in text
    no_repeats = campaign.bilan_markdown("c1", [row("qos.x.high.m1", True, [])])
    assert "## Repeat by repeat" not in no_repeats
    assert campaign.episode_row(rows[1])["repeat"] == "r2" and campaign.episode_row(rows[4])["repeat"] == ""
