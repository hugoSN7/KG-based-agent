"""KG_simple_context: KG_full_context with its knowledge graph said in a smaller ontology.

The same graph as KG_full_context, built from the same evidence by the same pipeline and stages
(`graph.build_graph`), before the first turn and again after each change the model makes to the
network (`GraphMessages`). Only what the model reads of it differs: instead of the 367 nodes of
37 classes of the pipeline's ontology (campus_small), 92 objects of 8 classes (`simple.simplify`):
Device, Interface, Zone, Ruleset, Route, NATRule, DHCPPool, QoSRule, each value written where it is
used. The prompt's `# Ontology` section describes those 8 classes instead of the pipeline's. Tools,
rebuilds and record are KG_full_context's (`KGFullContextAgent`), so a defect fixed there is fixed here.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain_core.tools import BaseTool
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.own_reads import read_on_own_behalf
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments

from . import simple

from sut.KG_full_context import agent as _full
from sut.KG_full_context import graph as _graph
KGFullContextAgent = _full.KGFullContextAgent
KGFullContextANIAdapter = _full.KGFullContextANIAdapter
KGFullContextConfig = _full.KGFullContextConfig
BUILT_BEFORE_FIRST_TURN = _full.BUILT_BEFORE_FIRST_TURN
GRAPH_SOURCE = _full.GRAPH_SOURCE
TOOLS = _full.TOOLS
outside_attachments = _full.outside_attachments
outside_block = _full.outside_block


def graph_header(built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The first line of the message that carries the graph, saying when it was `built`."""
    return (f"The knowledge graph of the lab, {built} from the configuration and state of its devices read through "
            "the ANI, in the ontology of the # Ontology section: one JSON object per Device, Interface, Zone, "
            "Ruleset, Route, NATRule, DHCPPool and QoSRule, each with its id, its type and the device it belongs to, "
            "a device's objects right after it.")


#: The first line of the message that carries the graph built before the first turn.
GRAPH_HEADER = graph_header()

#: Said before the graph: the device names the tools take, which are the ids of the Devices.
DEVICES_LEAD = ("Devices, by the name the tools take (the id of each Device, and the device of each of its objects; "
                "an Interface's id is not a device name): ")

#: How a node is named where v2 says "as get_topology_simple lists it": this model has no
#: topology tool, and a Device's id is the device's own name (the label of its PhysicalChassis).
NODE = "One node name: the id of a Device of the graph, which every object of that device names as its device."

#: How a ping's source is named, where v2 says "the node": a Device's id, or a desk as the public
#: validation names it, which the graph does not describe.
SOURCE = ("icmp: the node the pings are sent from, by its name: the id of a Device of the graph, or as the public "
          "validation names the ends of its pings. An Interface's id (device:interface) is not a node name.")


class UpdateObjectArguments(V2UpdateObjectArguments):
    node: str = Field(min_length=1, description=NODE)


class ValidationCheck(V2ValidationCheck):
    source: str | None = Field(default=None, description=SOURCE)


class ExecuteValidationArguments(V2ExecuteValidationArguments):
    checks: list[ValidationCheck] = Field(
        min_length=1, description=V2ExecuteValidationArguments.model_fields["checks"].description)


def simple_graph_message(nodes: list[dict[str, Any]], outside: list[str] = (),
                         built: str = BUILT_BEFORE_FIRST_TURN) -> tuple[str, simple.Simplified]:
    """The message with the whole graph in the simple ontology: what it is and when it was
    `built`, the device names, the lab's nodes the graph does not describe and their declared
    ports (KG_full_context's `outside_attachments`), the objects; and the rewriting itself."""
    rewritten = simple.simplify(nodes)
    names = simple.device_names(rewritten.objects)
    lines = [line for line in (f"{DEVICES_LEAD}{', '.join(names)}." if names else "",
                               outside_block(list(outside))) if line]
    lead = "\n".join(lines) + "\n\n" if lines else ""
    body = json.dumps(rewritten.objects, separators=(",", ":"), ensure_ascii=False)
    return f"{graph_header(built)}\n\n{lead}{body}", rewritten


@dataclass(frozen=True)
class KGSimpleContextConfig(KGFullContextConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SIMPLE_CONTEXT"


class KGSimpleContextANIAdapter(KGFullContextANIAdapter):
    """KG_full_context's adapter, which hands the graph in the simple ontology."""

    def tools(self) -> list[BaseTool]:
        surface = super().tools()
        for item in surface:
            if item.name == "update_object":
                item.args_schema = UpdateObjectArguments
            if item.name == "execute_validation":
                item.args_schema = ExecuteValidationArguments
        return surface

    def graph_directory(self) -> Path:
        episode = re.sub(r"[^A-Za-z0-9._-]+", "_", str(self.task.get("scenario_id") or "episode"))
        return self.artifact_directory / "kg_simple_context" / f"{episode}-{time.strftime('%Y%m%dT%H%M%S')}"

    def graph_message(self) -> str:
        """The message: every object of the lab's graph in the simple ontology, or why there is none."""
        self.first_directory = self.graph_directory()
        nodes, report = self.build_graph(self, self.first_directory, GRAPH_SOURCE)
        outside = _graph.nodes_outside_graph(self.ani)
        # The declared topology, read only for the nodes the graph leaves out: their ports.
        topology = read_on_own_behalf(self, "get_topology", {}, GRAPH_SOURCE) if outside else None
        self.outside = attachments = outside_attachments(topology, outside)
        if nodes is None:
            message, extra = f"{GRAPH_HEADER}\n\nThe knowledge graph could not be built: {report.get('error')}", {}
        else:
            message, rewritten = simple_graph_message(nodes, attachments)
            extra = {"ontology": rewritten.summary()}
        self.knowledge_graph = {**report, **extra, "nodes_outside_graph": attachments, "chars": len(message)}
        return message

    def rebuilt_message(self, nodes: list[dict[str, Any]], built: str) -> tuple[str, dict[str, Any]]:
        """A graph rebuilt after a change, written as the one before the first turn was."""
        message, rewritten = simple_graph_message(nodes, self.outside, built)
        return message, {"ontology": rewritten.summary()}


class KGSimpleContextAgent(KGFullContextAgent):
    identity = "KG_simple_context"
    #: 1.0.0 (2026-11-20): KG_full_context 1.6.0 with the graph in the simple ontology.
    #: 1.1.0 (2026-11-21, Hugo): the prompt has `# Configuration compliance`, as every repair prompt.
    #: 1.2.0 (2026-11-22, Hugo): KG_full_context 1.8.0's devices: a detached ruleset is its firewall's.
    #: 1.3.0 (2026-11-22, Hugo): each of a Device's `vrfs` states its `type`, and an Interface the
    #: `vrf` it is in (the pipeline's `vrfType` and `interfaceInVrf`); the prompt says both.
    version = "1.3.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSimpleContextANIAdapter

    def __init__(
        self,
        config: KGSimpleContextConfig | None = None,
        ani: ContainerLabANI | None = None,
        *,
        model: Any | None = None,
        agent_factory: Any = create_agent,
    ) -> None:
        super().__init__(config or KGSimpleContextConfig.from_env(), ani, model=model, agent_factory=agent_factory)
