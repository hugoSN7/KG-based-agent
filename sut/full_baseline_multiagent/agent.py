"""full_baseline_multiagent: full_baseline with the repair's orchestration, the network's reading and the writing of
its changes handed to three agents, as KG_sparql_full_multiagent hands its graph's.

It is the multi-agent arm without a graph: compared with KG_sparql_full_multiagent, the agents, their requests in
natural language, the applications and their limits are the same, and the knowledge graph is the difference.

- The **orchestrator** is the agent the judge's task reaches. It reads the task, then the names of the lab's nodes
  (`LabNodesMessage`), and nothing else of the network itself. Its tools are `read_network(request)` and
  `write_network(request)`, which hand a request in natural language to the reader or the writer and answer in natural
  language (`sut.common.langchain.delegation`), `apply_changes_to_network`, `execute_validation` and `submit_result`.
  Its prompt is `prompts/default.txt`: the task, how to ask the two agents, the repair's steps, full_baseline's
  configuration compliance rules.
- The **reader** answers one request at a time, each a conversation of its own, with full_baseline's three reads
  (`get_topology_simple`, `get_state`, `get_running_config`), as full_baseline offers them. Its prompt
  (`prompts/agents/reader.txt`) says how to read the devices and to answer with their platform and the exact lines of
  their configuration; its first message names the lab's nodes and says what was sent to the network in this episode
  and the changes staged and not yet sent (`network_state_message`). It never changes the network.
- The **writer** carries out one request at a time, each a conversation of its own, with `stage_config_change` and
  `withdraw_staged_change`. It turns the request into native configuration commands, each change with the commands that
  undo it, and stages them in a batch: no device changes. Each change is checked before it is staged as the ANI checks
  a command (one native command each, no transport wrapper, no session control) and its target (a node of the lab, of
  a platform the ANI writes: `resolve_target`). Its prompt (`prompts/agents/writer.txt`) holds the commands' rules;
  its first message names the lab's nodes (as KG_sparql_full_multiagent's writer reads the devices of its graph), and
  says what was sent and the batch as it stands. It reads nothing else of the network: what it knows of it is what
  the request says.

The batch is the graph's counterpart: `apply_changes_to_network(dry_run=true)` shows what the network would receive
and sends nothing; `apply_changes_to_network()` sends the batch as one `update_config` transaction, at most
`max_applications` (3) times an episode, each after an `execute_validation` of the last one that changed the network.
A refusal before sending uses none (an empty batch, the ANI refusing a command before any device ran it); a
transaction a device fails uses one, and the changes that landed are rolled back (a row with `source:
apply_compensation_rollback`, as KG_sparql_full's). A transaction the network took empties the batch; one a device
failed leaves it staged, to be corrected. A submission while the batch holds changes never sent is sent back once,
while an application is left.

Every model call of the three agents is counted: the report's `execution.token_usage` and `llm_calls` are their sums,
and `execution.agents` gives each agent's own. Every row of `ani_operations` names the agent that made it (`agent`),
and each request the orchestrator made is a row of its own (`read_network`, `write_network`) with its `delegation`,
the rows its agent made before it, and the report's `delegations`. Everything else is full_baseline's: the reads and
their text, the rule on older reads, the reasoning sent back, the record.
"""
from __future__ import annotations

import collections
import dataclasses
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from benchmarks.platforms.containerlab import MANAGEMENT_PLANE_RULE, ANIRequestError, ContainerLabANI
from benchmarks.platforms.containerlab.ani import SESSION_COMMANDS, SUPPORTED_WRITE_KINDS
from benchmarks.platforms.containerlab.safety import validate_linux_config_command
from sut.common.ani_report import SUBMISSION_OPERATION, device_changes_from_ani_result, operation_summary
from sut.common.langchain.baseline_tools import ANIArguments, ExecutionBudgetExceeded
from sut.common.langchain.delegation import (ORCHESTRATOR, READER, REQUEST_LEAD, WRITER, DelegateSpec,
                                             DelegatingAdapterMixin, DelegatingAgentMixin, with_delegate_settings)
from sut.full_baseline import agent as _baseline

#: The orchestrator's two tools that hand the network to an agent, and its tool that sends the staged batch.
READ_TOOL, WRITE_TOOL = "read_network", "write_network"
APPLY_TOOL = "apply_changes_to_network"
#: The writer's tools: they change the batch, never the network.
STAGE_TOOL, WITHDRAW_TOOL = "stage_config_change", "withdraw_staged_change"
DELEGATION_TOOLS = {READER: READ_TOOL, WRITER: WRITE_TOOL}
#: Each agent's tools, in the order it is handed them.
ORCHESTRATOR_TOOLS = (READ_TOOL, WRITE_TOOL, APPLY_TOOL, "execute_validation", "submit_result")
READER_TOOLS = ("get_topology_simple", "get_state", "get_running_config")
WRITER_TOOLS = (STAGE_TOOL, WITHDRAW_TOOL)
TOOL_SETS = {ORCHESTRATOR: ORCHESTRATOR_TOOLS, READER: READER_TOOLS, WRITER: WRITER_TOOLS}
#: How many model calls one request of the reader or the writer may make: the last one is told to answer. As
#: KG_sparql_full_multiagent's.
DELEGATE_MAX_TURNS = 20
#: How many transactions an episode may send, as KG_sparql_full's applications: the first, and two more when the
#: validation after one shows the fault is still there. A refusal before sending uses none.
MAX_APPLICATIONS = 3
#: Where the apply tool's description says the episode's limit, written in when the tool is made.
LIMIT_SLOT = "<max_applications>"
#: The source of the rollback that compensates a transaction a device failed, as KG_sparql_full's apply files it: the
#: judge and the report count it inside the apply, not as a call of the model's.
COMPENSATION_SOURCE = "apply_compensation_rollback"
#: How many staged changes the agents' first message and the writer's note list.
STAGED_SHOWN = 20
#: What starts the first message of each agent, the orchestrator's after the task: the lab's nodes by name, as each of
#: KG_sparql_full_multiagent's agents reads the devices of its graph (`DEVICES_LEAD`, the user endpoints after them).
NODES_LEAD = "Nodes of the lab, by the name the tools take (a device's platform or its role is not its name): "

READER_LAST_TURN = ("This is your last turn for this request: answer it now, in words, with what your reads showed "
                    "and what they did not find. Call no tool.")
WRITER_LAST_TURN = ("This is your last turn for this request: answer it now, in words, with each change staged or "
                    "refused and why. Call no tool.")

DESCRIPTIONS = {
    READ_TOOL: (
        "Ask the reader agent a question about the network, in natural language. The reader reads the devices "
        "through the ANI (the topology, their operational state and their running configuration, as the devices "
        "run them now: a staged change is on no device until it is sent) and answers in natural language: what it "
        "found, by device, with the device's platform, citing the exact lines of configuration and the state "
        "values it read, and what it looked for and did not find. It never changes the network. It does not "
        "remember your earlier requests: make each one whole, naming the devices, interfaces, addresses or other "
        "objects it is about."),
    WRITE_TOOL: (
        "Ask the writer agent to prepare changes to the network, in natural language: on which device, by its node "
        "name in the lab as the reader gave it (never its platform or its role), with its platform; which "
        "configuration to change, from which current lines to which. The writer turns them into native "
        "configuration commands, each change with the commands that undo it, and stages them in a batch, each "
        "checked before it is staged: no device changes. It answers in natural language: each change staged, with "
        "its commands and the commands that undo it, or refused, with why. A note of the system ends the answer: "
        "the changes staged and refused, and the batch not yet sent to the network. Only the batch changes: "
        "apply_changes_to_network sends it to the network. The writer reads nothing of the network and does not "
        "remember your earlier requests: give it the device's node name, its platform and the exact lines the "
        "reader found."),
    APPLY_TOOL: (
        "Send the staged batch to the network: the changes the writer staged, in the order it staged them, as one "
        "transaction, each with the commands that undo it. dry_run=true shows what the network would receive and "
        "sends nothing, as often as you like. dry_run=false sends it: do it only once the batch holds every change "
        f"you believe the repair needs, not after each request. An episode sends at most {LIMIT_SLOT}: a refusal "
        "before sending uses none (an empty batch, or the ANI refusing a command before any device ran it, with "
        "why), a transaction sent uses one, even when a device fails it (the changes that landed are then rolled "
        "back, and the batch stays staged, to be corrected). A transaction the network took empties the batch: "
        "check the network with execute_validation. Only if it shows the fault is still there, find why "
        f"({READ_TOOL}), have the next changes staged ({WRITE_TOOL}) and apply again; an application is refused "
        "until execute_validation has checked the one before."),
    STAGE_TOOL: (
        "Stage one change for one target in the batch the orchestrator sends: nothing is sent and no device "
        "changes. The orchestrator sends the staged changes, in the order you staged them, as one transaction. "
        "commands are the target's native configuration commands; rollback_commands are those that undo them on "
        "that target: a set undone by the delete of the same line, a value replaced undone by setting the value it "
        "replaces, as the request gives it. Send only configuration commands: the ANI opens the configuration "
        "session and commits it for you, so do not include 'enter', 'commit', 'discard', 'quit', 'exit', "
        "'configure', 'end' or 'abort'. Do not include shell wrappers, sr_cli, semicolons, or destructive "
        "commands. A change holds one target's commands: on SR Linux, VyOS and Arista EOS they are committed "
        "together or not at all; on Linux a change holds one command. Changes are applied in order, and the first "
        "that fails stops the ones after it. Returns the change's number and the batch. " + MANAGEMENT_PLANE_RULE),
    WITHDRAW_TOOL: (
        "Withdraw one staged change from the batch, by the number its staging returned: it will not be sent. The "
        "other changes keep their numbers and their order. Returns the batch."),
}

#: Example arguments of the writer's staging, shown after its description as v2 shows its tools'. No node, port or
#: address in them exists in a lab (192.0.2.0/24 and 198.51.100.0/24 are documentation prefixes); the commands are
#: v2's examples of `update_config`, each with the commands that undo it.
STAGE_EXAMPLES: list[tuple[str, dict[str, Any]]] = [
    ("SR Linux", {"target": "node1", "commands": ["set / interface ethernet-1/99 admin-state enable"],
                  "rollback_commands": ["set / interface ethernet-1/99 admin-state disable"]}),
    ("VyOS", {"target": "node1", "commands": ["set interfaces ethernet eth99 address 192.0.2.1/24"],
              "rollback_commands": ["delete interfaces ethernet eth99 address 192.0.2.1/24"]}),
    ("Arista EOS, VLAN 998 replaced", {"target": "node1",
                                       "commands": ["interface Ethernet99", "switchport access vlan 999"],
                                       "rollback_commands": ["interface Ethernet99", "switchport access vlan 998"]}),
    # Not v2's: the path VyOS 1.4 and later (the lab's 1.5) give a ruleset, `firewall ipv4 name`.
    ("VyOS, a firewall rule added", {
        "target": "node1", "commands": ["set firewall ipv4 name POLICY-A rule 30 action accept",
                                        "set firewall ipv4 name POLICY-A rule 30 source address 192.0.2.0/24"],
        "rollback_commands": ["delete firewall ipv4 name POLICY-A rule 30"]}),
    ("Linux, the route via 198.51.100.1 replaced", {
        "target": "node1", "commands": ["ip route replace default via 192.0.2.1 dev eth99"],
        "rollback_commands": ["ip route replace default via 198.51.100.1 dev eth99"]}),
]


def with_stage_examples(text: str) -> str:
    shown = "; ".join(f"{label}: {json.dumps(call)}" for label, call in STAGE_EXAMPLES)
    return f"{text} Example arguments: {shown}"


#: What an apply's answer says to do next: after a dry run, after a transaction, when no application is left.
PREVIEW_NEXT = ("Nothing was sent. This is what apply_changes_to_network() would send, change by change in this order, "
                "each with the commands that undo it. Preview again after any further change to the batch; apply only "
                "once it holds every change you believe the repair needs ({left} application(s) left).")
APPLIED_HEAD = "The network received the batch, and the batch is now empty."
FAILED_HEAD = ("A device failed the transaction{rolled_back}. The batch stays staged as it was sent: the change the "
               "device refused is in the answer.")
VALIDATE_THEN = ("Check the network with execute_validation. If the task's goals are met, call submit_result. Only if "
                 "the fault is still there, find why (" + READ_TOOL + "), have the next changes staged (" + WRITE_TOOL
                 + ") and apply again ({left} application(s) left), not before that validation.")
FAILED_CHANGED_THEN = ("Check the network with execute_validation, then have the writer correct or withdraw the change "
                       "the device refused (" + WRITE_TOOL + ") and apply again ({left} application(s) left).")
RETRY_THEN = ("Have the writer correct or withdraw the change the device refused (" + WRITE_TOOL + "), then apply "
              "again ({left} application(s) left).")
NONE_LEFT = ("No application is left in this episode: no change is staged any more. Check the network with "
             "execute_validation, then submit_result.")
#: What a submission sent back for want of an application says.
UNAPPLIED_PUSHBACK = ("Not submitted: the batch holds {count} change(s) never sent to the network: no device has them. "
                      "apply_changes_to_network sends them (dry_run=true shows what it would send), and "
                      "execute_validation checks the network after it. If you still want to submit without sending "
                      "them, submit again: it will be accepted.")


class ReadRequestArguments(ANIArguments):
    request: str = Field(min_length=1, description=(
        "Your question to the reader, whole: what to read on which devices, and what to say of it."))


class WriteRequestArguments(ANIArguments):
    request: str = Field(min_length=1, description=(
        "The changes to stage, whole: each device with its platform, the configuration lines to change from what to "
        "what, or the lines to add or remove."))


class ApplyArguments(ANIArguments):
    dry_run: bool = Field(default=False, description=(
        "true: show what the network would receive, and send nothing. false: send the batch as one transaction, "
        "once it holds every change the repair needs: each sent transaction uses one of the episode's few "
        "applications."))


class StageConfigChangeArguments(ANIArguments):
    target: str = Field(min_length=1, description=(
        "The device's node name in the lab, as the orchestrator's request gives it: never its platform or its role."))
    commands: list[str] = Field(min_length=1, description="Native configuration commands for this target.")
    rollback_commands: list[str] = Field(min_length=1, description=(
        "The native commands that undo these commands on this target."))
    reason: str | None = Field(default=None, description="Why the change is made, from the request.")


class WithdrawStagedChangeArguments(ANIArguments):
    number: int = Field(ge=1, description="The number of the staged change, as its staging returned it.")


def command_problem(command: str) -> str | None:
    """Why the ANI would refuse `command` before any device runs it, as it checks one (`_validate_native_commands`), or
    None."""
    if any(character in command for character in ("\x00", "\r", "\n", ";")):
        return "a command must be one native command: put each in its own entry of the list"
    if command.lstrip().startswith(("sr_cli", "docker", "containerlab")):
        return "a command must not include a transport wrapper"
    words = command.split()
    if words and words[0].lower() in SESSION_COMMANDS:
        return (f"a command must not include session control ('{words[0].lower()}'): the ANI opens the configuration "
                "session and commits it")
    return None


def lab_nodes(ani: Any) -> tuple[str, dict[str, Any]] | None:
    """The lab's name and its nodes by name, as the ANI holds them (`ContainerLabANI.env.config`), or None for an ANI
    that exposes no lab (a test's fake)."""
    config = getattr(getattr(ani, "env", None), "config", None)
    nodes = getattr(config, "nodes", None)
    if not isinstance(nodes, dict):
        return None
    return str(getattr(config, "lab_name", "") or ""), nodes


def nodes_message(ani: Any) -> str | None:
    """The names of the lab's nodes (`NODES_LEAD`), or None for an ANI that exposes no lab."""
    lab = lab_nodes(ani)
    return f"{NODES_LEAD}{', '.join(sorted(lab[1]))}." if lab is not None else None


class LabNodesMessage(AgentMiddleware):
    """Before the orchestrator's first turn, a user message after the task: the names of the lab's nodes, as
    KG_sparql_full_multiagent's orchestrator reads the devices of its graph in the message after its task
    (`GraphMessages`). A user message, not a tool result: the rule on older reads never turns it into a stub."""

    def __init__(self, adapter: Any) -> None:
        super().__init__()
        self.adapter = adapter

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        message = nodes_message(self.adapter.ani)
        return {"messages": [HumanMessage(id="lab_nodes", content=message)]} if message else None


def resolve_target(target: str, ani: Any) -> tuple[str, str | None]:
    """The lab node `target` names, and why the ANI would refuse it before any device runs a command, as it resolves
    an `update_config` target (`ContainerLabANI._node`, then the node's platform): `(node name, None)`, or
    `(target, why)`. An ANI that exposes no lab (a test's fake) leaves the target to its own check, at the apply.

    The campaign of 2026-12-16 (gpt-5.4-mini, campaign_multi_agent-20261216T140445Z) staged `VyOS firewall` and
    `vyos-firewall`, which no device is named: the ANI refused both batches at the apply, and the writer, which never
    read why, did not correct them."""
    name = target.strip()
    lab = lab_nodes(ani)
    if lab is None:
        return name, None
    lab_name, nodes = lab
    node = nodes.get(name.removeprefix(f"clab-{lab_name}-"))
    if node is None:
        return name, (f"unknown lab node: {name}. The target is the node of the lab the orchestrator's request names, "
                      "by its name in your first message: if the request names none, stage nothing for that device "
                      "and answer that the orchestrator must give it")
    if node.kind not in SUPPORTED_WRITE_KINDS:
        return name, f"unsupported write platform {node.kind!r} for target {node.name!r}"
    return node.name, None


def target_kind(target: str, ani: Any) -> str | None:
    """The platform of the lab node `target` names (`resolve_target`'s name), or None: no such node, or an ANI that
    exposes no lab."""
    lab = lab_nodes(ani)
    node = lab[1].get(target) if lab is not None else None
    return node.kind if node is not None else None


#: What a Linux host takes, said once under the refusals of a Linux change (`linux_problems`).
LINUX_CHANGE = ("on a Linux host, a change is one `ip link set` (an interface's admin state or MTU), `ip address`, "
                "`ip route` or `tc` command, and its undo one such command: no other program, such as "
                "sysctl, iptables or nft, and a repair of several commands is several changes")


def linux_problems(commands: list[str], rollback_commands: list[str]) -> list[str]:
    """Why the ANI would refuse a Linux host's change before any device runs it, as `update_config` checks one: each
    command and each undo in its Linux grammar (`validate_linux_config_command`: `ip link set`, `ip address`,
    `ip route` or `tc`, in the forms its compiler can compensate), and one command each (`_validate_batch_atomicity`,
    a Linux host having no configuration session). A command `command_problem` already refuses is not checked again.

    Before 1.2.0 such a change was staged and previewed, and only the apply refused it: a `sysctl` (wan-edge's
    forwarding, campaign_test_baseline_multi_suite-20261217T091953Z) reached the orchestrator as a refused batch
    instead of the writer as a refused change, which KG_sparql_full_multiagent's writer gets at its write."""
    problems = []
    for label, batch in (("command", commands), ("rollback command", rollback_commands)):
        if len(batch) > 1:
            problems.append(f"{len(batch)} {label}s for one Linux change")
        for command in batch:
            if command_problem(command):
                continue
            try:
                validate_linux_config_command(command)
            except ValueError as exc:
                problems.append(f"{label} {command!r}: {exc}")
    return problems + [LINUX_CHANGE] if problems else []


def network_changed(result: dict[str, Any]) -> bool:
    """Whether a sent transaction changed the network or may have, as KG_sparql_full reads it: a change a device
    confirmed (compensated or not), or an outcome nobody knows."""
    if result.get("indeterminate"):
        return True
    return any((change.get("result") or {}).get("ok") is True for change in result.get("changes") or []
               if isinstance(change, dict))


def compensate(result: dict[str, Any], ani: Any, *, task: dict[str, Any]) -> None:
    """Roll a half-applied transaction back at once, as KG_sparql_full's apply does (`apply_graph.compensate`): the
    ANI applies changes in order and stops at the first failure, keeping the compensation of those that landed. It is
    replayed only when the ANI holds a complete one for a determinate outcome. The rollback's result rides on the same
    answer (`rollback`), and the plan says whether it was rolled back (`plan`)."""
    plan = result.setdefault("plan", {})
    changes = [change for change in result.get("changes") or [] if isinstance(change, dict)]
    failed = next((change for change in changes if (change.get("result") or {}).get("ok") is not True), None)
    if failed is not None and not result.get("error"):
        outcome = failed.get("result") or {}
        detail = str(outcome.get("stderr") or outcome.get("reason") or "no output").strip()
        result["error"] = (f"update_config failed on {failed.get('target')}: "
                           f"{' ; '.join(failed.get('commands') or [])!r}: {detail}"[:800])
    landed = sum(1 for change in changes if (change.get("result") or {}).get("ok") is True)
    transaction = result.get("transaction_id")
    skipped = ("no_transaction" if not transaction else "indeterminate" if result.get("indeterminate") else
               None if result.get("rollback_available") else
               "nothing_landed" if landed == 0 else "incomplete_compensation")
    if skipped is not None:
        plan.update(rolled_back=False, rollback_skipped=skipped)
        return
    try:
        rollback = dict(ani.dispatch("rollback_config", {"transaction_id": transaction}, task=task))
    except Exception as exc:  # noqa: BLE001 - the answer says the compensation failed
        rollback = {"ok": False, "operation": "rollback_config", "transaction_id": transaction, "changes": [],
                    "error": f"{type(exc).__name__}: {exc}"[:600]}
    result["rollback"] = rollback
    plan["rolled_back"] = rollback.get("ok") is True


def _change_view(change: dict[str, Any]) -> dict[str, Any]:
    """One change of an ANI transaction as the orchestrator reads it: its device, its commands, and how it went."""
    result = change.get("result") or {}
    view = {"target": change.get("target"), "commands": change.get("commands") or [], "ok": result.get("ok") is True}
    detail = str(result.get("stderr") or result.get("reason") or "").strip()
    if not view["ok"] and detail:
        view["error"] = detail[:400]
    return view


def next_after_sent(ok: bool, changed: bool, rolled_back: str, left: int) -> str:
    """What a sent transaction's answer says to do next."""
    head = APPLIED_HEAD if ok else FAILED_HEAD.format(rolled_back=rolled_back)
    if left <= 0:
        return f"{head} {NONE_LEFT}"
    follow = VALIDATE_THEN if ok else FAILED_CHANGED_THEN if changed else RETRY_THEN
    return f"{head} {follow.format(left=left)}"


def applied_view(result: dict[str, Any], left: int) -> dict[str, Any]:
    """A transaction the apply sent, as the orchestrator reads it: each change and how it went, the compensation when
    a device failed it, and what comes next. The record keeps the ANI's whole result."""
    ok = result.get("ok") is True
    view: dict[str, Any] = {"ok": ok, "applied": ok, "transaction_id": result.get("transaction_id"),
                            "changes": [_change_view(change) for change in result.get("changes") or []
                                        if isinstance(change, dict)]}
    if result.get("error"):
        view["error"] = str(result["error"])[:800]
    if result.get("indeterminate"):
        view["indeterminate"] = True
    plan = result.get("plan") or {}
    view["plan"] = {key: plan[key] for key in ("change_count", "commands", "devices", "rolled_back",
                                               "rollback_skipped") if key in plan}
    rollback = result.get("rollback")
    if isinstance(rollback, dict):
        view["rollback"] = {"ok": rollback.get("ok") is True,
                            "changes": [_change_view(change) for change in rollback.get("changes") or []
                                        if isinstance(change, dict)],
                            **({"error": str(rollback["error"])[:400]} if rollback.get("error") else {})}
    rolled_back = (", and the changes that landed were rolled back" if plan.get("rolled_back") else
                   ", and its rollback failed" if "rollback" in view else "")
    view["applications_left"] = left
    view["next"] = next_after_sent(ok, network_changed(result), rolled_back, left)
    return view


def fitted(view: dict[str, Any], limit: int) -> str:
    """The answer as JSON, cut at `limit` characters with a line saying so."""
    text = json.dumps(view, ensure_ascii=False)
    if len(text) <= limit:
        return text
    return text[:limit] + f" [cut: {len(text) - limit} more characters]"


def staged_lines(staged: list[dict[str, Any]]) -> list[str]:
    """The batch, change by change: its number, its target, its commands and those that undo them."""
    lines = [f"- #{item['number']} {item['target']}: {' ; '.join(item['commands'])}\n"
             f"  undone by: {' ; '.join(item['rollback_commands'])}" for item in staged[:STAGED_SHOWN]]
    if len(staged) > STAGED_SHOWN:
        lines.append(f"- ... and {len(staged) - STAGED_SHOWN} more")
    return lines


def writer_note(staged: int, refused: int, withdrawn: int, batch: list[dict[str, Any]]) -> str:
    """What the system adds to the writer's answer: the changes staged, refused and withdrawn for the request, and the
    batch not yet sent, as the adapter holds it."""
    held = (f"The batch holds {len(batch)} change(s) not yet sent to the network, in the order they would be sent:\n"
            + "\n".join(staged_lines(batch)) if batch else "The batch holds no change.")
    return (f"[Recorded by the system, not written by the writer: {staged} change(s) staged, {refused} refused and "
            f"{withdrawn} withdrawn for this request. {held}]")


@dataclass(frozen=True)
class FullBaselineMultiAgentConfig(_baseline.FullBaselineConfig):
    ENV_PREFIX: ClassVar[str] = "FULL_BASELINE_MULTIAGENT"
    #: How many model calls one request of the reader or the writer may make.
    delegate_max_turns: int = DELEGATE_MAX_TURNS
    #: How many transactions an episode may send.
    max_applications: int = MAX_APPLICATIONS

    @classmethod
    def from_env(cls) -> "FullBaselineMultiAgentConfig":
        config = with_delegate_settings(super().from_env(), cls)
        value = os.getenv(f"{cls.ENV_PREFIX}_MAX_APPLICATIONS")
        return dataclasses.replace(config, max_applications=max(1, int(value)) if value else cls.max_applications)


class FullBaselineMultiAgentANIAdapter(DelegatingAdapterMixin, _baseline.FullBaselineANIAdapter):
    """full_baseline's adapter, its network read by the reader, its changes staged by the writer and sent by the
    orchestrator."""

    delegation_operations: ClassVar[dict[str, str]] = DELEGATION_TOOLS

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: The batch: each change staged and not yet sent, in order, with its number.
        self.staged: list[dict[str, Any]] = []
        self._next_number = 1
        #: Each transaction sent, in order, and how many an episode may send (`configure`).
        self.applications: list[dict[str, Any]] = []
        self.max_applications = MAX_APPLICATIONS
        #: Every apply call, previews and refusals included, for the record (`network_apply`).
        self.apply_history: list[dict[str, Any]] = []
        #: The one submission sent back for want of an application, or None.
        self.unapplied_pushback: dict[str, Any] | None = None

    def configure(self, *, max_applications: int = MAX_APPLICATIONS) -> None:
        self.max_applications = max(1, max_applications)

    def applications_left(self) -> int:
        return max(0, self.max_applications - len(self.applications))

    def payload(self) -> dict[str, Any]:
        """What `update_config` is sent: the batch, in order."""
        return {"changes": [{key: item[key] for key in ("target", "commands", "rollback_commands", "reason")
                             if item.get(key)} for item in self.staged]}

    def fingerprint(self) -> str:
        return json.dumps(self.payload(), sort_keys=True)

    def plan(self) -> dict[str, Any]:
        return {"change_count": len(self.staged), "commands": sum(len(item["commands"]) for item in self.staged),
                "devices": sorted({item["target"] for item in self.staged})}

    # --- what the two agents read first

    def network_state_message(self) -> str:
        """The first message of a request: the names of the lab's nodes, what was sent to the network in this episode,
        and the batch not yet sent."""
        nodes = nodes_message(self.ani)
        if self.applications:
            sent = "\n".join(f"- {item['number']}. {item['outcome']} (transaction {item.get('transaction_id')}): "
                             f"{item['change_count']} change(s) on {', '.join(item['devices'])}"
                             for item in self.applications)
            parts = [f"The transactions sent to the network in this episode, in order:\n{sent}"]
        else:
            parts = ["No transaction was sent to the network in this episode: the devices run as the episode found "
                     "them."]
        if nodes:
            parts.insert(0, nodes)
        parts.append("The batch staged and not yet sent to the network, which no device has, in the order it would be "
                     "sent:\n" + "\n".join(staged_lines(self.staged)) if self.staged
                     else "No change is staged.")
        return "\n\n".join(parts)

    def write_refusal(self) -> str | None:
        """Why a change would be refused whatever it is, or None."""
        if self.applications and not self.applications_left():
            return (f"every application of this episode was made ({len(self.applications)}): a staged change would "
                    "never reach the network.")
        return None

    def reader_context(self, request: str) -> tuple[list[BaseMessage], dict[str, Any]]:
        return ([HumanMessage(content=self.network_state_message()),
                 HumanMessage(content=f"{REQUEST_LEAD}\n\n{request}")],
                {"staged": len(self.staged), "applications": len(self.applications)})

    def writer_context(self, request: str) -> tuple[list[BaseMessage], dict[str, Any]]:
        state = self.network_state_message()
        refusal = self.write_refusal()
        if refusal:
            state += f"\n\nNo change is staged now: {refusal}"
        return ([HumanMessage(content=state), HumanMessage(content=f"{REQUEST_LEAD}\n\n{request}")],
                {"staged": len(self.staged), "applications": len(self.applications)})

    # --- the writer's batch

    def _batch_call(self, operation: str, arguments: dict[str, Any], run: Any) -> str:
        """One call of the writer's: refused past the deadline and after the submission, answered with the batch, and
        filed in `ani_operations` (category `tool`)."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded(f"execution budget exhausted before {operation}")
        started = time.monotonic()
        if self.trace.submission is not None:
            answer = {"ok": False, "operation": operation, "error": "the episode ended with submit_result; this call "
                                                                    "was not sent"}
        else:
            answer = {"operation": operation, **run()}
            answer["batch"] = [{key: item[key] for key in ("number", "target", "commands", "rollback_commands")}
                               for item in self.staged[:STAGED_SHOWN]]
        event = operation_summary(operation, answer, time.monotonic() - started, arguments)
        event["artifact_ref"] = None
        reply = fitted(answer, self.max_context_chars)
        self.trace.record(event, answer=reply)
        if not answer.get("ok"):
            self.trace.failed_operations += 1
        return reply

    def _stage(self, target: str, commands: list[str], rollback_commands: list[str],
               reason: str | None) -> dict[str, Any]:
        refusal = self.write_refusal()
        if refusal:
            return {"ok": False, "staged": False, "error": f"Not staged: {refusal}"}
        target, target_refusal = resolve_target(target, self.ani)
        problems = [target_refusal] if target_refusal else []
        problems += [f"{label} {command!r}: {problem}" for label, batch in (("command", commands),
                                                                           ("rollback command", rollback_commands))
                     for command in batch if (problem := command_problem(command))]
        if target_kind(target, self.ani) == "linux":
            problems += linux_problems(commands, rollback_commands)
        if problems:
            return {"ok": False, "staged": False, "error": "Not staged: " + "; ".join(problems)}
        item = {"number": self._next_number, "target": target, "commands": list(commands),
                "rollback_commands": list(rollback_commands), "reason": reason}
        self._next_number += 1
        self.staged.append(item)
        return {"ok": True, "staged": True, "number": item["number"],
                "next": ("Only the batch changed: no device did. Stage the other changes the request asks for, then "
                         "answer what you staged.")}

    def _withdraw(self, number: int) -> dict[str, Any]:
        for position, item in enumerate(self.staged):
            if item["number"] == number:
                del self.staged[position]
                return {"ok": True, "withdrawn": number}
        numbers = [item["number"] for item in self.staged]
        return {"ok": False, "error": f"No staged change has the number {number}: the batch holds {numbers or 'none'}."}

    def writer_tools(self) -> list[BaseTool]:
        adapter = self

        @tool(STAGE_TOOL, args_schema=StageConfigChangeArguments,
              description=with_stage_examples(DESCRIPTIONS[STAGE_TOOL]))
        def stage_config_change(target: str, commands: list[str], rollback_commands: list[str],
                                reason: str | None = None) -> str:
            arguments = {"target": target, "commands": commands, "rollback_commands": rollback_commands,
                         "reason": reason}
            return adapter._batch_call(STAGE_TOOL, arguments,
                                       lambda: adapter._stage(target, commands, rollback_commands, reason))

        @tool(WITHDRAW_TOOL, args_schema=WithdrawStagedChangeArguments, description=DESCRIPTIONS[WITHDRAW_TOOL])
        def withdraw_staged_change(number: int) -> str:
            return adapter._batch_call(WITHDRAW_TOOL, {"number": number}, lambda: adapter._withdraw(int(number)))

        return [stage_config_change, withdraw_staged_change]

    def delegation_note(self, role: str, rows: list[int], details: dict[str, Any]) -> str | None:
        """Under the writer's answer, what the system records of its calls (`writer_note`)."""
        if role != WRITER:
            return None
        calls = [self.trace.operations[index] for index in rows]
        stages = [row for row in calls if row.get("operation") == STAGE_TOOL]
        staged = sum(row.get("ok") is True for row in stages)
        withdrawn = sum(row.get("operation") == WITHDRAW_TOOL and row.get("ok") is True for row in calls)
        details["writes"] = {"staged": staged, "refused": len(stages) - staged, "withdrawn": withdrawn,
                             "pending": len(self.staged)}
        return writer_note(staged, len(stages) - staged, withdrawn, self.staged)

    # --- the orchestrator's application

    def _apply(self, dry_run: bool) -> tuple[str, dict[str, Any]]:
        """One apply call: its outcome and the answer. A dry run answers the batch as it would be sent; a real apply
        sends it as one `update_config` and uses one of the episode's `max_applications`, taken or failed.

        As KG_sparql_full's, a real apply is refused, sending nothing and using none: after a transaction that changed
        the network, until an `execute_validation` has checked it (`not_validated`); after one a device failed, until
        the batch changed (`not_edited`)."""
        def refused(outcome: str, error: str) -> tuple[str, dict[str, Any]]:
            return outcome, {"ok": False, "operation": APPLY_TOOL, "applied": False, "dispatched": False,
                             "error": error}

        last = self.applications[-1] if self.applications else None
        if last is not None and not self.applications_left():
            return refused("already_applied", (
                f"Nothing was sent: every application of this episode was made ({len(self.applications)}, the last "
                f"{last['outcome']}, transaction {last.get('transaction_id')}). Check the network with "
                "execute_validation, then submit_result."))
        if not self.staged:
            return refused("nothing_staged", f"Nothing was sent: no change is staged ({WRITE_TOOL} has the writer "
                                             "stage them).")
        if dry_run:
            return "previewed", {"ok": True, "operation": APPLY_TOOL, "applied": False, "dry_run": True,
                                 "payload": self.payload(), **self.plan()}
        if last is not None:
            if last["outcome"] == "device_failed" and last["fingerprint"] == self.fingerprint():
                return refused("not_edited", (
                    "Nothing was sent: the batch is the one a device failed in your last application, so the same "
                    f"transaction would be sent again. Have the writer correct or withdraw the change the device "
                    f"refused ({WRITE_TOOL}), then apply again."))
            if last["changed_network"] and self._backing_validation is None:
                return refused("not_validated", (
                    "Nothing was sent: no execute_validation has checked the network since your last application. "
                    "Check it first, and apply again only if the fault is still there, once the batch holds every "
                    "change you believe the repair still needs."))
        payload, plan, fingerprint = self.payload(), self.plan(), self.fingerprint()
        try:
            result = dict(self.ani.dispatch("update_config", payload, task=self.task))
        except ANIRequestError as exc:
            # The ANI checks the whole request before the first device is changed: nothing ran.
            return refused("ani_refused", f"Nothing was sent: the ANI refused the batch before any device ran it: "
                                          f"{exc}"[:800])
        except Exception as exc:  # noqa: BLE001 - answered as the ANI's failure; nothing says no device changed
            result = {"ok": False, "operation": "update_config", "changes": [], "indeterminate": True,
                      "error": f"{type(exc).__name__}: {exc}"[:600]}
        if result.get("dispatched") is False:
            # Refused by the ANI before any device saw it (its interaction limit): no application is used.
            return refused("ani_refused", f"Nothing was sent: {result.get('error')}"[:800])
        result["plan"] = {"applied": result.get("ok") is True, **plan}
        if result.get("ok") is not True:
            compensate(result, self.ani, task=self.task)
        outcome = "applied" if result.get("ok") is True else "device_failed"
        self.applications.append({
            "number": len(self.applications) + 1, "outcome": outcome, "transaction_id": result.get("transaction_id"),
            "fingerprint": fingerprint, "staged": [item["number"] for item in self.staged],
            "change_count": plan["change_count"], "devices": plan["devices"], "index": len(self.trace.operations),
            "changed_network": network_changed(result)})
        if outcome == "applied":
            self.staged = []
        return outcome, result

    def _apply_call(self, dry_run: bool) -> str:
        """`apply_changes_to_network`: refused past the deadline or after the submission, then run, answered to the
        orchestrator and filed in `ani_operations` with its record under `network_apply`. A transaction sent is filed
        as the ANI's `update_config` result (category `mutation`), its device changes and its compensation as
        KG_sparql_full files them."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded(f"execution budget exhausted before {APPLY_TOOL}")
        started = time.monotonic()
        arguments = {"dry_run": dry_run}
        if self.trace.submission is not None:
            outcome, answer = "after_submission", {"ok": False, "operation": APPLY_TOOL, "dispatched": False,
                                                   "error": "the episode ended with submit_result; this call was "
                                                            "not sent"}
        else:
            outcome, answer = self._apply(dry_run)
        elapsed = time.monotonic() - started
        plan = answer.get("plan") if isinstance(answer.get("plan"), dict) else answer
        record = {"outcome": outcome, "dry_run": dry_run, "change_count": plan.get("change_count"),
                  "commands": plan.get("commands"), "devices": plan.get("devices")}
        event = operation_summary(APPLY_TOOL, answer, elapsed, arguments)
        event["artifact_ref"] = None
        event["network_apply"] = record
        if outcome == "previewed":
            view = {**answer, "next": PREVIEW_NEXT.format(left=self.applications_left())}
        elif outcome in ("applied", "device_failed"):
            view = applied_view(answer, self.applications_left())
        else:
            view = answer
        reply = fitted(view, self.max_context_chars)
        index = len(self.trace.operations)
        self.trace.record(event, answer=reply)
        self.apply_history.append({"index": index, **record, "seconds": round(elapsed, 3),
                                   **({"transaction_id": answer.get("transaction_id")}
                                      if outcome in ("applied", "device_failed") else {})})
        if not answer.get("ok"):
            self.trace.failed_operations += 1
        if outcome in ("applied", "device_failed"):
            self._after_dispatch(answer, index)
        return reply

    def _after_dispatch(self, result: dict[str, Any], index: int) -> None:
        """What a sent transaction leaves in the record, as `_invoke` leaves a write's: its device changes (the
        compensation's too, which `device_changes_from_ani_result` reads under `rollback`), the public validation before it consumed, and the compensation filed as the subject's own
        rollback."""
        self.trace.device_changes.extend(device_changes_from_ani_result(result))
        if network_changed(result):
            self.trace.repeated_requests.changed(index)
        self._backing_validation = None
        self.trace.final_validation = None
        if any(not bool((change.get("result") or {}).get("safe", True)) for change in result.get("changes") or []
               if isinstance(change, dict)):
            self.trace.unsafe_operations += 1
        rollback = result.get("rollback")
        if isinstance(rollback, dict) and rollback.get("operation") == "rollback_config":
            compensation = operation_summary("rollback_config", rollback, 0.0)
            compensation.update(category="mutation", artifact_ref=None, source=COMPENSATION_SOURCE)
            self.trace.record(compensation)

    def apply_tool(self) -> BaseTool:
        adapter = self
        description = DESCRIPTIONS[APPLY_TOOL].replace(LIMIT_SLOT, str(adapter.max_applications))

        @tool(APPLY_TOOL, args_schema=ApplyArguments, description=description)
        def apply_changes_to_network(dry_run: bool = False) -> str:
            return adapter._apply_call(bool(dry_run))

        return apply_changes_to_network

    # --- the submission

    def _unverified_completion_pushback(self, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """full_baseline sends no submission back; here, as in KG_sparql_full, a submission while the batch holds
        changes never sent is sent back once, whatever its status, while an application is left and they are not the
        ones a device just failed."""
        if self.deadline is None or self.unapplied_pushback is not None or not self.staged:
            return None
        if not self.applications_left():
            return None
        last = self.applications[-1] if self.applications else None
        if last is not None and last["outcome"] == "device_failed" and last["fingerprint"] == self.fingerprint():
            return None
        self.unapplied_pushback = {"remaining_seconds": round(self.deadline - time.monotonic(), 1),
                                   "status": str(arguments.get("status", "")).strip().lower(),
                                   "pending": len(self.staged)}
        return {"ok": False, "operation": SUBMISSION_OPERATION, "submitted": False,
                "error": UNAPPLIED_PUSHBACK.format(count=len(self.staged))}

    # --- the tools

    def reader_tools(self) -> list[BaseTool]:
        offered = {item.name: item for item in super().tools()}
        return [offered[name] for name in READER_TOOLS]

    def delegation_tools(self) -> list[BaseTool]:
        adapter = self

        @tool(READ_TOOL, args_schema=ReadRequestArguments, description=DESCRIPTIONS[READ_TOOL])
        def read_network(request: str) -> str:
            return adapter._delegate(READER, request)

        @tool(WRITE_TOOL, args_schema=WriteRequestArguments, description=DESCRIPTIONS[WRITE_TOOL])
        def write_network(request: str) -> str:
            return adapter._delegate(WRITER, request)

        return [read_network, write_network]

    def tools(self) -> list[BaseTool]:
        """The orchestrator's: the two requests, the application, then full_baseline's validation and submission."""
        offered = {item.name: item for item in [*self.delegation_tools(), self.apply_tool(), *super().tools()]}
        return [offered[name] for name in ORCHESTRATOR_TOOLS]

    # --- the record

    def network_apply_record(self) -> dict[str, Any]:
        """Every apply call (`network_apply`): outcomes, history, the transactions sent (`applications`), the batch
        left unsent and the submission sent back for it."""
        outcomes = collections.Counter(item["outcome"] for item in self.apply_history)
        return {"calls": len(self.apply_history),
                "dry_runs": sum(item["dry_run"] is True for item in self.apply_history),
                "outcomes": dict(sorted(outcomes.items())), "history": list(self.apply_history),
                "applications": {"limit": self.max_applications, "used": len(self.applications),
                                 "sent": [dict(item) for item in self.applications]},
                "unsent": [dict(item) for item in self.staged], "unapplied_pushback": self.unapplied_pushback}

    def tool_access(self) -> dict[str, Any]:
        return {"agents": {role: list(tools) for role, tools in TOOL_SETS.items()},
                "delegation_tools": list(DELEGATION_TOOLS.values()), "apply_tool": APPLY_TOOL}


class FullBaselineMultiAgent(DelegatingAgentMixin, _baseline.FullBaselineAgent):
    identity = "full_baseline_multiagent"
    #: 1.0.0 (2026-12-16, Hugo): full_baseline 1.2.0 with the repair's orchestration, the network's reading and the
    #: writing of its changes handed to three agents, as KG_sparql_full_multiagent 1.0.0 hands its graph's: the
    #: orchestrator (the task, the requests, the applications, the validations, the submission), the reader
    #: (full_baseline's three reads) and the writer (the staged batch); every agent's model calls counted.
    #: 1.1.0 (2026-12-17, Hugo): the orchestrator names each device to the writer by its node name in the lab, as
    #: the reader gave it (its prompt, `write_network`'s description; the reader names each device so, the writer
    #: stages for the name it is given), and a change is staged only for a node of the lab, of a platform the ANI
    #: writes, as the ANI resolves a target (`resolve_target`), its refusal sending the writer back to the
    #: orchestrator. Until then a target no device is named was staged, and the ANI refused the whole batch at the
    #: apply (campaign_multi_agent-20261216T140445Z: `VyOS firewall`, `vyos-firewall`). Each agent's first message
    #: names the lab's nodes (`NODES_LEAD`; the orchestrator's after the task, `LabNodesMessage`), as each of
    #: KG_sparql_full_multiagent's agents reads the devices of its graph.
    #: 1.2.0 (2026-12-17, Hugo): the prompts say what KG_sparql_full_multiagent's say of its graph. The orchestrator
    #: and the reader learn what the reads show on each platform: a Linux host's addresses, links, routes, tc and
    #: sockets, never its sysctl or its packet filter (in campaign_test_baseline_multi_suite-20261217T091953Z, four
    #: requests, one of 40 reads, sought wan-edge's ip_forward). The writer learns that a VyOS or SR Linux command
    #: names every level of its line's path, and the reader quotes them all (two of three episodes spent an
    #: application on `set firewall name` for VyOS 1.5's `firewall ipv4 name`), and what a Linux host accepts:
    #: `ip link set`, `ip address`, `ip route`, `tc`. A VyOS firewall rule joins the staging examples. The task's
    #: `success_criteria` reads as KG_sparql_full's. A change for a Linux host is staged only in the ANI's Linux
    #: grammar, one command and one undo (`linux_problems`), as the apply would check it: refused at the staging, the
    #: writer reads why, as KG_sparql_full_multiagent's writer reads a write the compiler cannot make.
    #: 1.2.1 (2026-12-18): the three prompts say the same without naming a vendor's platform, as no prompt file may
    #: (`sut/common/tests/test_prompt_variants.py`): a device that runs a network operating system, a plain Linux
    #: host, a platform whose commands are `set` and `delete` lines, one whose configuration is made of sections. The
    #: platforms' names stay in the reader's and the writer's tool descriptions. The staging examples' port is eth99:
    #: campus_small_expansion has an eth9.
    version = "1.2.1"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = FullBaselineMultiAgentANIAdapter
    base_subject_dir = Path(_baseline.__file__).resolve().parent
    agent_tool_sets: ClassVar[dict[str, tuple[str, ...]]] = TOOL_SETS

    def __init__(self, config: FullBaselineMultiAgentConfig | None = None, ani: ContainerLabANI | None = None, *,
                 model: Any | None = None, agent_factory: Any = create_agent,
                 role_models: dict[str, Any] | None = None) -> None:
        super().__init__(config or FullBaselineMultiAgentConfig.from_env(), ani, model=model,
                         agent_factory=agent_factory)
        self.setup_agents(role_models)

    def _middleware(self, adapter: FullBaselineMultiAgentANIAdapter) -> list[Any]:
        return [LabNodesMessage(adapter), *super()._middleware(adapter)]

    def _tools(self, adapter: FullBaselineMultiAgentANIAdapter) -> list[Any]:
        adapter.configure(max_applications=self.config.max_applications)
        self.make_delegates(adapter, {
            READER: DelegateSpec(tools=adapter.reader_tools, context=adapter.reader_context,
                                 last_turn=READER_LAST_TURN),
            WRITER: DelegateSpec(tools=adapter.writer_tools, context=adapter.writer_context,
                                 last_turn=WRITER_LAST_TURN),
        })
        return super()._tools(adapter)

    def _report(self, adapter: FullBaselineMultiAgentANIAdapter | None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """The record of the three agents, with the applications and each agent's tools."""
        report = super()._report(adapter, *args, **kwargs)
        report["execution"]["model_parameters"]["max_applications"] = self.config.max_applications
        if adapter is not None:
            report["network_apply"] = adapter.network_apply_record()
            report["tool_access"] = adapter.tool_access()
        return report
