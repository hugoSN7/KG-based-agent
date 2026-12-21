"""The reader and the writer: the two agents the orchestrator of a multi-agent subject hands part of the repair to.

The orchestrator holds the task, the network's validations, the applications and the submission. Two tools hand a
request in natural language to the reader or to the writer, and give back its answer in natural language: in the
multi-agent SPARQL subjects `read_knowledge_graph` and `write_knowledge_graph`, in full_baseline_multiagent
`read_network` and `write_network`.

Each request is a conversation of its own (`Delegate.run`): a `create_agent` graph built for it, with the agent's own
system prompt and tools, and the messages the adapter writes for that request (its `reader_context` or
`writer_context`: what the agent works on, what was found for the request, the request). It ends on a reply with no
tool call, which is the answer. Past `max_turns` model calls the agent is told to answer, then stopped
(`DelegateBounds`); a reply with neither a tool call nor words is sent back once (`EmptyAnswerNudge`).

It runs in a `contextvars.Context()` of its own: neither the orchestrator's callbacks nor its graph's configuration
reach it, so each of its model calls is counted once, by its own `RunUsageCallback`, and summed per agent over the
episode (`AgentUsage`). The report adds those sums to the orchestrator's (`execution.token_usage`, `llm_calls`).

`CURRENT_AGENT` names the agent whose turn is running: each row of `ani_operations` says which agent made it
(`AgentTrace`).

What the subjects share around it is here too: their agents' prompts (`compose_prompt`, `load_agent_prompt`), the
request as a row of the record (`DelegatingAdapterMixin._delegate`), the agents made once an episode and every
agent's model calls counted in the record (`DelegatingAgentMixin`).
"""
from __future__ import annotations

import contextvars
import dataclasses
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ClassVar

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import BaseMessage, HumanMessage

from sut.common.ani_report import ANSWER_PREFIX, answer_lines, operation_line, operation_summary
from sut.common.langchain.baseline_agent import RunUsageCallback
from sut.common.langchain.baseline_tools import ANITrace, ExecutionBudgetExceeded
from sut.common.langchain.v2_agent import FileRefusedCalls, KeepRecentReads
from sut.common.self_execute import _merge_token_usage
from sut.common.thinking import apply_directive

ORCHESTRATOR, READER, WRITER = "orchestrator", "reader", "writer"
#: The agents of a subject, in the order the record lists them.
AGENTS = (ORCHESTRATOR, READER, WRITER)
#: The agent whose turn is running: the orchestrator, unless a delegated request set another in its own context.
CURRENT_AGENT: contextvars.ContextVar[str] = contextvars.ContextVar("multiagent_agent", default=ORCHESTRATOR)


def empty_usage() -> dict[str, int | None]:
    return {"input_tokens": None, "output_tokens": None, "total_tokens": None}


def message_text(message: Any) -> str:
    """The words of a model message: its content, or the text of its content blocks."""
    content = getattr(message, "content", None)
    if isinstance(content, list):
        return "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in content)
    return content if isinstance(content, str) else ""


def final_answer(state: Any) -> str | None:
    """The agent's answer: the words of its last message, when that message calls no tool."""
    messages = state.get("messages") if isinstance(state, dict) else None
    if not messages:
        return None
    last = messages[-1]
    if getattr(last, "type", None) != "ai" or getattr(last, "tool_calls", None):
        return None
    return message_text(last).strip() or None


@dataclass
class AgentTrace(ANITrace):
    """The adapter's trace, each row of which names the agent that made it (`agent`), as its printed line does."""

    def record(self, event: dict[str, Any], answer: Any = None) -> None:
        event.setdefault("agent", CURRENT_AGENT.get())
        self.operations.append(event)
        if event.get("source"):
            prefix = f"   ↳ ({event['source']}) "
        else:
            self._calls_printed += 1
            prefix = f"{self._calls_printed}. {event['agent']} "
        lines = [f"{time.strftime('%H:%M:%S')} action {operation_line(event, prefix)}",
                 *(ANSWER_PREFIX + line for line in answer_lines(answer))]
        print("\n".join(lines), flush=True)


@dataclass
class AgentUsage:
    """What one delegated agent's model calls cost over the episode, summed request after request."""

    role: str
    requests: int = 0
    llm_calls: int = 0
    token_usage: dict[str, int | None] = field(default_factory=empty_usage)
    model_seconds: float = 0.0
    provider_model: str | None = None
    #: Every model turn of every request, numbered over the episode, with the request it belongs to.
    model_turns: list[dict[str, Any]] = field(default_factory=list)
    #: The model calls that turned older reads into stubs (`KeepRecentReads`), over every request.
    elided: list[dict[str, Any]] = field(default_factory=list)

    def add(self, request: int, snapshot: dict[str, Any]) -> None:
        self.llm_calls += int(snapshot.get("llm_calls") or 0)
        _merge_token_usage(self.token_usage, snapshot.get("token_usage") or {})
        self.model_seconds = round(self.model_seconds + float(snapshot.get("model_seconds") or 0.0), 3)
        self.provider_model = snapshot.get("provider_model") or self.provider_model
        for turn in snapshot.get("model_turns") or []:
            self.model_turns.append({**turn, "turn": len(self.model_turns) + 1, "request": request,
                                     "turn_in_request": turn.get("turn")})

    def record(self) -> dict[str, Any]:
        return {"requests": self.requests, "llm_calls": self.llm_calls, "token_usage": dict(self.token_usage),
                "model_seconds": self.model_seconds, "provider_model": self.provider_model,
                "model_turns": [dict(turn) for turn in self.model_turns], "elided_reads": list(self.elided)}


class DelegateBounds(AgentMiddleware):
    """Before each model call of a delegated request: the episode's deadline, then the request's turn limit. The
    `max_turns`-th call is told to answer now; past it the request ends, with the answer the agent gave, if any."""

    def __init__(self, deadline: float | None, max_turns: int, last_turn: str) -> None:
        super().__init__()
        self.deadline = deadline
        self.max_turns = max(1, max_turns)
        self.last_turn = last_turn
        self.calls = 0
        self.limit_reached = False

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded("execution budget exhausted during a delegated request")
        self.calls += 1
        if self.calls > self.max_turns:
            self.limit_reached = True
            return {"jump_to": "end"}
        if self.calls == self.max_turns:
            return {"messages": [HumanMessage(content=self.last_turn)]}
        return None


class EmptyAnswerNudge(AgentMiddleware):
    """A reply with no tool call and no words would end the request with no answer: it is sent back, once."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text
        self.nudges = 0

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        messages = state.get("messages") if isinstance(state, dict) else None
        last = messages[-1] if messages else None
        if (last is None or getattr(last, "type", None) != "ai" or getattr(last, "tool_calls", None)
                or message_text(last).strip() or self.nudges):
            return None
        self.nudges += 1
        return {"messages": [HumanMessage(content=self.text)], "jump_to": "model"}


@dataclass(frozen=True)
class DelegateSettings:
    """How long a request may run (`max_turns` model calls) and how its older reads are stubbed (as the
    orchestrator's: `keep_recent_reads`, `keep_recent_read_chars`)."""

    max_turns: int
    recursion_limit: int
    keep_recent_reads: int | None = None
    keep_recent_read_chars: int | None = None


class Delegate:
    """One delegated agent: its system prompt, its tools, the messages a request starts from, and its model.

    `tools()` gives the agent's tools (the adapter's, filed in its trace); `context(request)` the messages the request
    starts from and what the record keeps of them (the documents retrieved); `make_model(seconds)` the model, its
    requests bounded by the episode's remaining `seconds`.
    """

    def __init__(self, role: str, *, system_prompt: str, tools: Callable[[], list[Any]],
                 context: Callable[[str], tuple[list[BaseMessage], dict[str, Any]]],
                 make_model: Callable[[float | None], Any], agent_factory: Any, adapter: Any, trace: Any,
                 settings: DelegateSettings, last_turn: str, empty_answer: str) -> None:
        self.role = role
        self.system_prompt = system_prompt
        self.tools = tools
        self.context = context
        self.make_model = make_model
        self.agent_factory = agent_factory
        self.adapter = adapter
        self.trace = trace
        self.settings = settings
        self.last_turn = last_turn
        self.empty_answer = empty_answer
        self.usage = AgentUsage(role)

    def run(self, request: str) -> tuple[str | None, dict[str, Any]]:
        """The agent's answer to `request` (None when it gave none), and what the record keeps of the request. The
        budget's end is raised (`ExecutionBudgetExceeded`) and ends the episode; any other failure is said in the
        record, and the request ends without an answer."""
        deadline = self.adapter.deadline
        remaining = deadline - time.monotonic() if deadline is not None else None
        if remaining is not None and remaining <= 0:
            raise ExecutionBudgetExceeded(f"execution budget exhausted before the {self.role}'s request")
        self.usage.requests += 1
        number = self.usage.requests
        started = time.monotonic()
        messages, retrieved = self.context(request)
        callback = RunUsageCallback(self._labelled_trace(number),
                                    operations=lambda: len(self.adapter.trace.operations))
        bounds = DelegateBounds(deadline, self.settings.max_turns, self.last_turn)
        details: dict[str, Any] = {"agent": self.role, "request_number": number, "retrieved": retrieved,
                                   "error": None}
        answer = None
        try:
            # An empty context: the orchestrator's run (its callbacks, its graph's configuration) stays out of it.
            answer = contextvars.Context().run(self._invoke, messages, callback, bounds, remaining)
        except TimeoutError:
            callback.close_unanswered_turn("execution budget exceeded")
            raise
        except Exception as exc:  # noqa: BLE001 - the orchestrator reads why the request has no answer
            callback.close_unanswered_turn(str(exc)[:200])
            if deadline is not None and time.monotonic() >= deadline:
                raise ExecutionBudgetExceeded(f"execution budget exhausted during the {self.role}'s request") from exc
            details["error"] = f"{type(exc).__name__}: {exc}"[:400]
        finally:
            snapshot = callback.snapshot()
            self.usage.add(number, snapshot)
            details.update(llm_calls=snapshot["llm_calls"], token_usage=dict(snapshot["token_usage"]),
                           model_seconds=snapshot["model_seconds"], turn_limit_reached=bounds.limit_reached,
                           seconds=round(time.monotonic() - started, 3))
        return answer, details

    def _invoke(self, messages: list[BaseMessage], callback: Any, bounds: DelegateBounds,
                remaining: float | None) -> str | None:
        CURRENT_AGENT.set(self.role)
        settings = self.settings
        middleware: list[Any] = [bounds]
        if settings.keep_recent_reads or settings.keep_recent_read_chars:
            middleware.append(KeepRecentReads(settings.keep_recent_reads, self.usage.elided,
                                              settings.keep_recent_read_chars))
        middleware += [FileRefusedCalls(self.adapter), EmptyAnswerNudge(self.empty_answer)]
        graph = self.agent_factory(model=self.make_model(remaining), tools=self.tools(),
                                   system_prompt=self.system_prompt, middleware=middleware)
        state = graph.invoke({"messages": list(messages)},
                             config={"recursion_limit": settings.recursion_limit, "callbacks": [callback]})
        return final_answer(state)

    def _labelled_trace(self, request: int) -> Callable[..., None]:
        """The subject's tracer, each entry naming this agent and its request: the log's line reads
        `SUT model response [reader] (turn 3)`, which the web interface colours as the orchestrator's."""
        tracer, role = self.trace, self.role

        def trace(level: str, title: str, payload: Any, **kwargs: Any) -> None:
            if isinstance(payload, dict):
                payload = {**payload, "agent": role, "request": request}
            tracer(level, f"{title} [{role}]", payload, **kwargs)

        return trace


# --- what the multi-agent subjects share around their agents ------------------------------------

#: What starts the last message of a request, and what a reply with neither a tool call nor words is sent back with.
REQUEST_LEAD = "The orchestrator's request:"
EMPTY_ANSWER = "Your reply holds no words: answer the orchestrator's request in words, or call a tool."
#: How many characters of an answer the record's `delegations` keeps (the orchestrator reads it whole).
ANSWER_KEPT = 4000
#: The two agents' prompts, under `prompts/`: never a variant of the orchestrator's (`available_variants` lists the
#: files of `prompts/` alone).
AGENT_PROMPTS = "agents"

_SECTION_TOKEN = re.compile(r"\{BASE_SECTION:([^{}]+)\}")


def prompt_sections(text: str) -> dict[str, str]:
    """Each top-level section of a prompt (`# Heading`), by heading: its body, without the heading's line."""
    sections = {}
    for chunk in re.split(r"^# ", text, flags=re.M)[1:]:
        heading, _, body = chunk.partition("\n")
        sections[heading.strip()] = body.strip()
    return sections


def compose_prompt(text: str, base_prompt: Path) -> str:
    """`text` with each `{BASE_SECTION:<heading>}` replaced by that section of `base_prompt` (the shipped prompt of
    the subject an agent is built on): the agents read the ontology and the compliance rules as that subject's model
    reads them, and a change there reaches them."""
    if not _SECTION_TOKEN.search(text):
        return text
    sections = prompt_sections(base_prompt.read_text(encoding="utf-8"))

    def body(match: re.Match[str]) -> str:
        heading = match.group(1).strip()
        if heading not in sections:
            raise ValueError(f"{base_prompt} has no section {heading!r}: it has {sorted(sections)}")
        return sections[heading]

    return _SECTION_TOKEN.sub(body, text)


def agent_prompt_path(subject_dir: Path, role: str) -> Path:
    return Path(subject_dir) / "prompts" / AGENT_PROMPTS / f"{role}.txt"


def load_agent_prompt(subject_dir: Path, role: str) -> str:
    path = agent_prompt_path(subject_dir, role)
    text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    if not text:
        raise ValueError(f"this subject ships no prompt for its {role}: {path}")
    return text


def no_answer(role: str, details: dict[str, Any], max_turns: int) -> str:
    """What the orchestrator reads when its agent gave no answer."""
    if details.get("error"):
        why = f": {details['error']}"
    elif details.get("turn_limit_reached"):
        why = f" within its {max_turns} turns"
    else:
        why = ""
    return f"The {role} gave no answer to this request{why}."


def with_delegate_settings(config: Any, cls: type) -> Any:
    """`config` with what `{prefix}_DELEGATE_MAX_TURNS` sets."""
    value = os.getenv(f"{cls.ENV_PREFIX}_DELEGATE_MAX_TURNS")
    return dataclasses.replace(config, delegate_max_turns=max(1, int(value)) if value else cls.delegate_max_turns)


class DelegatingAdapterMixin:
    """What an orchestrator's adapter holds for its two agents: a trace whose rows name their agent, the agents
    (`delegates`, set once an episode by the agent), and each request as a row of the record (`_delegate`). Put
    before the adapter of the subject built on, with `delegation_operations`: the tool that hands a request to each
    agent."""

    #: The orchestrator's tool for each agent, by role.
    delegation_operations: ClassVar[dict[str, str]]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: Each row names the agent that made it.
        self.trace = AgentTrace(repeated_requests=self.trace.repeated_requests)
        #: The reader and the writer, set once an episode by the agent (`DelegatingAgentMixin.make_delegates`).
        self.delegates: dict[str, Delegate] = {}
        #: Every request the orchestrator made, for the record (`delegations`).
        self.delegations: list[dict[str, Any]] = []

    def delegation_note(self, role: str, rows: list[int], details: dict[str, Any]) -> str | None:
        """What the system adds to the answer of `role` to a request whose agent made the rows `rows` of the trace,
        or None; it may add to the request's `details` what the record keeps of it. Nothing here."""
        return None

    def agent_name(self, role: str) -> str:
        """How the orchestrator reads of the agent of `role` when it gave no answer: its role ("the reader")."""
        return role

    def _delegate(self, role: str, request: str) -> str:
        """One request of the orchestrator's: its agent's answer, then what the system notes of it
        (`delegation_note`). Filed in `ani_operations` after the rows its agent made, with its record under
        `delegation`. Refused past the deadline (which ends the episode) and after the submission."""
        operation = self.delegation_operations[role]
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded(f"execution budget exhausted before {operation}")
        started = time.monotonic()
        first = len(self.trace.operations)
        delegate = self.delegates[role]
        if self.trace.submission is not None:
            answer, details = None, {"agent": role, "error": "the episode ended with submit_result; this request was "
                                                             "not sent"}
        else:
            answer, details = delegate.run(request)
        rows = list(range(first, len(self.trace.operations)))
        details["operations"] = rows
        ok = answer is not None
        if answer is None:
            answer = no_answer(self.agent_name(role), details, delegate.settings.max_turns)
        if self.trace.submission is None:
            note = self.delegation_note(role, rows, details)
            if note:
                answer = f"{answer}\n\n{note}"
        result: dict[str, Any] = {"ok": ok, "operation": operation}
        if not ok:
            result["error"] = no_answer(self.agent_name(role), details, delegate.settings.max_turns)
        event = operation_summary(operation, result, time.monotonic() - started, {"request": request})
        event["artifact_ref"] = None
        event["delegation"] = {key: details.get(key) for key in (
            "agent", "request_number", "llm_calls", "token_usage", "model_seconds", "turn_limit_reached", "operations",
            "writes", "seconds") if key in details}
        index = len(self.trace.operations)
        self.trace.record(event, answer=answer)
        if not ok:
            self.trace.failed_operations += 1
        self.delegations.append({"index": index, "agent": role, "request": request, "ok": ok,
                                 "answer": answer[:ANSWER_KEPT], "answer_chars": len(answer),
                                 **{key: value for key, value in details.items() if key != "agent"}})
        return answer


@dataclass(frozen=True)
class DelegateSpec:
    """What makes one of the orchestrator's agents: its tools, the messages a request starts from, and what its last
    turn is told."""

    tools: Callable[[], list[Any]]
    context: Callable[[str], tuple[list[BaseMessage], dict[str, Any]]]
    last_turn: str


class DelegatingAgentMixin:
    """What an orchestrator's agent holds for its two agents: their prompts (`setup_agents`), their models, the agents
    made once an episode (`make_delegates`), and a record that counts every agent's model calls (`_report`). Put
    before the agent of the subject built on, with `base_subject_dir` and `agent_tool_sets`; its configuration has
    `delegate_max_turns`."""

    #: The subject built on, whose shipped prompt the agents' prompts take their sections from.
    base_subject_dir: ClassVar[Path]
    #: Each agent's tools, in the order it is handed them, by role.
    agent_tool_sets: ClassVar[dict[str, tuple[str, ...]]]

    def setup_agents(self, role_models: dict[str, Any] | None) -> None:
        """The orchestrator's prompt with the base subject's sections, each agent's prompt with them and with the run's
        thinking directive as the orchestrator's has it, and the models given in place of the configured one (the
        tests' scripted models)."""
        base = self.base_prompt()
        self.system_prompt = compose_prompt(self.system_prompt, base)
        self.agent_prompts = {
            role: apply_directive(compose_prompt(self.agent_prompt_text(role), base), self._thinking,
                                  self.config.thinking_directive)
            for role in self.delegate_roles()}
        self.role_models = dict(role_models or {})

    @classmethod
    def delegate_roles(cls) -> tuple[str, ...]:
        """The agents the orchestrator hands requests to, in the order of `agent_tool_sets`: the reader and the writer
        of a three-agent subject, every agent of one with more (the domain specialists of KG_sparql_*_specialists)."""
        return tuple(role for role in cls.agent_tool_sets if role != ORCHESTRATOR)

    def agent_prompt_text(self, role: str) -> str:
        """The prompt of `role` before the base subject's sections are put in: its file under `prompts/agents/`. A
        subject whose agents share one template writes it here."""
        return load_agent_prompt(self.subject_dir, role)

    @classmethod
    def base_prompt(cls) -> Path:
        return Path(cls.base_subject_dir) / "prompts" / "default.txt"

    def _delegate_model(self, role: str, seconds: float | None) -> Any:
        if role in self.role_models:
            return self.role_models[role]
        return self._model(request_timeout=seconds)

    def make_delegates(self, adapter: Any, specs: dict[str, DelegateSpec]) -> None:
        """The reader and the writer of this episode, made once (`adapter.delegates`)."""
        if adapter.delegates:
            return
        settings = DelegateSettings(max_turns=self.config.delegate_max_turns,
                                    recursion_limit=self.config.recursion_limit,
                                    keep_recent_reads=self.config.keep_recent_reads,
                                    keep_recent_read_chars=self.config.keep_recent_read_chars)

        def model_of(role: str) -> Callable[[float | None], Any]:
            return lambda seconds: self._delegate_model(role, seconds)

        adapter.delegates = {
            role: Delegate(role, system_prompt=self.agent_prompts[role], tools=spec.tools, context=spec.context,
                           last_turn=spec.last_turn, make_model=model_of(role), agent_factory=self.agent_factory,
                           adapter=adapter, trace=self._trace, settings=settings, empty_answer=EMPTY_ANSWER)
            for role, spec in specs.items()}

    def _report(self, adapter: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """The subject's record, every agent's model calls counted: `token_usage`, `llm_calls` and `model_seconds` are
        the sums of every agent's, and `agents` gives each one's. `model_turns` stays the orchestrator's, whose
        turns the rows of `ani_operations` are attributed to (a turn that made a request has its agent's rows too):
        each other agent's turns are under `agents`."""
        report = super()._report(adapter, *args, **kwargs)
        execution = report["execution"]
        prompts = {ORCHESTRATOR: self.system_prompt, **self.agent_prompts}
        agents: dict[str, Any] = {ORCHESTRATOR: {
            "llm_calls": execution.get("llm_calls") or 0, "token_usage": dict(execution["token_usage"]),
            "model_seconds": execution.get("model_seconds"), "tools": list(self.agent_tool_sets[ORCHESTRATOR]),
            "system_prompt_chars": len(prompts[ORCHESTRATOR])}}
        delegates = adapter.delegates if adapter is not None else {}
        for role in self.delegate_roles():
            delegate = delegates.get(role)
            usage = delegate.usage.record() if delegate is not None else {
                "requests": 0, "llm_calls": 0, "token_usage": {}, "model_seconds": 0.0}
            agents[role] = {**usage, "tools": list(self.agent_tool_sets[role]),
                            "system_prompt_chars": len(prompts[role])}
            execution["llm_calls"] = (execution.get("llm_calls") or 0) + usage["llm_calls"]
            _merge_token_usage(execution["token_usage"], usage["token_usage"])
            if usage["model_seconds"]:
                execution["model_seconds"] = round((execution.get("model_seconds") or 0.0) + usage["model_seconds"], 3)
        execution["agents"] = agents
        execution["model_parameters"]["delegate_max_turns"] = self.config.delegate_max_turns
        report["delegations"] = list(adapter.delegations) if adapter is not None else []
        return report
