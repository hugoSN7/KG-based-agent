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
  // graph applied to the network (or previewed), before any other tool call.
  [/^\d\d:\d\d:\d\d action \d+\. \[[^\]]*\] execute_sparql_update /, "graph-write"],
  [/^\d\d:\d\d:\d\d action \d+\. \[[^\]]*\] apply_graph_to_network /, "graph-apply"],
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
