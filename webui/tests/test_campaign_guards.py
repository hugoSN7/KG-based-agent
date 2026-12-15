"""The rules that decide what a failure means inside a matrix.

An episode that fails is one bad cell; a record that names the wrong model is a
campaign nobody can read; an episode the provider refused for want of credits is
the first of a row of them. The first is counted and the matrix carries on, the
other two stop it. These are the checks that tell them apart.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from webui.campaign import CampaignRequest, ScenarioSelection, plan
from webui.config import WebUIConfig
from webui.orchestrator import CellRecord, CampaignRecord, RunManager, RunState, campaign_runner
from webui.orchestrator.campaign_runner import _skip_remaining
from webui.orchestrator.results import credits_exhausted, provenance_mismatch, verdict_from_result

MODEL = "openai/gpt-4o-mini"


def agreeing(**overrides) -> dict:
    return {
        "configured_model": MODEL,
        "sut_reported_model": MODEL,
        "provider_reported_model": MODEL,
        **overrides,
    }


def test_a_record_that_names_one_model_throughout_passes():
    assert provenance_mismatch(agreeing(), MODEL) is None


def test_a_provider_that_names_no_model_is_silent_not_wrong():
    """A proxy that reports nothing has not contradicted anything."""
    assert provenance_mismatch(agreeing(provider_reported_model=None), MODEL) is None


def test_a_subject_reporting_another_model_is_named():
    mismatch = provenance_mismatch(agreeing(sut_reported_model="some/other-model"), MODEL)
    assert mismatch is not None
    assert "sut_reported_model" in mismatch and "some/other-model" in mismatch


def test_a_provider_serving_another_model_is_named():
    mismatch = provenance_mismatch(agreeing(provider_reported_model="served/something-else"), MODEL)
    assert mismatch is not None
    assert "provider_reported_model" in mismatch


def test_a_provider_naming_the_model_without_its_litellm_prefix_names_the_same_model():
    """OpenAI answers `gpt-4o-mini` for `openai/gpt-4o-mini`: the prefix is LiteLLM's route.
    campaign-20261122T102143Z stopped on that alone."""
    assert provenance_mismatch(agreeing(provider_reported_model="gpt-4o-mini"), MODEL) is None


def test_another_model_without_a_prefix_is_still_another_model():
    mismatch = provenance_mismatch(agreeing(provider_reported_model="gpt-5.4-mini"), MODEL)
    assert mismatch is not None and "provider_reported_model" in mismatch
    # Only the provider's answer drops the route: the subject's own word keeps it.
    assert provenance_mismatch(agreeing(sut_reported_model="gpt-4o-mini"), MODEL) is not None


def test_every_disagreement_is_reported_not_just_the_first():
    mismatch = provenance_mismatch(
        agreeing(configured_model="one", sut_reported_model="two"), MODEL)
    assert "configured_model" in mismatch and "sut_reported_model" in mismatch


def _record() -> CampaignRecord:
    request = CampaignRequest(
        architectures=["full_baseline"],
        models=[MODEL],
        # Four rows: one fault each, which is what makes four cells.
        scenarios=[ScenarioSelection(experiment="connectivity-smoke",
                                     scenario_id="connectivity.disable_interface.m1",
                                     seed=seed)
                   for seed in (9, 17, 29, 41)],
        execution_budget_seconds=400,
    )
    cells = plan(request)
    return CampaignRecord(
        id="guards", request=request, campaign_id="guards",
        result_dir="reports/campaigns/runs/guards",
        plan=cells, cells=[CellRecord(cell=cell.summary()) for cell in cells])


def test_cells_never_reached_are_skipped_and_not_failed():
    """A cell that was not attempted has measured nothing.

    Recording it as a failure would put it in the same column as a subject that
    ran and did not repair, which is the one thing a campaign must not confuse.
    """
    record = _record()
    record.cells[0].state = "done"
    record.cells[1].state = "failed"
    record.cells[2].state = "running"
    _skip_remaining(RunManager(), record, "stopped by the test")
    assert [outcome.state for outcome in record.cells] == [
        "done", "failed", "skipped", "skipped"]
    assert record.counts == {"total": 4, "done": 1, "failed": 1, "skipped": 2}


def test_a_record_without_a_subject_is_not_a_mismatch():
    # The judge can fail before the subject runs (a lab that would not reset); the
    # record then names no subject model. That is a failed cell, not another model.
    assert provenance_mismatch(agreeing(sut_reported_model=None), MODEL) is None
    assert provenance_mismatch(agreeing(sut_reported_model=None, provider_reported_model=None), MODEL) is None


def test_an_outcome_already_recorded_keeps_its_own_error():
    record = _record()
    record.cells[0].state = "failed"
    record.cells[0].error = "the judge exited with code 4"
    _skip_remaining(RunManager(), record, "stopped by the test")
    assert record.cells[0].error == "the judge exited with code 4"
    assert "not attempted" in record.cells[1].error


# -- a provider out of credits ------------------------------------------------------

#: The two refusals campagne_raisonement-20261214T132953Z ended its KG_sparql_full cells on,
#: as the subject recorded them in `sut_result.error`.
IN_FLIGHT = ("litellm.APIError: APIError: OpenrouterException - This request would exceed your "
             "available credits given your current in-flight requests. Retry after in-flight "
             "requests settle, or add credits.")
MAX_TOKENS = ("litellm.APIError: APIError: OpenrouterException - This request requires more "
              "credits, or fewer max_tokens. You requested up to 16000 tokens, but can only afford "
              "6204. To increase, visit https://openrouter.ai/settings/credits and add more credits")
UPSTREAM = ("litellm.APIError: APIError: OpenrouterException - Upstream error from PrimeIntellect: "
            "Service temporarily unavailable. Please retry.")


def test_the_verdict_carries_what_ended_the_subject():
    verdict = verdict_from_result({"sut_result": {"status": "failed", "error": IN_FLIGHT}})
    assert verdict["sut_error"] == IN_FLIGHT
    assert verdict_from_result({"sut_result": {"status": "completed"}})["sut_error"] is None


def test_a_provider_out_of_credits_is_named():
    assert credits_exhausted({"sut_error": IN_FLIGHT}) == IN_FLIGHT
    assert credits_exhausted({"sut_error": MAX_TOKENS}) == MAX_TOKENS
    assert credits_exhausted({"sut_error": "Error code: 429 - insufficient_quota"}) is not None
    assert credits_exhausted({"sut_error": "Your credit balance is too low to access the API."}) is not None


def test_any_other_end_is_not_a_want_of_credits():
    """A provider down for a moment, or an agent that stopped, says nothing of the account."""
    assert credits_exhausted({"sut_error": UPSTREAM}) is None
    assert credits_exhausted(
        {"sut_error": "LangChain agent ended without submit_result or a JSON conclusion"}) is None
    assert credits_exhausted({"sut_error": None}) is None
    assert credits_exhausted({}) is None


def _walk(tmp_path: Path, monkeypatch, errors: list[str | None]) -> tuple[CampaignRecord, list[str]]:
    """Run the four cells of `_record()` with no lab: each judge writes a record whose
    subject ended on the next error of `errors`, and the cells it does not reach say so."""
    record = replace(_record(), result_dir=str(tmp_path / "guards"))
    pending = list(errors)
    judged: list[str] = []

    class Subject:
        async def stop(self, timeout):
            return None

    async def started(*args, **kwargs):
        return Subject()

    class Judge:
        """Stands in for benchmarks/run.py: writes the record it would have written."""

        def __init__(self, name, argv, **kwargs):
            self.argv = argv

        def option(self, flag: str) -> str:
            return self.argv[self.argv.index(flag) + 1]

        async def start(self):
            experiment = self.option("--experiment-id")
            judged.append(experiment)
            error = pending.pop(0)
            payload = {
                "status": "completed",
                "metrics": {"success": False},
                "provenance": {"configured_model": MODEL, "sut_reported_model": MODEL},
                "sut_result": {"status": "failed" if error else "completed", "error": error},
            }
            path = Path(self.option("--result-dir")) / f"{experiment}-run.json"
            path.write_text(json.dumps(payload), encoding="utf-8")

        async def wait(self):
            return 0

    monkeypatch.setattr(campaign_runner, "preflight", lambda *args, **kwargs: None)
    monkeypatch.setattr(campaign_runner.seeds, "record_campaign", lambda *args, **kwargs: None)
    monkeypatch.setattr(campaign_runner, "_start_subject", started)
    monkeypatch.setattr(campaign_runner, "StreamedProcess", Judge)
    monkeypatch.setattr(campaign_runner, "_write_report", lambda *args, **kwargs: None)
    monkeypatch.setattr(campaign_runner, "_export", lambda *args, **kwargs: None)
    manager = RunManager()
    manager.create(record)
    config = replace(WebUIConfig(), export_dir=str(tmp_path / "out"))
    asyncio.run(campaign_runner.run_campaign(manager, config, record))
    return record, judged


def test_a_provider_out_of_credits_stops_the_campaign_at_that_cell(tmp_path, monkeypatch):
    """campagne_raisonement-20261214T132953Z ran eight more cells after the first refusal,
    each deploying a lab to be refused sooner than the last."""
    record, judged = _walk(tmp_path, monkeypatch, [None, MAX_TOKENS, None, None])
    assert len(judged) == 2, "no cell runs after the refusal"
    assert [outcome.state for outcome in record.cells] == ["done", "failed", "skipped", "skipped"]
    # Failed, not done: it measured the account, and a resume runs it again.
    assert "credits" in record.cells[1].error
    assert record.state is RunState.FAILED
    assert record.error.startswith("campaign stopped: ") and "resume" in record.error
    narration = (tmp_path / "guards" / "launcher.log").read_text(encoding="utf-8")
    assert "campaign stopped: " in narration
    assert [cell.index for cell in campaign_runner.resume_plan(record)] == [1, 2, 3]


def test_a_provider_down_for_a_moment_does_not_stop_the_campaign(tmp_path, monkeypatch):
    record, judged = _walk(tmp_path, monkeypatch, [UPSTREAM, None, None, None])
    assert len(judged) == 4
    assert [outcome.state for outcome in record.cells] == ["done"] * 4
    assert record.error is None
