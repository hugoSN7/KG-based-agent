"""Every voice a run has reaches a pane on the page.

The runner tags each line with a `LogSource` and `run.js` looks the pane up by
that exact value. The two are in different languages and nothing else holds them
together, so a source renamed on one side would silently send its lines to the
launcher pane -- the judge's output quietly attributed to this tool.
"""
from __future__ import annotations

import re
from pathlib import Path

from webui.form import EpisodeRequest
from webui.orchestrator import LogSource, RunManager, RunRecord

WEBUI = Path(__file__).resolve().parents[1]

EPISODE = {
    "architecture": "full_baseline",
    "experiment": "connectivity-false-positive",
    "scenario_id": "connectivity.disable_interface.m1",
    "model": "openai/gpt-4o-mini",
    "seed": 9,
    "execution_budget_seconds": 400,
}


def _record() -> RunRecord:
    return RunRecord(id="sources", request=EpisodeRequest(**EPISODE),
                     experiment_id="webui-sources")


def test_each_logged_line_names_its_source():
    manager, record = RunManager(), _record()
    manager.create(record)
    for source in LogSource:
        manager.log(record, f"a line from {source.value}", source)
    assert [event["source"] for event in record.events] == [s.value for s in LogSource]


def test_the_page_has_a_pane_for_every_source():
    page = (WEBUI / "templates" / "run.html").read_text(encoding="utf-8")
    for source in LogSource:
        assert f'id="log-{source.value}"' in page, f"no pane for {source.value}"


def test_the_script_routes_every_source():
    script = (WEBUI / "static" / "run.js").read_text(encoding="utf-8")
    panes = re.search(r"const PANES = \{(.*?)\};", script, re.S)
    assert panes is not None, "run.js no longer declares PANES"
    for source in LogSource:
        assert f"{source.value}:" in panes.group(1), f"run.js drops {source.value}"


def test_the_subject_pane_reads_the_markers_the_subject_writes():
    """sut_log.js colours the subject's lines by markers written in Python: a marker changed on
    one side would leave the tool answers and the model's words uncoloured, with no error."""
    from sut.common.ani_report import ANSWER_PREFIX
    from sut.common.trace import EXCERPT_PREFIX, REASONING_PREFIX

    script = (WEBUI / "static" / "sut_log.js").read_text(encoding="utf-8")
    for prefix in (ANSWER_PREFIX, EXCERPT_PREFIX, REASONING_PREFIX):
        spaces, marker = len(prefix) - len(prefix.lstrip(" ")), prefix.strip()
        assert f"/^ {{{spaces}}}{marker} /" in script, f"sut_log.js no longer reads {prefix!r}"
    for title in ("SUT prompt to model", "SUT model response"):
        assert title in script
    for page in ("run.html", "campaign_run.html"):
        assert "sut_log.js" in (WEBUI / "templates" / page).read_text(encoding="utf-8")


def test_the_models_reasoning_has_a_colour_of_its_own():
    """A thinking model writes nothing else beside its calls: its reasoning is shown, apart from its words."""
    assert ".log-reasoning " in (WEBUI / "static" / "app.css").read_text(encoding="utf-8")
    assert '/, "reasoning"]' in (WEBUI / "static" / "sut_log.js").read_text(encoding="utf-8")
    for page in ("run.html", "campaign_run.html"):
        assert 'class="log-reasoning"' in (WEBUI / "templates" / page).read_text(encoding="utf-8")


def test_the_graph_edit_and_the_apply_have_colours_of_their_own():
    """KG_sparql_full's graph edit and its one application are told apart from the other tool calls by
    patterns on the line `ANITrace.record` prints: the tool names and the line's shape are held here."""
    import time

    from sut.common.ani_report import operation_line
    from sut.KG_sparql_full.agent import APPLY_TOOL

    script = (WEBUI / "static" / "sut_log.js").read_text(encoding="utf-8")
    style = (WEBUI / "static" / "app.css").read_text(encoding="utf-8")
    rules = re.findall(r'\[/(.+?)/, "([a-z-]+)"\]', script)
    for tool, kind, category in (("execute_sparql_update", "graph-write", "tool"),
                                 (APPLY_TOOL, "graph-apply", "mutation")):
        line = (f"{time.strftime('%H:%M:%S')} action "
                + operation_line({"operation": tool, "category": category, "arguments": {}, "ok": True}, "4. "))
        # The first rule that matches decides, as sutLineKind does; JS and Python agree on these patterns.
        matched = next(found for pattern, found in rules if re.search(pattern.replace("\\/", "/"), line))
        assert matched == kind, f"{line!r} is coloured as {matched}"
        assert f".log-{kind} " in style
        for page in ("run.html", "campaign_run.html"):
            assert f'class="log-{kind}"' in (WEBUI / "templates" / page).read_text(encoding="utf-8")
