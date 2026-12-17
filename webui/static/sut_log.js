// The log panes, one line at a time, and in the subject's who is speaking:
// what the agent sends the model, what the model answers, the tool calls it
// asks for, and what each tool sends back. The subject writes the markers read
// here (sut/common/trace.py, sut/common/ani_report.py); any other line is left
// as it came.

const SUT_LINE_KINDS = [
  [/ - SUT prompt to model\b/, "to-model"],
  [/ - SUT model response\b/, "from-model"],
  // The model's reasoning, when its provider returns it apart from its words (trace.REASONING_PREFIX).
  [/^ {9}~ /, "reasoning"],
  // The model's words, on the line under its response (trace.EXCERPT_PREFIX).
  [/^ {9}» /, "from-model"],
  // A call the subject made on its own behalf, not one the model asked for.
  [/^\d\d:\d\d:\d\d action +↳ /, "own-call"],
  // KG_sparql_full's two calls that change something: an edit of the graph, and the
  // graph applied to the network (or previewed), before any other tool call. A subject
  // with several agents names the agent before the category (`4. writer [tool] ...`).
  [/^\d\d:\d\d:\d\d action \d+\. (?:[\w-]+ )?\[[^\]]*\] execute_sparql_update /, "graph-write"],
  [/^\d\d:\d\d:\d\d action \d+\. (?:[\w-]+ )?\[[^\]]*\] apply_graph_to_network /, "graph-apply"],
  [/^\d\d:\d\d:\d\d action /, "tool-call"],
  // What the tool sent back, under its call (ani_report.ANSWER_PREFIX).
  [/^ {9}│ /, "tool-answer"],
];

function sutLineKind(line) {
  for (const [pattern, kind] of SUT_LINE_KINDS) if (pattern.test(line)) return kind;
  return null;
}

// Appended as nodes rather than by `textContent +=`, which rewrites the whole
// pane at every line. The pane follows the end only when its reader already was there.
function appendLogLine(pane, line, source) {
  const atBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 40;
  const kind = source === "sut" ? sutLineKind(line) : null;
  if (kind) {
    const span = document.createElement("span");
    span.className = `log-${kind}`;
    span.textContent = line + "\n";
    pane.append(span);
  } else {
    pane.append(line + "\n");
  }
  if (atBottom) pane.scrollTop = pane.scrollHeight;
}

// -- each agent's frame, for a subject with several agents ---------------------
//
// The multi-agent subjects (sut/common/langchain/delegation.py) say who made a line:
// another agent's model lines carry its name (`SUT model response [reader] (turn 2)`),
// the lead's carry none, and an action line names its agent (`action 4. reader [read] ...`).
// The lines under a line (a tool's answer, the model's words, its reasoning) are that
// line's agent's. Any other line (the server's, the task, the episode's summary) is the
// subject's alone, and stays in its pane only.

const LEAD_AGENT = "orchestrator";
const AGENT_LINES = [
  // `named`: the line names its agent, which only a subject with several agents writes.
  {pattern: / - SUT (?:prompt to model|model response) \[([^\]]+)\]/, named: true},
  {pattern: /^\d\d:\d\d:\d\d action \d+\. ([\w-]+) \[/, named: true},
  {pattern: / - SUT (?:prompt to model|model response)\b/, named: false},
  // A call the subject made on the lead's behalf (the apply's own reads).
  {pattern: /^\d\d:\d\d:\d\d action +↳ /, named: false},
];
const UNDER_A_LINE = /^ {9}[│»~] /;
const TASK_START = / - SUT received public A2A task\b/;

// The agent a line is from: {agent, named}, or null for a line no agent made.
// `previous` is the agent of the line before, which the lines under it share.
function sutLineAgent(line, previous) {
  for (const {pattern, named} of AGENT_LINES) {
    const found = pattern.exec(line);
    if (found) return {agent: found[1] || LEAD_AGENT, named};
  }
  if (UNDER_A_LINE.test(line) && previous) return {agent: previous, named: false};
  return null;
}

// The frames, hidden until a task names an agent: a subject with one agent names none, and
// its lines stay in the subject's pane. Until then the task's lines are kept, so the lead's
// first turns, which name nobody, reach its frame once the first named line shows whose they are.
class AgentPanes {
  constructor(section) {
    this.section = section;
    this.grid = section ? section.querySelector(".agent-streams") : null;
    this.frames = {};
    for (const pane of section ? section.querySelectorAll("pre[data-agent]") : []) {
      this.frames[pane.dataset.agent] = {pane, note: pane.parentElement.querySelector(".agent-count"),
                                         actions: 0, turns: 0};
    }
    this.named = false;     // this task has named an agent
    this.kept = [];         // its lines until then
    this.previous = null;
    this.tasks = 0;
  }

  route(line) {
    if (!this.section) return;
    if (TASK_START.test(line)) {
      this.tasks += 1;
      this.named = false;
      this.kept = [];
      this.previous = null;
      return;
    }
    const from = sutLineAgent(line, this.previous);
    if (!from) return;
    this.previous = from.agent;
    if (!this.named && !from.named) {
      // A subject with one agent never names one: keep only the start of its task.
      if (this.kept.length < 400) this.kept.push([line, from.agent]);
      return;
    }
    if (!this.named) {
      this.named = true;
      this.section.hidden = false;
      // A new task in a frame that already holds one: marked, as the episodes of a campaign follow each other.
      for (const frame of Object.values(this.frames)) {
        if (frame.pane.childNodes.length) appendLogLine(frame.pane, `──── task ${this.tasks} ────`, "sut");
      }
      for (const [kept, agent] of this.kept) this.append(kept, agent);
      this.kept = [];
    }
    this.append(line, from.agent);
  }

  append(line, agent) {
    const frame = this.frame(agent);
    appendLogLine(frame.pane, line, "sut");
    if (/^\d\d:\d\d:\d\d action \d+\. /.test(line)) frame.actions += 1;
    if (/ - SUT model response\b/.test(line)) frame.turns += 1;
    if (frame.note) frame.note.textContent = `${frame.turns} model turns · ${frame.actions} actions`;
  }

  // An agent the page has no frame for gets one, after the others.
  frame(agent) {
    if (!this.frames[agent]) {
      const section = document.createElement("section");
      const title = document.createElement("h3");
      const note = Object.assign(document.createElement("span"), {className: "stream-note agent-count"});
      const pane = Object.assign(document.createElement("pre"), {className: "agent-log"});
      pane.dataset.agent = agent;
      title.append(agent, note);
      section.append(title, pane);
      this.grid.append(section);
      this.frames[agent] = {pane, note, actions: 0, turns: 0};
    }
    return this.frames[agent];
  }
}
