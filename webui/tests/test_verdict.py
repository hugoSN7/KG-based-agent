"""What the verdict table says an episode cost the subject: its time and its tokens."""
from __future__ import annotations

from webui.orchestrator.results import verdict_from_result


def test_the_verdict_names_the_subjects_time_and_tokens():
    verdict = verdict_from_result({
        "metrics": {"success": True},
        "phase_durations": {"invoke_sut": 680.5100946299935, "inject_fault": 10.47},
        "operation_counts": {"input_tokens": 895519, "output_tokens": 10455, "total_tokens": 905974},
    })
    # The judge's clock on the phase it logs as "phase invoke_sut: finished in 680.5s".
    assert verdict["invoke_sut_seconds"] == 680.5
    assert (verdict["total_tokens"], verdict["input_tokens"], verdict["output_tokens"]) == (905974, 895519, 10455)
    keys = list(verdict)
    assert keys.index("invoke_sut_seconds") == keys.index("sut_verified") + 1


def test_a_record_without_them_shows_them_unanswered():
    verdict = verdict_from_result({"metrics": {"success": False}})
    assert verdict["invoke_sut_seconds"] is None and verdict["total_tokens"] is None
