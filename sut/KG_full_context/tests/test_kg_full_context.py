"""KG_full_context: the whole knowledge graph as JSON before the first turn, no read tool.
A fake ANI, a scripted model, the real graph of LangChain; the pipeline stood in for."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from sut.KG_full_context.graph_management.generation import build, collect
from sut.common.langchain.v2_tools import TOOLS as V2_TOOLS
from sut.common.langchain.v2_tools import PlainANIAdapter

import sut.KG_full_context as subject
from sut.KG_full_context import agent as agent_module
from sut.KG_full_context import graph
KGFullContextAgent, KGFullContextConfig = subject.KGFullContextAgent, subject.KGFullContextConfig
KGFullContextANIAdapter = agent_module.KGFullContextANIAdapter
GRAPH_HEADER, GRAPH_SOURCE = agent_module.GRAPH_HEADER, agent_module.GRAPH_SOURCE

ROOT = Path(__file__).resolve().parents[3]
PROMPT = ROOT / "sut" / "KG_full_context" / "prompts" / "default.txt"
#: The step-back prompt: full_baseline's, word for word the one of the removed dumb_baseline.
STEP_BACK_PROMPT = ROOT / "sut" / "full_baseline" / "prompts" / "default.txt"
#: What full_baseline 1.3.0 (2026-12-16, Hugo) added to the step-back prompt, and this subject does
#: not have: `# Repairing the network`, and its sentences on `execute_validation` in `# Task` and `# Finish`.
REPAIR_SENTENCES = (
    " A criterion that names no endpoint, such as `lab_connectivity`, does not say which ones fail: "
    "`execute_validation` does.",
    " Check the network again with `execute_validation` after your last write, before you submit.",
)


def step_back_prompt() -> str:
    """The step-back prompt as this subject took it: full_baseline's before its 1.3.0."""
    text = STEP_BACK_PROMPT.read_text(encoding="utf-8")
    text = text[:text.index("# Repairing the network\n")] + text[text.index("# Configuration compliance\n"):]
    for sentence in REPAIR_SENTENCES:
        assert text.count(sentence) == 1
        text = text.replace(sentence, "")
    return text
#: The paragraph the graph subjects' prompt adds to the step-back one, after the management port's.
GRAPH_HOLDS = (
    "The graph holds the network devices (switches, routers, firewalls, the WAN edge) and the servers that "
    "provide the services (web, application, DNS). It holds no user endpoints: the desks, guests and other hosts "
    "that only use the network were not read to build it. A task or a success criterion may still name one; it "
    "is a real node of the network that the graph does not describe, and it appears there only as an entry in "
    "the ARP and MAC tables of the devices that learnt it, such as the switch it is cabled to.\n\n")

TURTLE = """@prefix : <http://example.org/net#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:L3_fw_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ;
    :factKind "configuration" ;
    :boundToL2 :L2_fw_eth1 .

:L3Address_192_0_2_1 a :L3Address, owl:NamedIndividual ;
    rdfs:label "192.0.2.1"@en ;
    :hasIpValue "192.0.2.1" ;
    :ipAttachedTo :L3_fw_eth1 .
"""
NODES = [{"node_id": "L3Address_192_0_2_1", "type": "L3Address", "label": "192.0.2.1",
          "values": {"hasIpValue": ["192.0.2.1"]}, "relations": {"ipAttachedTo": ["L3_fw_eth1"]}},
         {"node_id": "L3_fw_eth1", "type": "L3Interface", "label": "eth1",
          "values": {"factKind": ["configuration"]}, "relations": {"boundToL2": ["L2_fw_eth1"]}}]


class FakeANI:
    """Two VyOS nodes, as `collect_evidence` reads a lab's nodes off the ANI."""

    env = SimpleNamespace(config=SimpleNamespace(nodes={
        name: SimpleNamespace(kind="vyos", container_name=f"clab-test-{name}") for name in ("fw", "srv")}))

    def __init__(self, *, refuse=None, write=None):
        self.refuse = refuse
        #: How a write is answered: its `changes`, each `{"ok": ...}` result, and whether its
        #: outcome is indeterminate; by default one change the device applied.
        self.write = write or {"results": [True], "indeterminate": False}
        self.calls: list[tuple[str, dict]] = []

    def node_roles(self, name):
        return ["firewall"]

    def dispatch(self, operation, arguments, *, task=None):
        self.calls.append((operation, arguments))
        if operation == self.refuse:
            # As the ANI refuses a request before any device sees it: an exception, which
            # the adapter answers with the error alone.
            raise ValueError("refused")
        if operation in ("update_config", "update_object", "rollback_config"):
            changes = [{"target": "fw", "commands": [f"command {n}"], "result": {"ok": ok}}
                       for n, ok in enumerate(self.write["results"])]
            return {"ok": all(change["result"]["ok"] for change in changes), "operation": operation,
                    "transaction_id": "ani_tx_0", "changes": changes, "indeterminate": self.write["indeterminate"]}
        if operation == "prime_learned_tables":
            return {"ok": True, "operation": operation, "gateway_pings": 13, "resolver_queries": 4}
        if operation == "get_running_config":
            return {"ok": True, "operation": operation, "format": "json",
                    "nodes": [{"name": name, "kind": "vyos", "ok": True, "running": {}, "documents": {}}
                              for name in arguments["nodes"]]}
        if operation == "submit_result":
            return {"ok": True, "operation": operation, "submitted": True, **arguments}
        return {"ok": True, "operation": operation, "checks": [{"type": "public_success_criteria", "passed": True}]}


TASK = {"scenario_id": "connectivity.x.m1", "intent": "repair", "execution_budget": {"wall_clock_seconds": 60},
        "success_criteria": {"all_of": []},
        "tools": ["get_topology", "get_state", "get_running_config", "get_object", "update_config", "submit_result"]}


def model_replying(*messages):
    class Model(GenericFakeChatModel):
        calls: int = 0
        seen: list = Field(default_factory=list)

        def bind_tools(self, tools, *, tool_choice=None, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            self.calls += 1
            self.seen.append(messages)
            return super()._generate(messages, *args, **kwargs)

    return Model(messages=iter(messages))


def call(tool, position, /, **args):
    return AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": f"r{position}", "type": "tool_call"}])


SUBMIT = call("submit_result", "end", status="failed", summary="x")


@pytest.fixture
def built(monkeypatch):
    """The graph builder stood in for: what it was asked, and the graph it gives."""
    asked: list = []

    def fake(adapter, directory, source):
        asked.append((directory, source))
        return NODES, {"ok": True, "graph_nodes": len(NODES), "triples": 9, "directory": str(directory)}

    monkeypatch.setattr(KGFullContextANIAdapter, "build_graph", staticmethod(fake))
    return asked


def run(tmp_path, *messages, ani=None):
    ani, model = ani or FakeANI(), model_replying(*messages)
    agent = KGFullContextAgent(KGFullContextConfig(artifact_directory=str(tmp_path)), ani=ani, model=model)
    return json.loads(agent.invoke(json.dumps(TASK))), ani, model


def offered(adapter):
    return {item.name: convert_to_openai_tool(item) for item in adapter.tools()}


# --- what the model reads ---------------------------------------------------------------

def test_the_model_has_no_read_tool(tmp_path):
    adapter = KGFullContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    assert [item.name for item in adapter.tools()] == [name for name in V2_TOOLS if not name.startswith("get_")]
    assert agent_module.TOOLS == ("update_config", "update_object", "execute_validation", "rollback_config",
                                  "submit_result")


def test_every_tool_it_keeps_is_offered_as_v2_offers_it_but_how_a_node_is_named(tmp_path):
    mine = offered(KGFullContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path))
    v2 = offered(PlainANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path))
    node = mine["update_object"]["function"]["parameters"]["properties"]["node"]
    assert node["description"] == agent_module.NODE
    node["description"] = v2["update_object"]["function"]["parameters"]["properties"]["node"]["description"]
    checks = mine["execute_validation"]["function"]["parameters"]["properties"]["checks"]["items"]["properties"]
    assert checks["source"]["description"] == agent_module.SOURCE
    checks["source"]["description"] = (v2["execute_validation"]["function"]["parameters"]["properties"]["checks"]
                                       ["items"]["properties"]["source"]["description"])
    assert mine == {name: schema for name, schema in v2.items() if name in mine}


def test_nothing_the_model_reads_names_a_read_tool(tmp_path):
    texts = [json.dumps(schema) for schema in offered(
        KGFullContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)).values()]
    for text in [*texts, PROMPT.read_text(encoding="utf-8")]:
        assert not re.search(r"\bget_[a-z_]+\b", text), re.search(r"\bget_[a-z_]+\b", text)


def test_the_prompt_is_the_step_back_prompt_with_the_graphs_ontology(tmp_path):
    prompt, step_back = PROMPT.read_text(encoding="utf-8"), step_back_prompt()
    # The ontology the graph subjects' prompts carried (until 2026-11-30, kg_constraint_agentic_ai_v2's).
    ontology = prompt[prompt.index("# Ontology\n"):prompt.index("# Configuration compliance\n")]
    # The compliance rules of every repair prompt (2026-11-21), the step-back prompt's word for word.
    compliance = step_back[step_back.index("# Configuration compliance\n"):step_back.index("# Finish\n")]
    assert prompt.count(compliance) == 1
    # What the graph leaves out of the lab besides the management ports: the user
    # endpoints, which a task or a success criterion may still name.
    assert prompt.count(GRAPH_HOLDS) == 1
    assert prompt.replace(ontology, "").replace(GRAPH_HOLDS, "") == step_back.replace(
        "which `get_topology_simple` does not declare", "which the graph leaves out").replace(
        "the topology declares", "the graph holds")
    agent = KGFullContextAgent(KGFullContextConfig(artifact_directory=str(tmp_path)), ani=FakeANI(), model=object())
    assert agent.system_prompt == prompt.strip()


# --- the graph ------------------------------------------------------------------------

def test_the_turtle_becomes_one_object_per_node(tmp_path):
    (tmp_path / "instances_L3.ttl").write_text(TURTLE, encoding="utf-8")
    nodes, triples = graph.graph_nodes(tmp_path)
    assert nodes == NODES and triples == 10


def test_a_files_ontology_header_is_no_node(tmp_path):
    header = ("@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
              "<http://example.org/instances_L3> a owl:Ontology ; owl:imports <http://example.org/net#> .\n")
    (tmp_path / "instances_L3.ttl").write_text(TURTLE + header, encoding="utf-8")
    nodes, triples = graph.graph_nodes(tmp_path)
    assert nodes == NODES and triples == 12


def test_the_example_is_the_graph_this_subject_builds():
    """examples/campus_small_healthy.json: campus_small at its healthy state, built on a live lab."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    # In the order the model reads it: by node_id, each ruleset followed by its rules in fw_order.
    assert [node["node_id"] for node in example] == [node["node_id"] for node in graph.reading_order(example)]
    assert all(set(node) <= {"node_id", "type", "label", "values", "relations"} for node in example)
    assert not any(node.get("type") == "Ontology" for node in example)
    chassis = sorted(node["label"] for node in example if node.get("type") == "PhysicalChassis")
    assert chassis == ["dns-access-4", "dns-dmz", "firewall", "router-wan", "sftp-dmz", "srv-site",
                       "switch-access-1", "switch-access-2", "wan-edge", "web-dmz"]


def test_the_build_reads_every_graph_node_once_and_stops_before_graphdb(tmp_path, monkeypatch):
    ran: list = []
    monkeypatch.setattr(build, "BUILD_LOCK", tmp_path / ".lock")
    monkeypatch.setattr(collect, "graphable_nodes", lambda ani: ["fw", "srv"])
    monkeypatch.setattr(build, "write_evidence", lambda evidence: sorted(evidence))
    monkeypatch.setattr(build, "snapshot_evidence", lambda destination, nodes: destination.mkdir(parents=True))

    def pipeline(destination, stages_to_run):
        ran.append(tuple(stages_to_run))
        (destination / "instances_L3.ttl").write_text(TURTLE, encoding="utf-8")
        return {stage: 0.1 for stage in stages_to_run}

    monkeypatch.setattr(build, "run_pipeline", pipeline)
    ani = FakeANI()
    adapter = KGFullContextANIAdapter(ani, task=TASK, artifact_directory=tmp_path)
    nodes, report = graph.build_graph(adapter, tmp_path / "graph", GRAPH_SOURCE)
    assert nodes == NODES and ran == [("parse", "kg")]
    # The learned tables primed first, then one read of every graph node (since 1.5.0).
    assert ani.calls == [(agent_module.PRIME_OPERATION, {}),
                         ("get_running_config", {"nodes": ["fw", "srv"], "format": "json"})]
    assert [(row["operation"], row["source"]) for row in adapter.trace.operations] == [
        (agent_module.PRIME_OPERATION, GRAPH_SOURCE), ("get_running_config", GRAPH_SOURCE)]
    assert report["ok"] is True and report["nodes_collected"] == ["fw", "srv"] and report["graph_nodes"] == 2


def test_a_failed_collection_builds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(collect, "graphable_nodes", lambda ani: ["fw"])
    monkeypatch.setattr(build, "run_pipeline", lambda *args, **kwargs: pytest.fail("the pipeline ran"))
    adapter = KGFullContextANIAdapter(FakeANI(refuse="get_running_config"), task=TASK, artifact_directory=tmp_path)
    nodes, report = graph.build_graph(adapter, tmp_path / "graph", GRAPH_SOURCE)
    assert nodes is None and report["ok"] is False and "refused" in report["error"]


def test_the_pipeline_stops_at_the_turtle():
    assert build.PIPELINE_STAGES == graph.GRAPH_STAGES == ("parse", "kg")


# --- the episode ------------------------------------------------------------------------

def test_the_model_gets_the_whole_graph_before_its_first_turn(tmp_path, built):
    report, ani, model = run(tmp_path, SUBMIT)
    task, message = [m.content for m in model.seen[0] if m.type == "human"]
    # The declared tools this subject offers: none of the judge's reads.
    assert json.loads(task)["tools"] == ["update_config", "submit_result"]
    # As the model reads them: `id` for node_id; no node here belongs to a device of the graph.
    shown = [{"id": node["node_id"], **{key: value for key, value in node.items() if key != "node_id"}} for node in NODES]
    assert message == f"{GRAPH_HEADER}\n\n" + json.dumps(shown, separators=(",", ":"))
    directory, source = built[0]
    assert source == GRAPH_SOURCE and directory.parent == tmp_path / "kg_full_context"
    assert directory.name.startswith("connectivity.x.m1-")
    record = report["execution"]["knowledge_graph_before_first_turn"]
    assert record["ok"] is True and record["graph_nodes"] == 2 and record["chars"] == len(message)
    assert report["sut_identity"] == "KG_full_context" and model.calls == 1


def test_the_device_names_the_tools_take_come_before_the_graph(tmp_path, monkeypatch):
    """gpt-4o-mini wrote to `OS_VyOS_firewall` (a VirtualMachine node_id) in reports/manual seed113755981."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    monkeypatch.setattr(KGFullContextANIAdapter, "build_graph", staticmethod(
        lambda adapter, directory, source: (example, {"ok": True, "graph_nodes": len(example)})))
    report, _ani, model = run(tmp_path, SUBMIT)
    message = [m.content for m in model.seen[0] if m.type == "human"][1]
    header, devices, body = message.split("\n\n", 2)
    assert header == GRAPH_HEADER
    assert devices == (agent_module.DEVICES_LEAD + "dns-access-4, dns-dmz, firewall, router-wan, sftp-dmz, srv-site, "
                       "switch-access-1, switch-access-2, wan-edge, web-dmz.")
    assert [node["id"] for node in json.loads(body)] == [node["node_id"] for node in example]


def test_every_node_of_a_device_names_its_device_and_no_node_carries_a_node_id():
    """gpt-4o-mini put node_ids in `node` (OS_VyOS_firewall, L3_firewall_eth2_140) in three episodes."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    shown = graph.presented(example, graph.DeviceGraph(example).owners())
    by_id = {node["id"]: node for node in shown}
    assert not any("node_id" in node for node in shown)
    assert {by_id[node_id]["device"] for node_id in (
        "PhysicalChassis_firewall", "OS_VyOS_firewall", "L3_firewall_eth2_140", "L2_firewall_eth2")} == {"firewall"}
    assert by_id["L3_web-dmz_eth1"]["device"] == "web-dmz"
    # A value devices share has no device.
    assert "device" not in by_id["VLANid_100"] and "device" not in by_id["Subnet_10_0_0_0_24"]
    devices = {node["device"] for node in shown if "device" in node}
    assert devices == set(agent_module.device_names(example))
    # Every node of no shared class names its device: on campus_small, 254 of the 367.
    owned = [node for node in example if not graph.node_types(node) & graph.SHARED_TYPES]
    assert all("device" in by_id[node["node_id"]] for node in owned) and len(owned) == 254


def test_a_read_the_model_asks_for_is_refused_before_the_ani(tmp_path, built):
    report, ani, model = run(tmp_path, call("get_running_config", 0, nodes=["fw"]), SUBMIT)
    assert [operation for operation, _arguments in ani.calls] == ["submit_result"]
    refused = [row for row in report["ani_operations"] if row["operation"] == "get_running_config"]
    assert refused[0]["dispatched"] is False and "not a valid tool" in refused[0]["error"]
    assert report["execution"]["reads"] == 0 and model.calls == 2


def test_a_graph_that_could_not_be_built_is_said_and_the_episode_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(KGFullContextANIAdapter, "build_graph",
                        staticmethod(lambda adapter, directory, source: (None, {"ok": False, "error": "stage kg failed"})))
    report, _ani, model = run(tmp_path, SUBMIT)
    message = [m.content for m in model.seen[0] if m.type == "human"][1]
    assert message == f"{GRAPH_HEADER}\n\nThe knowledge graph could not be built: stage kg failed"
    assert report["execution"]["knowledge_graph_before_first_turn"]["ok"] is False


def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("KG_FULL_CONTEXT_MAX_CONTEXT_CHARS", "2048")
    monkeypatch.setenv("LANGCHAIN_AGENT_V2_MAX_CONTEXT_CHARS", "4096")
    assert KGFullContextConfig.from_env().max_context_chars == 2048


def test_a_relative_destination_is_resolved_before_the_stages_run(tmp_path, monkeypatch):
    """The web UI hands a relative --artifact-directory; the stages run in KG_ROOT. On
    2026-11-17 the Turtle went there and the model got an empty graph, built "ok"."""
    seen: list = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(build, "BUILD_LOCK", tmp_path / ".lock")
    monkeypatch.setattr(collect, "graphable_nodes", lambda ani: ["fw"])
    monkeypatch.setattr(build, "write_evidence", lambda evidence: sorted(evidence))
    monkeypatch.setattr(build, "snapshot_evidence", lambda destination, nodes: destination.mkdir(parents=True))

    def pipeline(destination, stages_to_run):
        seen.append(destination)
        (destination / "instances_L3.ttl").write_text(TURTLE, encoding="utf-8")
        return {stage: 0.1 for stage in stages_to_run}

    monkeypatch.setattr(build, "run_pipeline", pipeline)
    adapter = KGFullContextANIAdapter(FakeANI(), task=TASK, artifact_directory=Path("artifacts"))
    nodes, report = graph.build_graph(adapter, Path("artifacts") / "graph", GRAPH_SOURCE)
    assert seen == [tmp_path / "artifacts" / "graph"] and nodes == NODES and report["ok"] is True


def test_the_pipeline_is_told_an_absolute_output_directory(tmp_path, monkeypatch):
    told: list = []
    monkeypatch.chdir(tmp_path)

    def run(arguments, **kwargs):
        told.append(kwargs["env"]["KG_OUTPUT_DIR"])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(build.subprocess, "run", run)
    build.run_pipeline(Path("relative") / "graph", stages_to_run=("kg",))
    assert told == [str(tmp_path / "relative" / "graph")]


def test_a_build_that_left_no_node_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "BUILD_LOCK", tmp_path / ".lock")
    monkeypatch.setattr(collect, "graphable_nodes", lambda ani: ["fw"])
    monkeypatch.setattr(build, "write_evidence", lambda evidence: sorted(evidence))
    monkeypatch.setattr(build, "snapshot_evidence", lambda destination, nodes: destination.mkdir(parents=True))
    monkeypatch.setattr(build, "run_pipeline", lambda destination, stages_to_run: {"parse": 0.1, "kg": 0.1})
    adapter = KGFullContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    nodes, report = graph.build_graph(adapter, tmp_path / "graph", GRAPH_SOURCE)
    assert nodes is None and report["ok"] is False and "no Turtle node" in report["error"]


class LabWithDesks(FakeANI):
    """FakeANI's two firewalls, a server the graph describes, two desks it does not, and the
    declared topology a subject with get_topology_simple would read."""

    ROLES = {"fw": ["firewall"], "srv": ["firewall"], "web1": ["server", "dmz_server"],
             "user1": ["client", "employee"], "guest1": ["client", "guest"]}
    env = SimpleNamespace(config=SimpleNamespace(nodes={
        **FakeANI.env.config.nodes,
        **{name: SimpleNamespace(kind="linux", container_name=f"clab-test-{name}")
           for name in ("web1", "user1", "guest1")}}))
    TOPOLOGY = {"ok": True, "operation": "get_topology", "nodes": [
        {"name": "fw", "kind": "vyos", "interfaces": [{"name": "eth1", "segment": "users"},
                                                      {"name": "eth2", "segment": "guests"},
                                                      {"name": "eth3", "segment": "dmz"}]},
        {"name": "srv", "kind": "vyos", "interfaces": []},
        {"name": "web1", "kind": "linux", "interfaces": [{"name": "eth1", "segment": "dmz"}]},
        {"name": "user1", "kind": "linux", "interfaces": [{"name": "eth1", "segment": "users"}]},
        {"name": "guest1", "kind": "linux", "interfaces": []},
    ], "segments": []}

    def node_roles(self, name):
        return self.ROLES[name]

    def dispatch(self, operation, arguments, *, task=None):
        if operation == "get_topology":
            self.calls.append((operation, arguments))
            return self.TOPOLOGY
        return super().dispatch(operation, arguments, task=task)


def test_the_nodes_the_graph_does_not_describe_come_with_their_declared_ports(tmp_path, monkeypatch):
    """The model has no topology tool, while a subject with get_topology_simple reads which ports a
    desk sits beside: its links are said for the nodes the graph leaves out, and only for them."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    monkeypatch.setattr(KGFullContextANIAdapter, "build_graph", staticmethod(
        lambda adapter, directory, source: (example, {"ok": True, "graph_nodes": len(example)})))
    assert graph.nodes_outside_graph(LabWithDesks()) == ["guest1", "user1"]
    assert graph.nodes_outside_graph(FakeANI()) == [] and graph.nodes_outside_graph(object()) == []

    report, ani, model = run(tmp_path, SUBMIT, ani=LabWithDesks())
    message = [m.content for m in model.seen[0] if m.type == "human"][1]
    header, lead, body = message.split("\n\n", 2)
    devices, *outside = lead.split("\n")
    assert header == GRAPH_HEADER and devices.startswith(agent_module.DEVICES_LEAD)
    # web1 is a server, in the graph: its link to fw is not repeated.
    assert outside == [agent_module.OUTSIDE_LEAD, "- guest1: no port declared", "- user1 eth1 | fw eth1"]
    assert [node["id"] for node in json.loads(body)] == [node["node_id"] for node in example]
    assert report["execution"]["knowledge_graph_before_first_turn"]["nodes_outside_graph"] == [
        "guest1: no port declared", "user1 eth1 | fw eth1"]
    # One read of the topology, filed as the subject's own before the first turn, not the model's.
    rows = [row for row in report["ani_operations"] if row["operation"] == "get_topology"]
    assert len(rows) == 1 and rows[0]["source"] == GRAPH_SOURCE
    assert report["execution"]["reads"] == 0


def test_a_lab_with_no_node_outside_the_graph_reads_no_topology(tmp_path, built):
    _report, ani, _model = run(tmp_path, SUBMIT)
    assert "get_topology" not in [operation for operation, _arguments in ani.calls]


def test_a_topology_that_could_not_be_read_is_said_for_each_node():
    lines = agent_module.outside_attachments({"ok": False, "error": "refused"}, ["user1", "guest1"])
    assert lines == ["guest1: the declared topology could not be read (refused)",
                     "user1: the declared topology could not be read (refused)"]


# --- the graph after a change -----------------------------------------------------------

#: The graph after the model's write: the firewall's interface is down.
CHANGED = [NODES[0], {**NODES[1], "values": {"factKind": ["configuration"], "interfaceAdminStatus": ["down"]}}]
WRITE = {"node": "fw", "kind": "interface", "name": "eth1", "set": {"admin_state": "disable"}}
VALIDATE = {"checks": [{"type": "public_success_criteria"}]}


@pytest.fixture
def builds(monkeypatch):
    """The graph builder stood in for: the graph before the first turn, then `CHANGED` for every
    build after it, or the failure `builds.fail` names."""
    asked: list = []
    state = SimpleNamespace(asked=asked, fail=None)

    def fake(adapter, directory, source):
        asked.append((directory, source))
        if len(asked) > 1 and state.fail:
            return None, {"ok": False, "error": state.fail, "directory": str(directory)}
        nodes = NODES if len(asked) == 1 else CHANGED
        return nodes, {"ok": True, "graph_nodes": len(nodes), "triples": 9, "cables": 0, "directory": str(directory)}

    monkeypatch.setattr(KGFullContextANIAdapter, "build_graph", staticmethod(fake))
    return state


def shown(nodes, built=agent_module.BUILT_BEFORE_FIRST_TURN):
    return agent_module.whole_graph_message(nodes, [], built)


def sent(model, turn):
    """What the model was sent at that call, but the system prompt: (type, content) pairs."""
    return [(m.type, m.content) for m in model.seen[turn] if m.type != "system"]


def test_a_change_to_the_network_hands_the_rebuilt_graph_after_the_writes_answer(tmp_path, builds):
    report, ani, model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT)
    # The builds are a stand-in here: their priming and reads are `graph.build_graph`'s, below.
    assert [operation for operation, _arguments in ani.calls] == ["update_object", "submit_result"]
    rebuilt = agent_module.rebuilt_after(["update_object"])
    assert sent(model, 0)[1] == ("human", shown(NODES))
    assert [kind for kind, _content in sent(model, 1)] == ["human", "human", "ai", "tool", "human"]
    # The graph before the change is no longer shown, and the rebuilt graph follows the write's answer.
    assert sent(model, 1)[1] == ("human", agent_module.superseded(agent_module.BUILT_BEFORE_FIRST_TURN,
                                                                  ["update_object"]))
    assert sent(model, 1)[4] == ("human", shown(CHANGED, rebuilt))
    assert sent(model, 1)[4][1].startswith(agent_module.graph_header(rebuilt))
    assert agent_module.graph_header(agent_module.BUILT_BEFORE_FIRST_TURN) == GRAPH_HEADER
    (first, source), (again, rebuild_source) = builds.asked
    assert (source, rebuild_source) == (GRAPH_SOURCE, agent_module.REBUILD_SOURCE)
    assert again == first.with_name(f"{first.name}.after_change_1")
    write = next(index for index, row in enumerate(report["ani_operations"]) if row["operation"] == "update_object")
    [record] = report["execution"]["knowledge_graph_after_changes"]
    assert record["after"] == [{"operation": "update_object", "index": write}]
    assert record["ok"] is True and record["graph_nodes"] == 2 and record["chars"] == len(sent(model, 1)[4][1])
    assert report["execution"]["mutations"] == 1 and report["execution"]["reads"] == 0


def test_a_second_change_replaces_the_rebuilt_graph_too(tmp_path, builds):
    change = {"changes": [{"target": "fw", "commands": ["set interfaces ethernet eth1 disable"]}]}
    report, _ani, model = run(tmp_path, call("update_object", 0, **WRITE), call("update_config", 1, **change), SUBMIT)
    after_object = agent_module.rebuilt_after(["update_object"])
    messages = sent(model, 2)
    assert [kind for kind, _content in messages] == ["human", "human", "ai", "tool", "human", "ai", "tool", "human"]
    assert messages[1][1] == agent_module.superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["update_object"])
    assert messages[4][1] == agent_module.superseded(after_object, ["update_config"])
    assert messages[7][1] == shown(CHANGED, agent_module.rebuilt_after(["update_config"]))
    first = builds.asked[0][0]
    assert [directory for directory, _source in builds.asked[1:]] == [
        first.with_name(f"{first.name}.after_change_{n}") for n in (1, 2)]
    assert [[change["operation"] for change in record["after"]]
            for record in report["execution"]["knowledge_graph_after_changes"]] == [["update_object"], ["update_config"]]


def test_writes_before_one_model_call_give_one_rebuild(tmp_path, builds):
    both = AIMessage(content="", tool_calls=[
        {"name": "update_object", "args": WRITE, "id": "w1", "type": "tool_call"},
        {"name": "update_object", "args": {**WRITE, "name": "eth2"}, "id": "w2", "type": "tool_call"}])
    report, _ani, model = run(tmp_path, both, SUBMIT)
    assert len(builds.asked) == 2
    [record] = report["execution"]["knowledge_graph_after_changes"]
    assert [change["operation"] for change in record["after"]] == ["update_object", "update_object"]
    assert sent(model, 1)[-1][1].startswith(agent_module.graph_header(agent_module.rebuilt_after(["update_object"])))


def test_what_changes_nothing_rebuilds_nothing(tmp_path, builds):
    """A validation, a read refused before any tool ran, and a write whose arguments the tool's
    model refused: nothing reached a device's configuration."""
    refused_write = call("update_object", 2, node="fw", kind="nonsense", name="eth1", set={"x": 1})
    report, _ani, model = run(tmp_path, call("execute_validation", 0, **VALIDATE),
                              call("get_running_config", 1, nodes=["fw"]), refused_write, SUBMIT)
    assert len(builds.asked) == 1 and report["execution"]["knowledge_graph_after_changes"] == []
    assert [content for kind, content in sent(model, 3) if kind == "human"][1] == shown(NODES)


@pytest.mark.parametrize("ani", [
    FakeANI(refuse="update_object"),                                   # refused before any device
    FakeANI(write={"results": [False], "indeterminate": False}),        # the commit failed whole
    FakeANI(write={"results": [], "indeterminate": False}),             # nothing to do
], ids=["refused", "commit_failed", "noop"])
def test_a_write_that_applied_nothing_rebuilds_nothing(tmp_path, builds, ani):
    """campaign-test-3-20261119T101006Z: 3 of 11 rebuilds (about 90 s) followed such a write."""
    report, _ani, model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT, ani=ani)
    assert len(builds.asked) == 1 and report["execution"]["knowledge_graph_after_changes"] == []
    write = next(index for index, row in enumerate(report["ani_operations"]) if row["operation"] == "update_object")
    assert report["execution"]["knowledge_graph_writes_not_applied"] == [{"operation": "update_object", "index": write}]
    # The graph before stays, whole: it still describes the network.
    assert [content for kind, content in sent(model, 1) if kind == "human"][1] == shown(NODES)


@pytest.mark.parametrize("ani", [
    FakeANI(write={"results": [True, False], "indeterminate": False}),  # the first change applied, the second failed
    FakeANI(write={"results": [False], "indeterminate": True}),         # the device may have committed
], ids=["partial", "indeterminate"])
def test_a_write_that_applied_a_change_or_may_have_rebuilds_the_graph(tmp_path, builds, ani):
    report, _ani, _model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT, ani=ani)
    assert len(builds.asked) == 2 and len(report["execution"]["knowledge_graph_after_changes"]) == 1
    assert report["execution"]["knowledge_graph_writes_not_applied"] == []


def test_only_the_writes_that_applied_a_change_are_named_after_a_rebuild(tmp_path, builds):
    """A refused write and an applied one before the same model call: one rebuild, after the applied one."""
    refused = {**WRITE, "name": "eth9"}

    class OneRefused(FakeANI):
        def dispatch(self, operation, arguments, *, task=None):
            if operation == "update_object" and arguments.get("name") == "eth9":
                self.calls.append((operation, arguments))
                raise ValueError("update_object: no such interface")
            return super().dispatch(operation, arguments, task=task)

    both = AIMessage(content="", tool_calls=[
        {"name": "update_object", "args": refused, "id": "w1", "type": "tool_call"},
        {"name": "update_object", "args": WRITE, "id": "w2", "type": "tool_call"}])
    report, _ani, _model = run(tmp_path, both, SUBMIT, ani=OneRefused())
    [record] = report["execution"]["knowledge_graph_after_changes"]
    rows = [index for index, row in enumerate(report["ani_operations"]) if row["operation"] == "update_object"]
    assert record["after"] == [{"operation": "update_object", "index": rows[1]}]
    assert report["execution"]["knowledge_graph_writes_not_applied"] == [{"operation": "update_object", "index": rows[0]}]


def test_a_write_sent_with_the_submission_rebuilds_nothing(tmp_path, builds):
    both = AIMessage(content="", tool_calls=[
        {"name": "update_object", "args": WRITE, "id": "w1", "type": "tool_call"},
        {"name": "submit_result", "args": {"status": "completed", "summary": "x"}, "id": "end", "type": "tool_call"}])
    report, _ani, model = run(tmp_path, both)
    assert len(builds.asked) == 1 and model.calls == 1
    assert report["execution"]["knowledge_graph_after_changes"] == []


def test_a_graph_that_could_not_be_rebuilt_is_said_and_the_one_before_stays(tmp_path, builds):
    builds.fail = "stage kg failed"
    report, _ani, model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT)
    messages = sent(model, 1)
    assert messages[1] == ("human", shown(NODES))
    assert messages[-1] == ("human", agent_module.not_rebuilt(["update_object"], "stage kg failed"))
    [record] = report["execution"]["knowledge_graph_after_changes"]
    assert record["ok"] is False and record["error"] == "stage kg failed"


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    """The real `graph.build_graph`, its pipeline stood in for by one Turtle file."""
    monkeypatch.setattr(build, "BUILD_LOCK", tmp_path / ".lock")
    monkeypatch.setattr(collect, "graphable_nodes", lambda ani: ["fw", "srv"])
    monkeypatch.setattr(build, "write_evidence", lambda evidence: sorted(evidence))
    monkeypatch.setattr(build, "snapshot_evidence", lambda destination, nodes: destination.mkdir(parents=True))

    def stages(destination, stages_to_run):
        (destination / "instances_L3.ttl").write_text(TURTLE, encoding="utf-8")
        return {stage: 0.1 for stage in stages_to_run}

    monkeypatch.setattr(build, "run_pipeline", stages)


def test_the_rebuild_reads_the_devices_again_as_the_subjects_own_read(tmp_path, pipeline):
    report, ani, _model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT)
    # Every build primes the learned tables before it reads the devices (since 1.5.0).
    prime = agent_module.PRIME_OPERATION
    assert [operation for operation, _arguments in ani.calls] == [
        prime, "get_running_config", "update_object", prime, "get_running_config", "submit_result"]
    assert [(row["operation"], row.get("source"), row["category"]) for row in report["ani_operations"]] == [
        (prime, GRAPH_SOURCE, "priming"), ("get_running_config", GRAPH_SOURCE, "read"),
        ("update_object", None, "mutation"),
        (prime, agent_module.REBUILD_SOURCE, "priming"), ("get_running_config", agent_module.REBUILD_SOURCE, "read"),
        ("submit_result", None, "submission")]
    for record in (report["execution"]["knowledge_graph_before_first_turn"],
                   report["execution"]["knowledge_graph_after_changes"][0]):
        assert {key: value for key, value in record["priming"].items() if key != "seconds"} == {
            "ok": True, "gateway_pings": 13, "resolver_queries": 4}
    assert report["execution"]["reads"] == 0 and report["execution"]["tool_call_count"] == 2
    directory = Path(report["execution"]["knowledge_graph_after_changes"][0]["directory"])
    assert directory.name.endswith(".after_change_1") and (directory / "instances_L3.ttl").exists()


def test_a_priming_that_failed_is_recorded_and_the_graph_is_built_anyway(tmp_path, pipeline):
    """From the tables as they are: a graph with fewer cables beats no graph."""
    report, _ani, _model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT,
                               ani=FakeANI(refuse=agent_module.PRIME_OPERATION))
    for record in (report["execution"]["knowledge_graph_before_first_turn"],
                   report["execution"]["knowledge_graph_after_changes"][0]):
        assert record["ok"] is True and record["priming"]["ok"] is False
        assert "refused" in record["priming"]["error"]
    rows = [row for row in report["ani_operations"] if row["operation"] == agent_module.PRIME_OPERATION]
    assert [(row["ok"], row["source"]) for row in rows] == [
        (False, GRAPH_SOURCE), (False, agent_module.REBUILD_SOURCE)]
    # The subject's own: no failed operation of the model's.
    assert report["execution"]["failed_operations"] == 0


def test_each_build_counts_its_cables():
    """campus_small's healthy graph, primed: all 8 cables."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    assert graph.cable_count(example) == 8


# --- the order the model reads the graph in ---------------------------------------------

def rule(ruleset, order, **extra):
    return {"node_id": f"FWRule_fw_{ruleset}_{order}", "type": "FirewallRule",
            "values": {"fw_action": ["accept"], "fw_order": [str(order)]},
            "relations": {"ruleInRuleset": [f"FWRuleset_fw_{ruleset}"]}, **extra}


def test_each_ruleset_is_followed_by_its_rules_in_fw_order():
    """As the configuration lists them: under the ruleset, in the order the firewall applies them,
    which the names give only while the numbers have as many digits (`_100` before `_20`)."""
    nodes = [rule("A", 100), rule("A", 20), rule("A", 5), rule("B", 10), rule("B", 1),
             {"node_id": "FWRuleset_fw_A", "type": "FirewallRuleset"},
             {"node_id": "FWRuleset_fw_B", "type": "FirewallRuleset"},
             {"node_id": "AddressObject_any", "type": "AddressObject"},
             {"node_id": "ZonePairPolicy_fw_X", "type": "ZonePairPolicy"}]
    assert [node["node_id"] for node in graph.reading_order(nodes)] == [
        "AddressObject_any",
        "FWRuleset_fw_A", "FWRule_fw_A_5", "FWRule_fw_A_20", "FWRule_fw_A_100",
        "FWRuleset_fw_B", "FWRule_fw_B_1", "FWRule_fw_B_10",
        "ZonePairPolicy_fw_X"]


def test_a_rule_with_no_ruleset_in_the_graph_keeps_its_place_by_node_id():
    lost = {"node_id": "FWRule_fw_Z_1", "type": "FirewallRule", "values": {"fw_order": ["1"]},
            "relations": {"ruleInRuleset": ["FWRuleset_fw_Z"]}}
    odd = {**rule("A", 1), "node_id": "FWRule_fw_A_x", "values": {"fw_order": ["first"]}}
    nodes = [lost, odd, rule("A", 7), {"node_id": "FWRuleset_fw_A", "type": "FirewallRuleset"}]
    # A rule whose order is not a number comes after the others of its ruleset.
    assert [node["node_id"] for node in graph.reading_order(nodes)] == [
        "FWRule_fw_Z_1", "FWRuleset_fw_A", "FWRule_fw_A_7", "FWRule_fw_A_x"]


def test_the_graph_is_read_with_every_ruleset_followed_by_its_rules(tmp_path):
    """campus_small, healthy: every rule right after its ruleset, in fw_order, and no node lost."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    ids = [node["node_id"] for node in example]
    rules = [node for node in example if "FirewallRule" in graph.node_types(node)]
    assert len(rules) == 38 and len(set(ids)) == len(ids) == 367
    for ruleset in {node["relations"]["ruleInRuleset"][0] for node in rules}:
        own = [node for node in rules if node["relations"]["ruleInRuleset"] == [ruleset]]
        start = ids.index(ruleset) + 1
        assert ids[start:start + len(own)] == [node["node_id"] for node in sorted(
            own, key=lambda node: int(node["values"]["fw_order"][0]))], ruleset
    # graph_nodes hands them over in that order.
    (tmp_path / "instances_L4.ttl").write_text("""@prefix : <http://example.org/net#> .
:FWRule_fw_A_100 a :FirewallRule ; :fw_order 100 ; :ruleInRuleset :FWRuleset_fw_A .
:FWRule_fw_A_20 a :FirewallRule ; :fw_order 20 ; :ruleInRuleset :FWRuleset_fw_A .
:FWRuleset_fw_A a :FirewallRuleset .
""", encoding="utf-8")
    nodes, _triples = graph.graph_nodes(tmp_path)
    assert [node["node_id"] for node in nodes] == ["FWRuleset_fw_A", "FWRule_fw_A_20", "FWRule_fw_A_100"]


def mlag_pair():
    """Two EOS switches of an MLAG pair, as the pipeline writes them: each machine `links` the
    domain, and each switch's port channel is `interfaceTaggedWithMlag` the same MLAG id."""
    nodes = [{"node_id": "MLAGDomain_D", "type": "MLAGDomain", "label": "D"},
             {"node_id": "MlagId_D_1", "type": "MlagId", "label": "1",
              "relations": {"mlagBelongsToDomain": ["MLAGDomain_D"]}}]
    for name in ("agg1", "agg2"):
        nodes += [
            {"node_id": f"PhysicalChassis_{name}", "type": "PhysicalChassis", "label": name},
            {"node_id": f"OS_EOS_{name}", "type": "VirtualMachine", "label": f"{name}_EOS",
             "relations": {"hostedOn": [f"PhysicalChassis_{name}"], "links": ["MLAGDomain_D"]}},
            {"node_id": f"L1_{name}_Ethernet1", "type": "L1Interface", "label": "Ethernet1",
             "relations": {"belongsTo": [f"PhysicalChassis_{name}"]}},
            {"node_id": f"L2_{name}_Port-Channel1", "type": "L2Interface", "label": "Port-Channel1",
             "relations": {"l2ManagedBy": [f"OS_EOS_{name}"], "logicallyBoundTo": [f"L1_{name}_Ethernet1"],
                           "interfaceTaggedWithMlag": ["MlagId_D_1"]}}]
    return nodes


def test_each_switch_of_an_mlag_pair_keeps_its_own_port_channels():
    """Since 1.6.0: the domain and its ids are shared values, which no walk goes through. Before, on
    a campus_large graph, 50 interface nodes of switch-aggregate-1 and -2 named no device."""
    devices = graph.DeviceGraph(mlag_pair())
    owners = devices.owners()
    assert owners["L2_agg1_Port-Channel1"] == "agg1" and owners["L2_agg2_Port-Channel1"] == "agg2"
    assert owners["L1_agg2_Ethernet1"] == "agg2"
    # The domain and its id are kept where a switch points at them, and belong to neither.
    assert devices.nodes_of("agg1") == {"PhysicalChassis_agg1", "OS_EOS_agg1", "L1_agg1_Ethernet1",
                                        "L2_agg1_Port-Channel1", "MLAGDomain_D", "MlagId_D_1"}
    assert "MLAGDomain_D" not in owners and "MlagId_D_1" not in owners
    shown = {node["id"]: node for node in graph.presented(mlag_pair(), owners)}
    assert shown["L2_agg2_Port-Channel1"]["device"] == "agg2"


def detached_trust_site():
    """campus_small, healthy, with ruleset TRUST-SITE detached from its zone pair, as
    zone_policy_enforcement leaves it: only its rules still point at it."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    return [node for node in example if node["node_id"] != "ZonePairPolicy_firewall_TRUST_SITE"]


def test_a_detached_ruleset_and_its_rules_belong_to_the_firewall_their_name_names():
    """Since 1.8.0: no relation ties a detached ruleset to its firewall, and in complete_simple_kg
    (2026-11-21) it and its three rules named no device; KG_subgraph_context left them out."""
    nodes = detached_trust_site()
    devices = graph.DeviceGraph(nodes)
    owners = devices.owners()
    rules = [node["node_id"] for node in nodes
             if node.get("relations", {}).get("ruleInRuleset") == ["FWRuleset_firewall_TRUST-SITE"]]
    assert len(rules) == 3
    for node_id in ["FWRuleset_firewall_TRUST-SITE", *rules]:
        assert owners[node_id] == "firewall", node_id
        assert node_id in devices.nodes_of("firewall")
    assert devices.adopted == {"firewall": {"FWRuleset_firewall_TRUST-SITE", *rules}}
    # What it points at is still a shared value, nobody's.
    assert "AddressObject_firewall_CORP" not in owners
    # Every node of no shared class names a device, as in the healthy graph.
    assert not [node["node_id"] for node in nodes
                if node["node_id"] not in owners and not graph.node_types(node) & graph.SHARED_TYPES]


def test_a_node_no_device_reaches_goes_only_to_the_one_device_its_name_names():
    chassis = [{"node_id": f"PhysicalChassis_{name}", "type": "PhysicalChassis", "label": name}
               for name in ("leaf1", "leaf10", "spine")]
    orphans = [{"node_id": "FWRuleset_leaf10_A", "type": "FirewallRuleset"},
               {"node_id": "Link_leaf1_spine", "type": "Link"},
               {"node_id": "FWRuleset_leaf2_B", "type": "FirewallRuleset"},
               {"node_id": "Subnet_leaf1_10.0.0.0", "type": "Subnet"}]
    owners = graph.DeviceGraph(chassis + orphans).owners()
    # Exact segments: leaf10's ruleset is not leaf1's.
    assert owners["FWRuleset_leaf10_A"] == "leaf10"
    # Two devices named, or none of the graph's: no device.
    assert "Link_leaf1_spine" not in owners and "FWRuleset_leaf2_B" not in owners
    # A shared value stays nobody's.
    assert "Subnet_leaf1_10.0.0.0" not in owners
