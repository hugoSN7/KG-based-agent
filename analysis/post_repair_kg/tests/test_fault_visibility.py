"""fault_visibility.py: what an agent did to the rules the fault alone made worse."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
_spec = importlib.util.spec_from_file_location("fault_visibility", HERE / "fault_visibility.py")
fault_visibility = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fault_visibility)
classify = fault_visibility.classify


def test_a_fault_kgfv_does_not_see():
    assert classify(set(), set())["category"] == "invisible_clean"
    assert classify(set(), {"R9"}) == {"cleared": [], "remaining": [], "introduced": ["R9"],
                                       "category": "invisible_introduced"}
    assert classify(set(), set(), {"R1"})["category"] == "undecided"


def test_a_fault_kgfv_sees():
    assert classify({"R1", "R2"}, set())["category"] == "cleared"
    assert classify({"R1", "R2"}, {"R2"}) == {"cleared": ["R1"], "remaining": ["R2"], "introduced": [],
                                              "category": "remaining"}
    # Remaining wins over introduced: the fault is still there for kgfv.
    assert classify({"R1"}, {"R1", "R9"})["category"] == "remaining"
    assert classify({"R1"}, {"R9"})["category"] == "cleared_introduced"


def test_worse_rules_reads_status_and_counts():
    comparison = {"rules_worse": [{"rule_id": "R1"}], "more_findings": [{"rule_id": "R2"}],
                  "rules_better": [{"rule_id": "R3"}], "undecided": [{"rule_id": "R4"}]}
    assert fault_visibility.worse_rules(comparison) == {"R1", "R2"}
    assert fault_visibility.undecided_rules(comparison) == {"R4"}
    assert fault_visibility.worse_rules(None) == set()


def test_the_repeats_of_a_scenario_build_one_fault():
    from types import SimpleNamespace
    episodes = [SimpleNamespace(intent="medium", plate=plate, repeat=repeat)
                for repeat in ("r1", "r2") for plate in ("combined.a.m1", "combined.b.m1")]
    assert [(e.plate, e.repeat) for e in fault_visibility._faults(episodes)] == [
        ("combined.a.m1", "r1"), ("combined.b.m1", "r1")]


def test_the_faults_can_keep_to_some_subjects(monkeypatch):
    cells = [{"model": "m", "topology": "t", "sut": sut, "cell": sut, "layout": "x"} for sut in ("a", "b", "c")]
    monkeypatch.setattr(fault_visibility.campaign_module, "cells", lambda campaign, topology: cells)
    monkeypatch.setattr(fault_visibility.validate, "known_testbeds", lambda: {})
    monkeypatch.setattr(fault_visibility.validate, "select_episodes", lambda cell, *a, **k: [cell])
    assert [c["sut"] for c in fault_visibility._groups("c1", "t", None)["m"]] == ["a", "b", "c"]
    # The faults are read from the first kept cell.
    assert [c["sut"] for c in fault_visibility._groups("c1", "t", None, ["c", "b"])["m"]] == ["b", "c"]
