"""A graph is built after the run from the judge's structured device snapshots."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from scripts import build_graph_from_snapshots as replay
from sut.KG_full_context.graph_management.generation import build

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "leaf1"


def _leaf1() -> dict:
    """A switch as the judge keeps it: the ANI record, its container and its roles."""
    return {"name": "leaf1", "kind": "nokia_srlinux", "ok": True, "host": "clab-sme01-leaf1", "roles": ["leaf"],
            "state": json.loads((FIXTURE / "operational_data.json").read_text())["data"],
            "running": json.loads((FIXTURE / "full_config.json").read_text())["data"]}


def _snapshot(devices: Path, moment: str, records: dict[str, dict]) -> Path:
    for name, record in records.items():
        (devices / name).mkdir(parents=True, exist_ok=True)
        (devices / name / f"{moment}.json.gz").write_bytes(gzip.compress(json.dumps(record).encode()))
    return devices


def test_only_the_devices_the_graph_holds_become_evidence():
    evidence, failures = replay.evidence_from({
        "leaf1": _leaf1(),
        "web1": {"kind": "linux", "ok": True, "host": "clab-sme01-web1", "roles": ["server", "dmz_server"],
                 "running": {"link": ""}},
        "user1": {"kind": "linux", "ok": True, "roles": ["client", "employee"], "running": {}},
        "user2": {"kind": "linux", "ok": False, "roles": ["client"], "error": "container gone"},
    }, build)
    assert sorted(evidence) == ["leaf1", "web1"] and failures == []      # the desks stay out, even failed
    assert evidence["web1"] == {"kind": "linux", "host": "clab-sme01-web1", "roles": ["server", "dmz_server"],
                                "state": {}, "running": {"link": ""}, "documents": {}}


def test_a_graphable_device_without_a_usable_read_fails_the_moment(tmp_path):
    devices = _snapshot(tmp_path / "devices", "after_sut", {
        "leaf1": _leaf1(),
        "spine1": {"name": "spine1", "kind": "nokia_srlinux", "ok": False, "roles": [], "error": "sr_cli timed out"},
    })
    with pytest.raises(replay.SnapshotGraphError, match="spine1: sr_cli timed out"):
        replay.build_moment(devices, "after_sut", tmp_path / "out", "KG_full_context")
    assert not (tmp_path / "out").exists(), "all or nothing"


def test_a_record_without_the_structured_read_says_so(tmp_path):
    devices = tmp_path / "devices"
    (devices / "leaf1").mkdir(parents=True)
    (devices / "leaf1" / "before_sut.txt").write_text("interface ethernet-1/1 {\n}\n")
    assert replay.main([str(devices), "--snapshot", "before_sut"]) == 1
    with pytest.raises(replay.SnapshotGraphError, match="before 2026-10-27"):
        replay.build_moment(devices, "before_sut", tmp_path / "out", "KG_full_context")


def test_the_subjects_pipeline_writes_the_layered_graph_and_its_manifest(tmp_path):
    devices = _snapshot(tmp_path / "devices", "after_sut", {"leaf1": _leaf1()})
    staged = build.INVENTORY.read_bytes() if build.INVENTORY.exists() else None
    assert replay.main([str(devices), "--snapshot", "after_sut"]) == 0
    graph = devices / "graphs" / "after_sut"
    assert {path.name for path in graph.glob("*.ttl")} == {
        f"instances_{layer}.ttl" for layer in ("L1", "L2", "L3", "L4", "QoS", "software")}
    manifest = json.loads((graph / "manifest.json").read_text())
    assert manifest["role"] == "after_sut" and manifest["nodes"] == ["leaf1"]
    assert manifest["evidence"] == {"leaf1": "leaf1/after_sut.json.gz"}
    assert manifest["subject_pipeline"] == "sut/KG_full_context/graph_management/generation"
    assert manifest["triples"] > 0 and set(manifest["stages_seconds"]) == {"parse", "kg"}
    assert ":PhysicalChassis_leaf1 a :PhysicalChassis" in (graph / "instances_L1.ttl").read_text()
    # Built in a copy: the subject's own staging, which an episode may be using, is untouched.
    assert (build.INVENTORY.read_bytes() if build.INVENTORY.exists() else None) == staged
    assert build.CONFIG_DIR == build.KG_ROOT / "data/network_configs"


def test_by_default_every_moment_the_directory_holds_is_built(tmp_path):
    devices = _snapshot(tmp_path / "devices", "post_repair", {"leaf1": _leaf1()})
    assert replay.main([str(devices)]) == 0
    assert json.loads((devices / "graphs" / "post_repair" / "manifest.json").read_text())["role"] == "post_repair"
    assert not (devices / "graphs" / "before_sut").exists()


def test_a_directory_without_a_read_still_fails(tmp_path, capsys):
    (tmp_path / "devices" / "leaf1").mkdir(parents=True)
    assert replay.main([str(tmp_path / "devices")]) == 1
    assert "before 2026-11-10" in capsys.readouterr().out
