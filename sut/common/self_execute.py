"""Helpers of the self_execute record the LangChain base uses (`sut/common/langchain/`).

This module held the shared `self_execute` loop of the graph subjects (`run_self_execute`,
`SelfExecuteRuntime`), removed with them on 2026-11-30. What is left is what the LangChain
agent takes from it:

- the ANI call budget (`install_ani_budget`, `reset_ani_budget`, `ani_budget_state`);
- the rule on older reads (`_elide_older_reads`), which `v2_agent.KeepRecentReads` applies;
- the tool-less diagnosis turn after an episode with no conclusion (`_request_diagnosis`);
- which operations can have changed the network (`can_have_changed_the_network`);
- `exception_cause` and the token-usage merge.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from .ani_report import ani_category
from .messages import DIAGNOSIS_REQUEST, message_content, message_to_dict, parse_diagnosis, tool_calls


#: How long the diagnosis turn may take after the execution budget is spent. The
#: judge waits budget + 120 s for the A2A response (benchmarks/core/sut_client.py),
#: so this fits inside the margin it already allows; a model that cannot state the
#: fault in a minute has its silence recorded, not the episode voided.
DIAGNOSIS_SECONDS = 60.0

# A public success check describes one observed device state, not the rest of the
# episode.  Any later operation which can change that state consumes the check: the
# model must validate again before it may claim completion.  Graph-only writes are
# deliberately absent; ``apply_graph_to_network`` joins the native ANI mutations
# because the KG routers expose it as one higher-level write operation.
NETWORK_MUTATION_OPERATIONS = frozenset({
    "update_config",
    "update_object",
    "rollback_config",
    "apply_graph_to_network",
})

#: The graph apply, which `dry_run` turns into a preview that sends nothing.
GRAPH_APPLY_OPERATION = "apply_graph_to_network"


def can_have_changed_the_network(operation: str, arguments: Any, result: Any) -> bool:
    """Whether a call may have changed the network, so that a public validation run before
    it no longer describes the network after it.

    Any write a tool received may have, whether applied, refused or indeterminate: a partial
    or indeterminate writer failure is precisely when an older passing observation is least
    safe to reuse. Two calls cannot, because nothing reached a device: a graph apply asked
    for a dry run, read as the apply tool reads `dry_run` (true, or the text "true" an XML
    tool-call parser hands over), and a call refused before any tool ran
    (`dispatched: false`). `langchain_agent`'s adapter keeps its validation by the same
    rule (it has no dry run, and a call refused before any tool never reaches it), since
    that subject's `verified` decides the same metric as this loop's. Until 2026-11-15 a
    dry run and a refused call cleared the validation here, and no write cleared it there.
    """
    if operation not in NETWORK_MUTATION_OPERATIONS:
        return False
    if isinstance(result, dict) and result.get("dispatched") is False:
        return False
    if operation == GRAPH_APPLY_OPERATION and isinstance(arguments, dict):
        dry_run = arguments.get("dry_run")
        if dry_run is True or (isinstance(dry_run, str) and dry_run.strip().lower() == "true"):
            return False
    return True

def ani_budget_holder(ani: Any) -> Any | None:
    """The object that owns the ANI budget, reached through any tool router wrapping it.

    A subject's router answers the model and holds the platform's ANI; the budget lives
    on the ANI, because that is where every operation passes.
    """
    seen = set()
    current = ani
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if hasattr(current, "call_budget") and hasattr(current, "budget_state"):
            return current
        current = getattr(current, "ani", None)
    return None


def install_ani_budget(ani: Any, limit: int | None) -> None:
    """Put the run's ANI cap where the operations are counted."""
    holder = ani_budget_holder(ani)
    if holder is not None:
        holder.call_budget = limit


def reset_ani_budget(ani: Any) -> None:
    """Start an episode's count at zero.

    The ANI counts its operations for as long as the process lives, and a subject
    server serves many episodes in a row (a campaign restarts it only when the
    topology changes). Without this reset the record of every episode after the
    first carried the count of all of them, and a call limit would have been
    enforced over the whole run instead of over one episode.
    """
    holder = ani_budget_holder(ani)
    if holder is not None:
        holder.calls_made = 0
        holder.calls_refused = 0


def ani_budget_state(ani: Any, limit: int | None) -> dict[str, Any]:
    holder = ani_budget_holder(ani)
    if holder is None:
        # A test double with no budget of its own: report the request, not a count the
        # loop did not make.
        return {"limit": limit, "used": None, "refused": None, "reached": False}
    return holder.budget_state()


def _request_diagnosis(runtime: Any,
                       messages: list[dict[str, Any]]) -> dict[str, Any]:
    """One tool-less turn asking what the fault was, after an episode that ended
    without the subject's own conclusion.

    The transcript is sent as it stands, so the answer rests on what the model saw.
    A tool call in reply is refused once and the question repeated; a second one, an
    exception, or the clock leave `text` None with the reason beside it. Nothing here
    changes `status`, `verified` or the operations: the repair was already measured.
    """
    started = time.monotonic()
    deadline = started + DIAGNOSIS_SECONDS
    transcript = list(messages)
    transcript.append({"role": "user", "content": DIAGNOSIS_REQUEST})
    result: dict[str, Any] = {"text": None, "source": "termination_turn", "requested": True,
                              "error": None, "calls": 0, "seconds": 0.0,
                              "_token_usage": {"input_tokens": None, "output_tokens": None,
                                               "total_tokens": None}}
    runtime.trace("summary", "SUT diagnosis requested", {"seconds_allowed": DIAGNOSIS_SECONDS})
    for attempt in (1, 2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            result["error"] = f"no time left for the diagnosis turn ({DIAGNOSIS_SECONDS:g}s allowed)"
            break
        try:
            result["calls"] += 1
            message = runtime.call_model(transcript, max(1.0, remaining))
        except Exception as exc:  # noqa: BLE001 - the reason is the record, not a crash
            result["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            break
        _merge_token_usage(result["_token_usage"], _message_token_usage(message))
        content = message_content(message)
        runtime.trace("full", "SUT raw model message", message_to_dict(message))
        if tool_calls(message):
            if attempt == 1:
                transcript.append({"role": "assistant", "content": content or ""})
                transcript.append({
                    "role": "user",
                    "content": ("No tool will be dispatched. Answer the question only: "
                                "return the JSON diagnosis object."),
                })
                continue
            result["error"] = "the model called a tool instead of stating a diagnosis"
            break
        text = parse_diagnosis(content)
        result["text"] = text
        if text is None:
            result["error"] = "the model returned no diagnosis text"
        break
    result["seconds"] = round(time.monotonic() - started, 3)
    runtime.trace("summary", "SUT diagnosis", {key: value for key, value in result.items()
                                               if key != "_token_usage"})
    return result


# --------------------------------------------------------------------------- #
# Transcript bounds
# --------------------------------------------------------------------------- #

#: Tool names whose result may be elided once the same call was made again: the
#: ANI's own reads, and a subject tool named as a read. A write's result carries the
#: transaction and the precondition the next write is checked against, a validation's
#: is what the completion gate reads, and a graph write's is the model's own account
#: of its workspace; none of those is replaced whatever the transcript costs.
_READ_PREFIXES = ("get_", "list_", "lookup_", "query_", "search_", "describe_", "find_",
                  "read_", "show_")
#: Subject tools that read and whose name says so by no prefix above: KG_sparql_full's and
#: KG_sparql_simple's query of the graph in GraphDB, which refuses any update
#: (`sut/KG_sparql_full/verifications/syntaxical/check.py`, `check`).
_READ_TOOLS = ("execute_sparql_query",)


def _is_read_operation(tool_name: str) -> bool:
    return (ani_category(tool_name) == "read" or tool_name.startswith(_READ_PREFIXES)
            or tool_name in _READ_TOOLS)


#: Reads `keep_recent_reads` and `keep_recent_read_chars` leave whole however old, and
#: which the second does not count: the lab's topology, which a graph subject otherwise
#: has in its prompt for the whole episode.
_NEVER_ELIDED_FOR_AGE = ("get_topology_simple",)

#: The characters of recent read results the v2 subjects (langchain_agent_v2,
#: kg_constraint_agentic_ai_v2, kg_direct_apply and the subjects built on them) kept whole
#: from 2026-11-15 to 2026-11-16, main04's rule (`keep_recent_read_chars`). No subject ships
#: it since: after main04 they keep the ten most recent reads again (`keep_recent_reads`), as
#: in main03. IBN_SUT_KEEP_RECENT_READ_CHARS=60000 with IBN_SUT_KEEP_RECENT_READS=0 runs it for
#: every subject of a run.
#:
#: Why it was tried: ten results are not the same amount in both kinds of subject. A result is
#: a device's configuration or state view for LangChain v2 (1 900 characters at the median of
#: main03's 27B episodes, 12 500 at the 90th percentile, a whole configuration being cut at
#: 12 000) and one node or its neighbours for the graph subjects (1 500, and 2 700). On the
#: 27B the ten reads held 31 000 characters for LangChain v2, all it had read, and 14 000
#: to 15 000 of the 59 000 to 65 000 the graph subjects had read, who then read again 6.5
#: and 8.5 results per episode that had been elided, against 0.1. Replayed on main03's
#: reads, 60 000 characters keep every graph subject's episode at least what the ten reads
#: kept, and LangChain v2's in all but 5 of 63 episodes on the 27B and 7 of 64 on the 9B,
#: where its ten reads had held up to 84 000 (40 000: 17 and 15; 80 000: 1 and 2).
KEEP_RECENT_READ_CHARS = 60_000


def _call_arguments(tool_call: Any) -> str:
    function = tool_call.get("function") if isinstance(tool_call, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return arguments
    return json.dumps(arguments, sort_keys=True, default=str)


def _elide_older_reads(messages: list[dict[str, Any]], elided: set[int], keep: int | None,
                       *, keep_chars: int | None = None) -> tuple[int, int]:
    """Keep the most recent read results whole and stub every older one: the `keep` most
    recent, or as many as hold no more than `keep_chars` characters together, or with both
    the results both rules keep. How many went, and how many characters.

    In E15 (Qwen3.5-9B, kg_constraint and kg_layer) reads were about half of what the
    transcript carried, a quarter of them repeating an earlier call, and the episodes
    that switched to Chinese did so past about 100 000 characters. An older read becomes
    a stub naming its call, so the model knows what it asked and can ask again. Writes,
    validations and the model's own messages are never touched; role and tool_call_id are
    untouched, which is what the provider checks a transcript for.

    In characters, the answers to the model's last turn always stay whole, since the model
    has not seen them yet; the count then walks back from the most recent result until one
    does not fit, and that one and every older one become stubs. Results already stubbed
    count for nothing. A newer result only moves that boundary forward, so under either
    rule a stub never comes back whole: `langchain_agent_v2`, which applies the rule afresh
    to its whole transcript at each call (`agent.KeepRecentReads`), sends what this loop,
    which keeps its stubs, sends (the context budget's elision of superseded reads aside,
    which only this loop has).
    """
    calls: dict[str, tuple[str, str]] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for tool_call in message.get("tool_calls") or []:
            if not isinstance(tool_call, dict):
                continue
            function = tool_call.get("function") or {}
            name = function.get("name") if isinstance(function, dict) else None
            if isinstance(name, str) and tool_call.get("id") is not None:
                calls[str(tool_call["id"])] = (name, _call_arguments(tool_call))
    reads = [index for index, message in enumerate(messages)
             if message.get("role") == "tool"
             and str(message.get("tool_call_id")) in calls
             and _is_read_operation(calls[str(message.get("tool_call_id"))][0])
             and calls[str(message.get("tool_call_id"))][0] not in _NEVER_ELIDED_FOR_AGE]
    older: set[int] = set()
    if keep is not None:
        older.update(reads[:max(0, len(reads) - keep)])
    if keep_chars is not None:
        unseen = _answers_to_the_last_turn(messages)
        held = 0
        for position in range(len(reads) - 1, -1, -1):
            index = reads[position]
            if index in elided:
                continue
            size = len(_content_text(messages[index]))
            if index not in unseen and held + size > keep_chars:
                older.update(reads[:position + 1])
                break
            held += size
    if keep is not None and keep_chars is not None:
        kept = f"only the {keep} most recent reads, up to {keep_chars} characters together,"
    elif keep is not None:
        kept = f"only the {keep} most recent reads"
    else:
        kept = f"only the most recent reads, up to {keep_chars} characters together,"
    count = chars = 0
    for index in reads:
        if index not in older or index in elided:
            continue
        name, arguments = calls[str(messages[index].get("tool_call_id"))]
        content = _content_text(messages[index])
        replacement = {
            "elided": True,
            "operation": name,
            "arguments": arguments[:300],
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "elided_chars": len(content),
            "note": (f"An older read, elided to keep the conversation short: {kept} "
                     "stay whole. Call it again to see it."),
        }
        unattached = _unattached_in(content)
        if unattached:
            replacement["unattached"] = unattached
            replacement["note"] += (" Its unattached nodes are kept: named after the device, tied to "
                                    "it by no relation, reached by no walk.")
        messages[index] = {**messages[index], "content": json.dumps(replacement, sort_keys=True)}
        elided.add(index)
        count += 1
        chars += len(content)
    return count, chars


def _content_text(message: dict[str, Any]) -> str:
    """A message's content as the text the provider is sent, which is what a stub measures."""
    content = message.get("content")
    return content if isinstance(content, str) else json.dumps(content, default=str)


def _answers_to_the_last_turn(messages: list[dict[str, Any]]) -> set[int]:
    """The tool results after the last assistant message: what the model has not seen yet."""
    last = max((index for index, message in enumerate(messages) if message.get("role") == "assistant"),
               default=-1)
    return {index for index, message in enumerate(messages)
            if index > last and message.get("role") == "tool"}


def _unattached_in(content: str) -> list[dict[str, Any]]:
    """The `unattached` nodes a read's answer listed, one compact line each.

    A device's entry (kg_constraint) and a layer's entry (kg_layer) list under
    `unattached` the nodes named after the device that no relation ties to it: a ruleset
    no policy uses, for instance. No walk reaches them, so once the answer is elided the
    model could name them only by reading the entry again. In E19 kg_constraint
    zone_policy_enforcement.high.m1 the orphan ruleset the repair needed was listed there
    at the firewall's entry and elided by the time the pair was recreated; the model
    guessed an ID the walk refused, then linked the pair to the wrong ruleset. ID, class
    and name: what a write names a node by. An answer that is not JSON keeps nothing.
    """
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return []
    found: list[dict[str, Any]] = []

    def collect(value: Any, depth: int) -> None:
        # The envelope, the answer, a device: a few levels, never the answer's whole tree.
        if depth > 4:
            return
        if isinstance(value, dict):
            nodes = value.get("unattached")
            if isinstance(nodes, list):
                found.extend({key: node[key] for key in ("node_id", "class", "name") if key in node}
                             for node in nodes if isinstance(node, dict))
            for key, item in value.items():
                if key != "unattached":
                    collect(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                collect(item, depth + 1)

    collect(payload, 0)
    return found

def _message_metadata(message: Any, key: str) -> Any:
    if isinstance(message, dict):
        return message.get(key)
    return getattr(message, key, None)

def _message_token_usage(message: Any) -> dict[str, int | None]:
    value = _message_metadata(message, "_ibn_usage")
    if not isinstance(value, dict):
        return {}
    return {
        key: (int(value[key]) if value.get(key) is not None else None)
        for key in ("input_tokens", "output_tokens", "total_tokens")
    }

def _merge_token_usage(total: dict[str, int | None], incoming: dict[str, int | None]) -> None:
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        value = incoming.get(key)
        if value is not None:
            total[key] = (total[key] or 0) + value

def exception_cause(exc: BaseException, deadline: float, remaining: float) -> str:
    """Name what a model-call exception was, from the text the provider wrote.

    The context test is the one the backend retries on (`_context_retry_tokens`),
    so what it gave up on here is what it retried on there. Budget is read from the
    clock first: a provider timeout raised with a minute still to go was the
    provider's, not the budget's, and lands in model_error with its text.
    """
    text = f"{type(exc).__name__}: {exc}"
    if "ContextWindowExceeded" in text or "context length" in text.lower():
        return "context_window"
    if time.monotonic() >= deadline or ("Timeout" in text and remaining < 60):
        return "budget"
    return "model_error"
