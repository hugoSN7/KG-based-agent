"""--from-snapshots: the graph from the judge's post_repair reads, no lab; the bilan before a baseline."""
from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("post_repair_campaign_snapshots", HERE / "campaign.py")
campaign = importlib.util.module_from_spec(_spec)
sys.modules["post_repair_campaign_snapshots"] = campaign
_spec.loader.exec_module(campaign)
validate = campaign.validate


class RecordingVerifier:
    def __init__(self) -> None:
        self.submitted: list[tuple[str, Path, Path]] = []

    def submit(self, label, kg_dir, out_dir):
        self.submitted.append((label, Path(kg_dir), Path(out_dir)))


def _episode(tmp_path: Path, *, reads: bool) -> "validate.Episode":
    devices = tmp_path / "cell" / "low" / "logs" / "devices" / "connectivity.x.low.m1"
    for device in ("firewall", "web-dmz"):
        (devices / device).mkdir(parents=True)
        (devices / device / "after_sut.json.gz").write_bytes(gzip.compress(b"{}"))
        if reads:
            (devices / device / "post_repair.json.gz").write_bytes(gzip.compress(json.dumps({"name": device}).encode()))
    record = {"scenario": {"id": "connectivity.x.low.m1"}, "metrics": {"success": True}, "sut_result": {}}
    return validate.Episode("low", "connectivity.x.low.m1", tmp_path / "x.json", record, devices)


def test_an_episode_is_built_from_its_post_repair_reads_and_verified(tmp_path, monkeypatch):
    built = []

    def build_moment(devices, moment, out, subject):
        built.append((Path(devices), moment, Path(out), subject))
        return {"triples": 2500, "nodes": ["firewall", "web-dmz"], "nodes_not_graphed": [], "stages_seconds": {}}

    monkeypatch.setattr(validate.snapshot_graphs, "build_moment", build_moment)
    verifier = RecordingVerifier()
    ctx = validate.Context(out=tmp_path / "out", topology="campus_small", pipeline="tool_kg_based_agentic_ai",
                           verifier=verifier)
    episode = _episode(tmp_path, reads=True)

    row = validate.run_snapshot_episode(ctx, episode)

    out = tmp_path / "out" / "low" / "connectivity.x.low.m1"
    assert row["ok"] is True and row["source"] == "post_repair_snapshot"
    assert row["graph"]["triples"] == 2500 and row["graph"]["reads"] == ["firewall", "web-dmz"]
    # The judge's reads are copied beside the graph, and the graph is built from the copies.
    assert sorted(p.parent.name for p in (out / "devices").glob("*/post_repair.json.gz")) == ["firewall", "web-dmz"]
    assert not list((out / "devices").glob("*/after_sut.json.gz"))
    assert built == [(out / "devices", "post_repair", out / "kg", "tool_kg_based_agentic_ai")]
    assert verifier.submitted == [("low/connectivity.x.low.m1", out / "kg" / "post_repair", out / "kgfv")]
    assert json.loads((out / "episode.json").read_text())["ok"] is True
    # A lab-mode run on the same output then takes this episode as built: it is not rebuilt.
    assert validate.episode_state(tmp_path / "out", episode) == "graph"


def test_an_episode_recorded_before_post_repair_reads_existed_is_not_verified(tmp_path):
    verifier = RecordingVerifier()
    ctx = validate.Context(out=tmp_path / "out", topology="campus_small", pipeline="tool_kg_based_agentic_ai",
                           verifier=verifier)
    row = validate.run_snapshot_episode(ctx, _episode(tmp_path, reads=False))
    assert row["ok"] is False and "2026-11-10" in row["error"]
    assert verifier.submitted == []


def test_the_summary_says_where_the_graph_came_from():
    parameters = {"campaign": "main05", "model": "m", "topology": "campus_small", "sut": "s", "cell": "c",
                  "layout": "l", "pipeline": "p", "kgfv_repo": "k", "rule_timeout": 1800, "source": "snapshots"}
    text = validate.summary_markdown(parameters, None, [])
    assert "without a lab" in text and "rebuilt on Containerlab" not in text
    assert "Healthy baseline: not verified yet" in text
    assert "rebuilt on Containerlab" in validate.summary_markdown({**parameters, "source": "lab"}, None, [])
    # A lab run that only built the healthy baseline: the episodes still came from snapshots.
    rows = [{"plate": "connectivity.x.low.m1", "intent": "low", "ok": True, "source": "post_repair_snapshot",
             "judge": {"success": True}}]
    text = validate.summary_markdown({**parameters, "source": "lab"}, None, rows)
    assert "without a lab" in text and "rebuilt on Containerlab" not in text


def _snapshot_row(plate: str, success: bool, failing: list[str]) -> dict:
    return {"plate": plate, "family": ".".join(plate.split(".")[:2]), "state": "done",
            "cell": {"model": "m", "topology": "campus_small", "sut": "langchain_v2"},
            "judge": {"success": success}, "source": "post_repair_snapshot", "seconds": 15.0, "kgfv_seconds": 120.0,
            "kgfv": {"rules": {"fail": len(failing), "pass": 20}, "failing": failing, "warning": []},
            "against_healthy": None, "baseline": None}


def test_without_a_baseline_no_episode_is_called_worse_or_clean():
    rows = [_snapshot_row("connectivity.a.low.m1", True, ["R1", "R2"]),
            _snapshot_row("connectivity.b.low.m1", False, ["R1"])]
    assert campaign._kgfv_verdict(rows[0]) == "uncompared"
    text = campaign.bilan_markdown("main05", rows)
    assert "No healthy baseline yet" in text
    assert "without a lab" in text
    assert "| `R1` | 2 | 1 | 1 |" in text and "| `R2` | 1 | 1 | 0 |" in text
    assert "kgfv clean" not in text.split("No healthy baseline yet")[1]
    # The duration line keeps the graph build and kgfv's own time apart.
    assert "Graph build: 0.2 min per episode" in text and "no lab" in text
    assert "kgfv verify runs beside it: 2.0 min per graph" in text
    csv_row = campaign.episode_row(rows[0])
    assert csv_row["kgfv_verdict"] == "uncompared" and csv_row["faithful"] is True
