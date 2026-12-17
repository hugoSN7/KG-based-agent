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


def test_a_subject_with_several_agents_names_the_agent_before_the_graph_edit():
    """`DelegationTrace.record` (sut/common/langchain/delegation.py) prints `4. writer [tool] ...`: the colour of the
    graph edit and of the apply must not depend on whether the line names its agent."""
    import time

    from sut.common.ani_report import operation_line

    script = (WEBUI / "static" / "sut_log.js").read_text(encoding="utf-8")
    rules = re.findall(r'\[/(.+?)/, "([a-z-]+)"\]', script)
    for tool, kind, agent in (("execute_sparql_update", "graph-write", "writer"),
                              ("apply_graph_to_network", "graph-apply", "orchestrator")):
        line = (f"{time.strftime('%H:%M:%S')} action "
                + operation_line({"operation": tool, "category": "tool", "arguments": {}, "ok": True}, f"4. {agent} "))
        matched = next(found for pattern, found in rules if re.search(pattern.replace("\\/", "/"), line))
        assert matched == kind, f"{line!r} is coloured as {matched}"


def test_both_run_pages_have_a_frame_per_agent_and_route_the_subjects_lines_to_them():
    frames = (WEBUI / "templates" / "_agent_panes.html").read_text(encoding="utf-8")
    assert '<section id="agents" hidden>' in frames and 'data-agent="{{ agent }}"' in frames
    assert '("orchestrator", "reader", "writer")' in frames
    for page, script in (("run.html", "run.js"), ("campaign_run.html", "campaign_run.js")):
        assert '{% include "_agent_panes.html" %}' in (WEBUI / "templates" / page).read_text(encoding="utf-8")
        code = (WEBUI / "static" / script).read_text(encoding="utf-8")
        assert 'new AgentPanes(document.getElementById("agents"))' in code
        assert 'if (source === "sut") agents.route(line);' in code
    assert ".agent-streams {" in (WEBUI / "static" / "app.css").read_text(encoding="utf-8")


def test_the_page_renders_the_three_frames():
    from jinja2 import Environment, FileSystemLoader

    html = Environment(loader=FileSystemLoader(WEBUI / "templates")).get_template("_agent_panes.html").render()
    assert [agent for agent in re.findall(r'<pre class="agent-log" data-agent="([a-z]+)">', html)] == [
        "orchestrator", "reader", "writer"]


#: A fake page, enough for sut_log.js: the frames of _agent_panes.html, and the nodes appendLogLine makes.
_FAKE_PAGE = r"""
class Node {
  constructor(tag) { Object.assign(this, {tag, childNodes: [], dataset: {}, className: "", hidden: true,
                                          parentElement: null, scrollHeight: 0, scrollTop: 0, clientHeight: 0,
                                          _text: ""}); }
  get textContent() { return this._text || this.childNodes.map((n) => typeof n === "string" ? n : n.textContent).join(""); }
  set textContent(value) { this._text = String(value); }
  append(...items) { for (const item of items) { if (typeof item !== "string") item.parentElement = this;
                                                 this.childNodes.push(item); } }
  querySelector(selector) { return this.all().find((node) => node.matches(selector)) || null; }
  querySelectorAll(selector) { return this.all().filter((node) => node.matches(selector)); }
  all() { return this.childNodes.filter((n) => typeof n !== "string").flatMap((n) => [n, ...n.all()]); }
  matches(selector) {
    if (selector === ".agent-streams") return this.className === "agent-streams";
    if (selector === ".agent-count") return this.className.split(" ").includes("agent-count");
    if (selector === "pre[data-agent]") return this.tag === "pre" && "agent" in this.dataset;
    return false;
  }
}
global.document = {createElement: (tag) => new Node(tag)};
const section = new Node("section");
const grid = Object.assign(new Node("div"), {className: "agent-streams"});
section.append(grid);
for (const agent of ["orchestrator", "reader", "writer"]) {
  const frame = new Node("section");
  const title = new Node("h3");
  title.append(agent, Object.assign(new Node("span"), {className: "stream-note agent-count"}));
  const pane = new Node("pre");
  pane.dataset.agent = agent;
  frame.append(title, pane);
  grid.append(frame);
}
"""


def test_each_agents_lines_reach_its_frame_and_a_subject_with_one_agent_shows_none():
    """The lines of a campaign: a multi-agent task, then a task of a subject with one agent, then a multi-agent one."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest
        pytest.skip("node is not installed")
    stamp = "2026-12-16 16:19:27.099 | INFO     | sut.common.trace:__call__:99 - "
    lines = [
        "INFO:     127.0.0.1:59226 - \"GET /.well-known/agent-card.json HTTP/1.1\" 200 OK",
        stamp + "SUT received public A2A task",
        "{",
        stamp + "SUT prompt to model (turn 1) · whole in t.jsonl",
        stamp + "SUT model response (turn 1) · whole in t.jsonl",
        "         » I validate first",
        "16:19:22 action 1. orchestrator [validation] execute_validation {} · ok=False · 84.7s",
        "         │ data: {\"ok\":false}",
        stamp + "SUT prompt to model [reader] (turn 1) · whole in t.jsonl",
        stamp + "SUT model response [reader] (turn 1) · whole in t.jsonl",
        "16:19:30 action 2. reader [read] get_topology {} · ok=True · 0.0s",
        "         │ data: {\"nodes\":[]}",
        "16:20:17 action 3. orchestrator [tool] read_network {\"request\": \"...\"} · ok=True",
        "         │ the firewall drops it",
        stamp + "SUT model response [writer] (turn 1) · whole in t.jsonl",
        "16:39:23 action 4. writer [tool] stage_config_change {} · ok=True · 0.0s",
        "Tool calls",
        "1. [validation] execute_validation {} · ok=False · 84.7s",
        # A subject with one agent: no line names an agent.
        stamp + "SUT received public A2A task",
        stamp + "SUT model response (turn 1) · whole in t.jsonl",
        "16:40:00 action 1. [read] get_state {} · ok=True · 0.1s",
        stamp + "SUT received public A2A task",
        stamp + "SUT model response (turn 1) · whole in t.jsonl",
        "16:50:00 action 1. orchestrator [read] read_network {} · ok=True · 0.1s",
        stamp + "SUT model response [planner] (turn 1) · whole in t.jsonl",
    ]
    script = (_FAKE_PAGE + (WEBUI / "static" / "sut_log.js").read_text(encoding="utf-8")
              + "\nconst panes = new AgentPanes(section);\n"
              + f"for (const line of {json.dumps(lines)}) panes.route(line);\n"
              + "const out = {hidden: section.hidden, frames: {}};\n"
              + "for (const [agent, frame] of Object.entries(panes.frames)) out.frames[agent] = "
              + "{text: frame.pane.textContent, note: frame.note.textContent};\n"
              + "console.log(JSON.stringify(out));\n")
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    out = json.loads(result.stdout)
    assert out["hidden"] is False
    frames = {agent: frame["text"].splitlines() for agent, frame in out["frames"].items()}
    # The lead's first turn named nobody: kept, and shown once its first action named it.
    assert frames["orchestrator"] == [
        stamp + "SUT prompt to model (turn 1) · whole in t.jsonl",
        stamp + "SUT model response (turn 1) · whole in t.jsonl",
        "         » I validate first",
        "16:19:22 action 1. orchestrator [validation] execute_validation {} · ok=False · 84.7s",
        "         │ data: {\"ok\":false}",
        "16:20:17 action 3. orchestrator [tool] read_network {\"request\": \"...\"} · ok=True",
        "         │ the firewall drops it",
        # The subject with one agent shows nothing; the next task is marked.
        "──── task 3 ────",
        stamp + "SUT model response (turn 1) · whole in t.jsonl",
        "16:50:00 action 1. orchestrator [read] read_network {} · ok=True · 0.1s",
    ]
    assert frames["reader"][:4] == [
        stamp + "SUT prompt to model [reader] (turn 1) · whole in t.jsonl",
        stamp + "SUT model response [reader] (turn 1) · whole in t.jsonl",
        "16:19:30 action 2. reader [read] get_topology {} · ok=True · 0.0s",
        "         │ data: {\"nodes\":[]}",
    ]
    assert frames["writer"][:2] == [stamp + "SUT model response [writer] (turn 1) · whole in t.jsonl",
                                    "16:39:23 action 4. writer [tool] stage_config_change {} · ok=True · 0.0s"]
    assert frames["planner"] == [stamp + "SUT model response [planner] (turn 1) · whole in t.jsonl"]
    assert not any("Tool calls" in line or "get_state" in line for frame in frames.values() for line in frame)
    assert out["frames"]["orchestrator"]["note"] == "2 model turns · 3 actions"
    assert out["frames"]["reader"]["note"] == "1 model turns · 1 actions"
