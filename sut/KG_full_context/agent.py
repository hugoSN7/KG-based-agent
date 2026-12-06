"""KG_full_context: `langchain_agent_v2` handed the lab's whole knowledge graph as JSON, with no read tool.

Before the model's first call the subject builds the knowledge graph `kg_constraint_agentic_ai`
builds (`graph.build_graph`: the same evidence, pipeline and ontology) and hands the model every
node of it as JSON, in one message after the task. After each change the model makes to the
network, it builds the graph again from the devices as they are then and hands it over the same
way, in place of the one before (`GraphMessages`). The model has no read tool: no topology, no
device view, no `get_object`, no graph walk. It repairs with v2's device writes
(`update_config`, `update_object`), checks with `execute_validation`, undoes with
`rollback_config` and ends with `submit_result`, each with v2's text. The prompt is the step-back
prompt with the graph's ontology (the `# Ontology` section of `kg_constraint_agentic_ai_v2`'s) and
what the graph leaves out: the management ports, and the user endpoints.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.self_execute import can_have_changed_the_network
from sut.common.langchain.baseline_tools import MUTATIONS
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.own_reads import count_the_models_calls, read_on_own_behalf
from sut.common.langchain.v2_agent import LangChainAgentV2, LangChainAgentV2Config
from sut.common.langchain.v2_tools import TOOLS as V2_TOOLS
from sut.common.langchain.v2_tools import PlainANIAdapter
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments
from sut.common.langchain.v2_tools import simple_topology

from . import graph


#: v2's reads, none of which this subject offers.
READ_TOOLS = ("get_topology_simple", "get_state", "get_running_config", "get_object")
#: The tools the model is handed, in v2's order.
TOOLS = tuple(name for name in V2_TOOLS if name not in READ_TOOLS)
#: What the record names as the origin of the reads made before the model's first call. A row
#: with `source` is no call of the model's: the judge does not count it.
GRAPH_SOURCE = "knowledge_graph_before_first_turn"
#: The origin of the reads of a graph rebuilt after a change the model made to the network.
REBUILD_SOURCE = "knowledge_graph_after_change"
#: The ANI operation every build calls before it reads the devices (ANI v0.11): the judge's
#: priming, offered to no model (`collect.prime_learned_tables`).
PRIME_OPERATION = graph.collect.PRIME_OPERATION
#: When the graph handed before the first turn was built, as its header says it.
BUILT_BEFORE_FIRST_TURN = "built before your first turn"


def graph_header(built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The first line of the message that carries the graph, saying when it was `built`."""
    return (f"The knowledge graph of the lab, {built} from the configuration and state of its devices read through "
            "the ANI: one JSON object per node, with its id, the device it belongs to (device; a value such as an "
            "address, a subnet or a VLAN id has none), its type, its label, its values and its relations to other "
            "nodes by id, named as in the # Ontology section.")


#: The first line of the message that carries the graph built before the first turn.
GRAPH_HEADER = graph_header()


def rebuilt_after(tools: list[str]) -> str:
    """When a graph rebuilt after a change was built, as its header says it."""
    return f"rebuilt after your change to the network ({', '.join(tools)})"


def superseded(built: str, tools: list[str]) -> str:
    """What stands where a graph was once a newer one replaces it: the model reads one graph,
    the one that describes the network as it is (`GraphMessages`)."""
    return (f"Here was the knowledge graph {built}. It described the network before your change "
            f"({', '.join(tools)}): the graph rebuilt after that change, further down, replaces it.")


def not_rebuilt(tools: list[str], error: Any) -> str:
    """The message when the graph could not be rebuilt after a change: the graph before stays."""
    return f"The knowledge graph could not be rebuilt after your change to the network ({', '.join(tools)}): {error}"


#: How a node is named where v2 says "as get_topology_simple lists it": this model has no
#: topology tool, and the graph gives a device's own name as the label of its PhysicalChassis
#: (its VirtualMachine is labelled with its OS too, `firewall_VyOS`; checked on campus_small).
NODE = "One node name: the device of the graph's nodes, the label of its PhysicalChassis."


#: Said before the graph: the device names the tools take, and that an id is none of them.
#: The description of `node` alone did not do it: in reports/manual seed113755981
#: (2026-11-17) gpt-4o-mini sent update_object three writes to `OS_VyOS_firewall`, the
#: firewall's VirtualMachine node_id. The names are the graph's own PhysicalChassis labels.
DEVICES_LEAD = ("Devices, by the name the tools take (the label of each PhysicalChassis, and the device of every "
                "node of theirs; an id is not a device name): ")


#: Said after the device names: the nodes of the lab the graph does not describe, each with the
#: ports it shares a segment with. This model has no topology tool, while the step-back subjects
#: that have one (`get_topology_simple`) read which switch port and which gateway interface every
#: user endpoint sits beside; the graph shows an endpoint only as an unnamed entry of an ARP or
#: MAC table (2026-11-18, Hugo). The lines are that tool's links, restricted to these nodes: what
#: the lab declares, not what it is now, for them as for the subjects that read the tool.
OUTSIDE_LEAD = ("Nodes of the lab the graph does not describe (user endpoints: the graph shows them only as entries "
                "in ARP and MAC tables), by the name the tools take, each with the ports it shares a segment with, "
                "as the lab's declared topology gives them (the lab as designed, not its state):")
#: Said of a node the graph does not describe and the declared topology places on no segment.
NO_DECLARED_PORT = "no port declared"


def device_names(nodes: list[dict[str, Any]]) -> list[str]:
    """The label of every PhysicalChassis of these nodes, sorted."""
    return sorted({str(node["label"]) for node in nodes
                   if node.get("label") and "PhysicalChassis" in (
                       node["type"] if isinstance(node.get("type"), list) else [node.get("type")])})


def outside_attachments(topology: dict[str, Any] | None, outside: list[str]) -> list[str]:
    """One line per link of `get_topology_simple` with a port of a node in `outside`, that node's
    port first (`finance1 eth1 | leaf2 ethernet-1/30 | spine1 irb0.30 | spine2 irb0.30`); a node on
    no link gets one line saying so. Sorted. When the topology could not be read, one line per
    node says that instead."""
    if not outside:
        return []
    if not (topology or {}).get("ok"):
        error = (topology or {}).get("error") or "no answer"
        return [f"{name}: the declared topology could not be read ({error})" for name in sorted(outside)]
    wanted, linked, lines = set(outside), set(), []
    for link in simple_topology(topology).get("links") or []:
        ends = [link["endpoint1"], link["endpoint2"]] if "endpoint1" in link else list(link.get("endpoints") or [])
        nodes = {str(end.get("node")) for end in ends}
        if not nodes & wanted:
            continue
        linked |= nodes & wanted
        ends = sorted(ends, key=lambda end: str(end.get("node")) not in wanted)
        lines.append(" | ".join(f"{end.get('node')} {end.get('interface')}" for end in ends))
    lines += [f"{name}: {NO_DECLARED_PORT}" for name in outside if name not in linked]
    return sorted(lines)


def outside_block(attachments: list[str]) -> str:
    """The lines on the lab's nodes the graph does not describe, or nothing when there are none."""
    return "\n".join([OUTSIDE_LEAD, *(f"- {line}" for line in attachments)]) if attachments else ""


def whole_graph_message(nodes: list[dict[str, Any]], outside: list[str] = (),
                        built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The message with every node of the graph: what it is and when it was `built`, the device
    names, the lab's nodes the graph does not describe and their declared ports
    (`outside_attachments`), the nodes."""
    names = device_names(nodes)
    lines = [line for line in (f"{DEVICES_LEAD}{', '.join(names)}." if names else "",
                               outside_block(list(outside))) if line]
    lead = "\n".join(lines) + "\n\n" if lines else ""
    shown = graph.presented(nodes, graph.DeviceGraph(nodes).owners())
    return f"{graph_header(built)}\n\n{lead}" + json.dumps(shown, separators=(",", ":"), ensure_ascii=False)


def changed_tools(changes: list[dict[str, Any]]) -> list[str]:
    """The tools of these changes, each once, in the order the model called them."""
    return list(dict.fromkeys(str(change["operation"]) for change in changes))


class UpdateObjectArguments(V2UpdateObjectArguments):
    node: str = Field(min_length=1, description=NODE)


#: How a ping's source is named, where v2 says "the node": the graph's objects carry node_ids
#: (`OS_VyOS_firewall`, `L3_firewall_eth2`), which the ANI refuses as unknown lab nodes, and
#: the desks a ping is often sent from are no device of the graph. In reports/manual
#: seed822799516 (2026-11-17) 13 of the model's 17 validations were refused so.
SOURCE = ("icmp: the node the pings are sent from, by its name: the device of the graph's nodes, or as the "
          "public validation names the ends of its pings. An id of the graph is not a node name.")


class ValidationCheck(V2ValidationCheck):
    source: str | None = Field(default=None, description=SOURCE)


class ExecuteValidationArguments(V2ExecuteValidationArguments):
    checks: list[ValidationCheck] = Field(
        min_length=1, description=V2ExecuteValidationArguments.model_fields["checks"].description)


@dataclass(frozen=True)
class KGFullContextConfig(LangChainAgentV2Config):
    ENV_PREFIX: ClassVar[str] = "KG_FULL_CONTEXT"


class KGFullContextANIAdapter(PlainANIAdapter):
    """v2's adapter without any read tool, which builds the graph on the subject's behalf."""

    #: How the graph is built: (adapter, directory, source) -> (nodes or None, report).
    build_graph = staticmethod(graph.build_graph)
    #: The origin of the reads of a graph rebuilt after a change, for the record.
    rebuild_source = REBUILD_SOURCE

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        #: What the build before the first call gave, for the record (`KGFullContextAgent._report`).
        self.knowledge_graph: dict[str, Any] | None = None
        #: Each graph rebuilt after a change to the network, for the record (`graph_after_change`).
        self.graph_rebuilds: list[dict[str, Any]] = []
        #: Where the graph built before the first call is kept; the rebuilt ones go beside it.
        self.first_directory: Path | None = None
        #: The lines on the lab's nodes the graph does not describe: the declared topology, read
        #: once before the first call, which no change of the model's touches.
        self.outside: list[str] = []
        #: The rows of `ani_operations` of the model's writes the ANI said applied nothing
        #: (`_invoke`): no graph is rebuilt after them.
        self.not_applied: set[int] = set()

    def _invoke(self, operation: str, arguments: dict[str, Any], **kwargs: Any) -> str:
        """v2's call, which also notes a write whose answer says nothing was applied.

        The ANI says so in three ways, all before or without a device change:
        - it refused the request before any device saw it (`ContainerLabANI.update_config`
          validates every change first, `update_object` compiles before it writes): the
          answer carries no change;
        - a change failed on the device: a change is committed whole or not at all (SR Linux,
          VyOS, Arista EOS) or holds one command (Linux), and the first failure stops the
          ones after it, so a write with no successful change applied none;
        - nothing to do (a no-op, a rollback with nothing left to undo): no successful change.
        An indeterminate outcome (a transport failure after the device may have committed)
        is not one of them: the graph is rebuilt after it, as after any write that applied
        a change. In 1.1.0 the graph was rebuilt after every write a tool received; in
        campaign-test-3-20261119T101006Z 3 of the 11 rebuilds followed a write that applied
        nothing, about 90 s.
        """
        rows, changes = len(self.trace.operations), len(self.trace.device_changes)
        answer = super()._invoke(operation, arguments, **kwargs)
        if operation in MUTATIONS and len(self.trace.operations) > rows:
            applied = any((change.get("result") or {}).get("ok") is True
                          for change in self.trace.device_changes[changes:])
            if not applied and not self.trace.operations[rows].get("indeterminate"):
                self.not_applied.add(rows)
        return answer

    def tools(self) -> list[BaseTool]:
        surface = [item for item in super().tools() if item.name not in READ_TOOLS]
        for item in surface:
            if item.name == "update_object":
                item.args_schema = UpdateObjectArguments
            if item.name == "execute_validation":
                item.args_schema = ExecuteValidationArguments
        return surface

    def graph_directory(self) -> Path:
        """Where this episode's graph and the evidence it came from are kept."""
        episode = re.sub(r"[^A-Za-z0-9._-]+", "_", str(self.task.get("scenario_id") or "episode"))
        return self.artifact_directory / "kg_full_context" / f"{episode}-{time.strftime('%Y%m%dT%H%M%S')}"

    def graph_message(self) -> str:
        """The message: every node of the lab's knowledge graph, or why there is none."""
        self.first_directory = self.graph_directory()
        nodes, report = self.build_graph(self, self.first_directory, GRAPH_SOURCE)
        outside = graph.nodes_outside_graph(self.ani)
        # The declared topology, read only for the nodes the graph leaves out: their ports.
        topology = read_on_own_behalf(self, "get_topology", {}, GRAPH_SOURCE) if outside else None
        self.outside = attachments = outside_attachments(topology, outside)
        message = (whole_graph_message(nodes, attachments) if nodes is not None
                   else f"{GRAPH_HEADER}\n\nThe knowledge graph could not be built: {report.get('error')}")
        self.knowledge_graph = {**report, "nodes_outside_graph": attachments, "chars": len(message)}
        return message

    def rebuilt_message(self, nodes: list[dict[str, Any]], built: str) -> tuple[str, dict[str, Any]]:
        """The message of a graph rebuilt after a change, as the one before the first turn was
        written, and what the record adds about it: here every node, nothing more."""
        return whole_graph_message(nodes, self.outside, built), {}

    def graph_after_change(self, changes: list[dict[str, Any]]) -> tuple[str, bool]:
        """The message after a change to the network: the graph built again from the devices as
        they are now, with the same priming, reads and stages as before the first turn
        (`graph.build_graph`), and whether it could be. `changes` are the model's calls that can
        have changed the network since the last build, each `{"operation", "index"}` (its row in
        `ani_operations`)."""
        started = time.monotonic()
        tools = changed_tools(changes)
        first = self.first_directory or self.graph_directory()
        directory = first.with_name(f"{first.name}.after_change_{len(self.graph_rebuilds) + 1}")
        nodes, report = self.build_graph(self, directory, self.rebuild_source)
        if nodes is None:
            message, extra = not_rebuilt(tools, report.get("error")), {}
        else:
            message, extra = self.rebuilt_message(nodes, rebuilt_after(tools))
        self.graph_rebuilds.append({"after": changes, **report, **extra, "chars": len(message),
                                    "seconds": round(time.monotonic() - started, 3)})
        return message, nodes is not None


def changes_to_the_network(rows: list[dict[str, Any]], start: int,
                           not_applied: set[int] | frozenset[int] = frozenset()) -> list[dict[str, Any]]:
    """The model's calls from `start` on that changed the network or may have: a write a tool
    received (the shared rule, `can_have_changed_the_network`, which leaves out a call refused
    before any tool ran), but for one whose answer said nothing was applied (`not_applied`,
    `KGFullContextANIAdapter._invoke`). A row with `source` is the subject's own, never a change."""
    return [{"operation": row["operation"], "index": index}
            for index, row in enumerate(rows[start:], start)
            if not row.get("source") and row.get("category") == "mutation" and index not in not_applied
            and can_have_changed_the_network(row["operation"], row.get("arguments"), row)]


class GraphMessages(AgentMiddleware):
    """The graph the model reads: built before its first call, and built again before the
    next model call after each change the model made to the network.

    A multi-fault network keeps its other faults after one is repaired, and a graph built once
    shows all of them for the whole episode; this model has no read tool to see what its write
    did, where the step-back subjects with reads can read a device again. So each change
    (`changes_to_the_network`) is followed by a new user message with the graph rebuilt from the
    devices as they are then (`KGFullContextANIAdapter.graph_after_change`), right after the
    write's answer, and the message of the graph before becomes a line saying so (`superseded`):
    the model reads one graph, the latest. A user message, not a tool result: the rule on older
    reads never turns it into a stub. A graph that could not be rebuilt is said, and the one
    before stays whole. Several writes before one model call give one rebuild.
    """

    def __init__(self, adapter: KGFullContextANIAdapter) -> None:
        super().__init__()
        self.adapter = adapter
        #: How many rows of `ani_operations` were looked at for changes.
        self.scanned = 0
        #: The graph the model reads whole: its message id and when it was built.
        self.shown: tuple[str, str] | None = None

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any]:
        message = self.adapter.graph_message()
        self.scanned = len(self.adapter.trace.operations)
        message_id = "knowledge_graph_0"
        if (self.adapter.knowledge_graph or {}).get("ok"):
            self.shown = (message_id, BUILT_BEFORE_FIRST_TURN)
        return {"messages": [HumanMessage(id=message_id, content=message)]}

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        adapter = self.adapter
        if adapter.trace.submission is not None:
            # The episode is over: `_stop_after_submission` ends the graph before any model call.
            return None
        changes = changes_to_the_network(adapter.trace.operations, self.scanned, adapter.not_applied)
        self.scanned = len(adapter.trace.operations)
        if not changes:
            return None
        message, rebuilt = adapter.graph_after_change(changes)
        self.scanned = len(adapter.trace.operations)
        message_id = f"knowledge_graph_{len(adapter.graph_rebuilds)}"
        update = [HumanMessage(id=message_id, content=message)]
        if rebuilt:
            tools = changed_tools(changes)
            if self.shown is not None:
                # Same id: the graph's state replaces that message where it stands.
                update.insert(0, HumanMessage(id=self.shown[0], content=superseded(self.shown[1], tools)))
            self.shown = (message_id, rebuilt_after(tools))
        return {"messages": update}

    # Device commands and the pipeline's stages, as a tool call's are: off the event loop, so
    # that the budget's wait_for can end the episode while they run.
    async def abefore_agent(self, state: Any, runtime: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self.before_agent, state, runtime)

    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.before_model, state, runtime)


class KGFullContextAgent(LangChainAgentV2):
    identity = "KG_full_context"
    #: 1.1.0 (2026-11-19): the graph is rebuilt after each change the model makes (`GraphMessages`).
    #: 1.2.0 (2026-11-19): not after a write whose answer says nothing was applied (`_invoke`).
    #: 1.3.0 (2026-11-19): each ruleset followed by its rules in fw_order (`graph.reading_order`).
    #: 1.4.0 (2026-11-20): each switching port states its mode, access or trunk (`interfaceMode`,
    #: from the pipeline), and the prompt's `# Ontology` names it.
    #: 1.5.0 (2026-11-20): every build, the first included, primes the learned tables first, as
    #: the judge does before the subject (`collect.prime_learned_tables`, ANI v0.11).
    #: 1.6.0 (2026-11-20): an MLAG domain and its ids are values the two switches of a pair share
    #: (`graph.SHARED_TYPES`): each switch's port channels and VLAN interfaces name their device.
    #: 1.7.0 (2026-11-21, Hugo): the prompt has `# Configuration compliance`, as every repair prompt.
    #: 1.8.0 (2026-11-22, Hugo): a node no relation ties to a device, such as a detached ruleset and
    #: its rules, is the one device its name names (`graph.DeviceGraph.adopted`).
    #: 1.9.0 (2026-11-22, Hugo): a routing instance states its type (`vrfType`: mac-vrf, ip-vrf,
    #: default) and a subinterface the instance it is in (`interfaceInVrf`), from the pipeline; the
    #: prompt's `# Ontology` names both.
    version = "1.9.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGFullContextANIAdapter

    def __init__(
        self,
        config: KGFullContextConfig | None = None,
        ani: ContainerLabANI | None = None,
        *,
        model: Any | None = None,
        agent_factory: Any = create_agent,
    ) -> None:
        super().__init__(config or KGFullContextConfig.from_env(), ani, model=model, agent_factory=agent_factory)

    def _middleware(self, adapter: KGFullContextANIAdapter) -> list[Any]:
        return [GraphMessages(adapter), *super()._middleware(adapter)]

    def _report(self, adapter: KGFullContextANIAdapter | None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """v2's record, counting the model's calls only, with what the graph builds gave."""
        report = super()._report(adapter, *args, **kwargs)
        count_the_models_calls(report)
        report["execution"]["knowledge_graph_before_first_turn"] = adapter.knowledge_graph if adapter is not None else None
        report["execution"]["knowledge_graph_after_changes"] = list(adapter.graph_rebuilds) if adapter is not None else []
        # The model's writes the ANI said applied nothing, after which no graph was rebuilt.
        report["execution"]["knowledge_graph_writes_not_applied"] = [
            {"operation": report["ani_operations"][index]["operation"], "index": index}
            for index in sorted(adapter.not_applied)] if adapter is not None else []
        return report
