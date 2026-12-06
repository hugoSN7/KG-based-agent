"""The runner's command-line overrides reach the config it runs with.

`validate_bundle` composes the experiment for both the console and the lifecycle; an
override it accepts but does not pass on is silently ignored (2026-09-23: `--report-dir`
was, so every campaign report landed in the TOML's default directory).
"""
from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_result_and_report_dir_overrides_reach_the_config(tmp_path):
    from benchmarks.run import validate_bundle

    config, scenario, oracles = validate_bundle(
        REPO_ROOT / "benchmarks/configs/experiments/connectivity-smoke.toml",
        scenario_id="connectivity.remove_ip.high.m1",
        result_dir=tmp_path / "results",
        report_dir=tmp_path / "reports",
        execution_budget_seconds=123.0,
        experiment_id="override-check",
    )
    assert config.result_dir == str(tmp_path / "results")
    assert config.report_dir == str(tmp_path / "reports")
    assert config.execution_budget_seconds == 123.0
    assert config.experiment_id == "override-check"
    assert scenario.scenario_id == "connectivity.remove_ip.high.m1"
    assert set(oracles) >= {"healthy", "expected_degradation", "repair"}


def test_without_overrides_the_experiment_file_decides(tmp_path):
    from benchmarks.run import validate_bundle

    config, _, _ = validate_bundle(
        REPO_ROOT / "benchmarks/configs/experiments/connectivity-smoke.toml",
        scenario_id="connectivity.remove_ip.high.m1",
    )
    assert config.result_dir == "reports/manual/results"
    assert config.report_dir == "reports/manual"
