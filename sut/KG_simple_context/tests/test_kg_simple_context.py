"""KG_simple_context: KG_full_context with the knowledge graph in a smaller ontology.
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

from sut.common.langchain.v2_tools import PlainANIAdapter

import sut.KG_simple_context as subject
from sut.KG_simple_context import agent as agent_module
from sut.KG_simple_context import simple
from sut.KG_full_context import agent as full_agent
KGSimpleContextAgent, KGSimpleContextConfig = subject.KGSimpleContextAgent, subject.KGSimpleContextConfig
KGSimpleContextANIAdapter = agent_module.KGSimpleContextANIAdapter
GRAPH_HEADER, GRAPH_SOURCE = agent_module.GRAPH_HEADER, agent_module.GRAPH_SOURCE

ROOT = Path(__file__).resolve().parents[3]
PROMPT = ROOT / "sut" / "KG_simple_context" / "prompts" / "default.txt"
FULL_PROMPT = ROOT / "sut" / "KG_full_context" / "prompts" / "default.txt"
FULL_EXAMPLE = ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json"
EXAMPLE = ROOT / "sut" / "KG_simple_context" / "examples" / "campus_small_healthy.json"


def full_example() -> list[dict]:
    return json.loads(FULL_EXAMPLE.read_text(encoding="utf-8"))


def by_id(objects):
    return {obj["id"]: obj for obj in objects}


def node(node_id, kind, label=None, values=None, relations=None):
    item = {"node_id": node_id, "type": kind}
    if label is not None:
        item["label"] = label
    if values:
        item["values"] = {key: list(value) for key, value in values.items()}
    if relations:
        item["relations"] = {key: list(value) for key, value in relations.items()}
    return item


def device(name, os_name="VyOS"):
    """A device's chassis and virtual machine, as the pipeline writes them."""
    return [node(f"PhysicalChassis_{name}", "PhysicalChassis", name),
            node(f"OS_{os_name}_{name}", "VirtualMachine", f"{name}_{os_name}",
                 relations={"hostedOn": [f"PhysicalChassis_{name}"]})]


def port(device_name, name, *, l1=None, l2=None, l3=None, vm=None):
    """An interface name of a device at each layer it is given, each layer's values and relations."""
    vm = vm or f"OS_VyOS_{device_name}"
    local = name.replace("/", "_").replace(".", "_")
    nodes = []
    if l1 is not None:
        nodes.append(node(f"L1_{device_name}_{local}", "L1Interface", name, l1.get("values"),
                          {"belongsTo": [f"PhysicalChassis_{device_name}"], **l1.get("relations", {})}))
    if l2 is not None:
        nodes.append(node(f"L2_{device_name}_{local}", "L2Interface", name, l2.get("values"),
                          {"l2ManagedBy": [vm], **l2.get("relations", {})}))
    if l3 is not None:
        nodes.append(node(f"L3_{device_name}_{local}", "L3Interface", name, l3.get("values"),
                          {"l3ManagedBy": [vm], **l3.get("relations", {})}))
    return nodes


# --- the ontology ---------------------------------------------------------------------------

def test_the_example_is_the_full_contexts_example_in_the_simple_ontology():
    """examples/campus_small_healthy.json: KG_full_context's example, rewritten."""
    assert json.loads(EXAMPLE.read_text(encoding="utf-8")) == simple.simplify(full_example()).objects


def test_campus_small_is_92_objects_of_8_classes_and_nothing_is_lost():
    rewritten = simple.simplify(full_example())
    kinds = {str(obj["type"]) for obj in rewritten.objects}
    # The unused network group GUESTS, which no rule names, keeps the graph's own type.
    assert kinds == set(simple.CLASSES) | {"['AddressObject', 'NetworkGroup']"}
    assert rewritten.kept_as_is == ["AddressObject_firewall_GUESTS"]
    assert len(rewritten.objects) == 92 and rewritten.summary()["objects_by_type"]["Interface"] == 33
    # What no object shows is only what is left out on purpose (`simple.DROPPED`).
    assert set(rewritten.left_out) <= simple.DROPPED
    assert rewritten.left_out["factKind"] == len(full_example())


def test_every_object_has_a_distinct_id_and_names_a_device_of_the_graph():
    objects = simple.simplify(full_example()).objects
    assert len({obj["id"] for obj in objects}) == len(objects)
    devices = simple.device_names(objects)
    chassis = sorted(item["label"] for item in full_example() if item.get("type") == "PhysicalChassis")
    assert devices == chassis
    assert all(obj["device"] in devices for obj in objects if "device" in obj)
    assert all("device" in obj for obj in objects if obj["type"] in simple.CLASSES[1:])
    assert not any("node_id" in obj for obj in objects)


def test_the_devices_objects_come_right_after_it():
    objects = simple.simplify(full_example()).objects
    owner = [obj["id"] if obj["type"] == "Device" else obj.get("device") for obj in objects]
    # Each device's objects in one run, the Device first; then the objects of no device.
    runs = [name for index, name in enumerate(owner) if index == 0 or name != owner[index - 1]]
    assert runs == [*simple.device_names(objects), None]
    assert all(objects[owner.index(name)]["type"] == "Device" for name in runs if name)


def test_a_port_is_one_interface_with_its_vlans_addresses_zone_and_cable():
    objects = by_id(simple.simplify(full_example()).objects)
    assert objects["firewall:eth1"] == {
        "id": "firewall:eth1", "type": "Interface", "device": "firewall", "name": "eth1", "admin_status": "up",
        "mode": "trunk", "vlans": [100, 110], "shaping_rate": "1gbit", "cabled_to": "switch-access-1:Ethernet1"}
    assert objects["switch-access-1:Ethernet1"]["cabled_to"] == "firewall:eth1"
    assert objects["firewall:eth1.100"] == {
        "id": "firewall:eth1.100", "type": "Interface", "device": "firewall", "name": "eth1.100",
        "admin_status": "up", "vlan": 100, "bound_to": ["eth1"], "addresses": ["10.0.0.1/24"], "zone": "TRUST"}
    # An SVI rides on the ports of its VLAN.
    assert objects["switch-access-1:Vlan100"]["bound_to"] == ["Ethernet1", "Ethernet3"]
    assert objects["switch-access-1:Ethernet3"]["mode"] == "access"


def test_a_device_holds_its_os_services_routing_tables_and_learnt_tables():
    firewall = by_id(simple.simplify(full_example()).objects)["firewall"]
    assert firewall["os"] == {"name": "VyOS", "vendor": "VyOS", "version": "1.5-stream-2025-Q1"}
    assert firewall["processes"] == ["ForwardingL3", "TrafficFiltering"]
    assert firewall["vrfs"] == [{"vrf": "default", "admin_status": "up"}]
    [dhcp] = firewall["services"]
    assert dhcp["service"] == "DHCP" and dhcp["resolver"] == "DNSService_10.0.3.53"
    assert {"ip": "10.0.0.150", "mac": "02:00:0a:00:00:96", "interface": "eth1.100",
            "type": "dynamique"} in firewall["arp_table"]


def test_a_ruleset_holds_where_it_applies_and_its_rules_in_fw_order():
    objects = by_id(simple.simplify(full_example()).objects)
    ruleset = objects["firewall:ruleset:TRUST-INTRA"]
    assert ruleset["applied"] == [{"from_zone": "TRUST", "to_zone": "TRUST"}] and ruleset["default_action"] == "drop"
    assert ruleset["rules"][0] == {"order": 10, "action": "accept", "protocol": "any", "source": "CORP (10.0.0.0/24)",
                                   "destination": "BMS (10.0.2.0/24)", "destination_port": "0-65535",
                                   "label": "TRUST-INTRA-10 (ALLOW-CORP-to-BMS)"}
    orders = [rule["order"] for item in objects.values() if item["type"] == "Ruleset" for rule in item.get("rules", [])]
    assert len(orders) == 38


def test_a_detached_ruleset_is_still_its_firewalls():
    """KG_full_context 1.8.0: a ruleset no zone pair applies names its firewall, by the name the build
    gave it. In complete_simple_kg (2026-11-21) the model read `ruleset:TRUST-SITE`, of no device."""
    example = json.loads((ROOT / "sut" / "KG_full_context" / "examples" / "campus_small_healthy.json")
                         .read_text(encoding="utf-8"))
    nodes = [node for node in example if node["node_id"] != "ZonePairPolicy_firewall_TRUST_SITE"]
    rulesets = {obj["name"]: obj for obj in simple.simplify(nodes).objects if obj["type"] == "Ruleset"}
    detached = rulesets["TRUST-SITE"]
    assert detached["id"] == "firewall:ruleset:TRUST-SITE" and detached["device"] == "firewall"
    assert "applied" not in detached and len(detached["rules"]) == 3
    assert rulesets["TRUST-DMZ"]["applied"] == [{"from_zone": "TRUST", "to_zone": "DMZ"}]


def test_a_mac_vrf_states_its_type_and_each_subinterface_the_instance_it_is_in():
    """Since 2026-11-22 the pipeline keeps SR Linux's network-instance type and members: a mac-vrf
    read as a routing table, and nothing said which subinterface it bridges."""
    nodes = [
        {"node_id": "PhysicalChassis_leaf2", "type": "PhysicalChassis", "label": "leaf2"},
        {"node_id": "OS_SRLinux_leaf2", "type": "VirtualMachine", "label": "leaf2_SRLinux",
         "relations": {"hostedOn": ["PhysicalChassis_leaf2"]}},
        {"node_id": "RoutingTable_leaf2_vlan30", "type": "Routing_Table", "label": "RoutingTable_leaf2 (vlan30)",
         "values": {"vrfName": ["vlan30"], "vrfType": ["mac-vrf"], "routingAdminStatus": ["up"]},
         "relations": {"routingConfiguredOn": ["OS_SRLinux_leaf2"]}},
        {"node_id": "VLANid_30", "type": "VLANid", "label": "30", "values": {"vlanNumber": [30]}},
        {"node_id": "L3_leaf2_ethernet-1_30_0", "type": "L3Interface", "label": "ethernet-1/30.0",
         "relations": {"l3ManagedBy": ["OS_SRLinux_leaf2"], "interfaceInVrf": ["RoutingTable_leaf2_vlan30"],
                       "onVlan": ["VLANid_30"]}},
    ]
    objects = {obj["id"]: obj for obj in simple.simplify(nodes).objects}
    assert objects["leaf2"]["vrfs"] == [{"vrf": "vlan30", "type": "mac-vrf", "admin_status": "up"}]
    assert objects["leaf2:ethernet-1/30.0"]["vrf"] == "vlan30"
    assert objects["leaf2:ethernet-1/30.0"]["vlan"] == 30


def test_rules_are_in_fw_order_as_numbers():
    """A deny rule at fw_order 1 ahead of accept rules 20 and 100 (campaign-20261119T190941Z)."""
    rules = [node(f"FWRule_fw_R_{order}", "FirewallRule", f"R-{order}",
                  {"fw_order": [str(order)], "fw_action": [action]}, {"ruleInRuleset": ["FWRuleset_fw_R"]})
             for order, action in ((100, "accept"), (20, "accept"), (1, "drop"))]
    nodes = [*device("fw"), node("FWRuleset_fw_R", "FirewallRuleset", "R", {"rulesetDefaultAction": ["drop"]}),
             node("SecurityZone_fw_A", "SecurityZone", "A", relations={"zoneOnDevice": ["OS_VyOS_fw"]}),
             node("ZonePairPolicy_fw_A_A", "ZonePairPolicy", relations={
                 "policyFromZone": ["SecurityZone_fw_A"], "policyToZone": ["SecurityZone_fw_A"],
                 "policyUsesRuleset": ["FWRuleset_fw_R"]}), *rules]
    ruleset = by_id(simple.simplify(nodes).objects)["fw:ruleset:R"]
    assert [(rule["order"], rule["action"]) for rule in ruleset["rules"]] == [(1, "drop"), (20, "accept"),
                                                                              (100, "accept")]


def test_an_admin_status_is_one_value_or_one_per_layer_when_the_layers_differ():
    nodes = [*device("fw"),
             *port("fw", "eth1", l1={"values": {"interfaceAdminStatus": ["up"]}},
                   l2={"values": {"interfaceAdminStatus": ["down"]}}),
             *port("fw", "eth2", l1={"values": {"interfaceAdminStatus": ["down"]}},
                   l2={"values": {"interfaceAdminStatus": ["down"]}},
                   l3={"values": {"interfaceAdminStatus": ["down"], "interfaceMtu": ["1500"]}})]
    objects = by_id(simple.simplify(nodes).objects)
    assert objects["fw:eth1"]["admin_status"] == {"L1": "up", "L2": "down"}
    assert objects["fw:eth2"]["admin_status"] == "down" and objects["fw:eth2"]["mtu"] == 1500


def test_a_fact_the_rewriting_does_not_know_is_kept_under_the_graphs_name():
    nodes = [*device("fw"),
             *port("fw", "eth1", l1={"values": {"interfaceAdminStatus": ["up"], "interfaceSpeed": ["10G"]}}),
             node("Gadget_fw_x", "Gadget", "x", {"gadgetColour": ["blue"]}, {"gadgetOn": ["L1_fw_eth1"]})]
    rewritten = simple.simplify(nodes)
    objects = by_id(rewritten.objects)
    assert objects["fw:eth1"]["interfaceSpeed"] == "10G"
    # A class it does not know: an object of its own type, its relations written in place.
    assert objects["fw:Gadget_fw_x"] == {"id": "fw:Gadget_fw_x", "type": "Gadget", "device": "fw", "name": "x",
                                         "gadgetColour": "blue", "gadgetOn": "eth1"}
    assert rewritten.kept_as_is == ["Gadget_fw_x"] and set(rewritten.left_out) <= simple.DROPPED


def test_the_interfaces_of_an_mlag_pair_belong_to_their_switch():
    """The domain and its ids join both switches, and walk to neither (KG_full_context 1.6.0)."""
    nodes = [*device("agg1", "EOS"), *device("agg2", "EOS"),
             node("MLAGDomain_D", "MLAGDomain", "D"),
             node("MlagId_D_1", "MlagId", "1", relations={"mlagBelongsToDomain": ["MLAGDomain_D"]})]
    for name in ("agg1", "agg2"):
        nodes[[item["node_id"] for item in nodes].index(f"OS_EOS_{name}")]["relations"]["links"] = ["MLAGDomain_D"]
        nodes += port(name, "Port-Channel1", vm=f"OS_EOS_{name}",
                      l2={"relations": {"interfaceTaggedWithMlag": ["MlagId_D_1"]}})
    rewritten = simple.simplify(nodes)
    objects = by_id(rewritten.objects)
    assert objects["agg1:Port-Channel1"]["mlag_id"] == "1" and objects["agg2:Port-Channel1"]["device"] == "agg2"
    assert objects["agg1"]["mlag"] == {"domain": "D"} and rewritten.kept_as_is == []


# --- what the model reads ---------------------------------------------------------------------

class FakeANI:
    """Two VyOS nodes, as `collect_evidence` reads a lab's nodes off the ANI."""

    env = SimpleNamespace(config=SimpleNamespace(nodes={
        name: SimpleNamespace(kind="vyos", container_name=f"clab-test-{name}") for name in ("fw", "srv")}))

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def node_roles(self, name):
        return ["firewall"]

    def dispatch(self, operation, arguments, *, task=None):
        self.calls.append((operation, arguments))
        if operation in ("update_config", "update_object", "rollback_config"):
            return {"ok": True, "operation": operation, "transaction_id": "ani_tx_0", "indeterminate": False,
                    "changes": [{"target": "fw", "commands": ["command"], "result": {"ok": True}}]}
        if operation == "submit_result":
            return {"ok": True, "operation": operation, "submitted": True, **arguments}
        return {"ok": True, "operation": operation, "checks": [{"type": "public_success_criteria", "passed": True}]}


TASK = {"scenario_id": "connectivity.x.m1", "intent": "repair", "execution_budget": {"wall_clock_seconds": 60},
        "success_criteria": {"all_of": []},
        "tools": ["get_topology", "get_state", "get_running_config", "get_object", "update_config", "submit_result"]}
NODES = [*device("fw"), *port("fw", "eth1", l1={"values": {"interfaceAdminStatus": ["up"]}})]
CHANGED = [*device("fw"), *port("fw", "eth1", l1={"values": {"interfaceAdminStatus": ["down"]}})]
WRITE = {"node": "fw", "kind": "interface", "name": "eth1", "set": {"admin_state": "disable"}}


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
def builds(monkeypatch):
    """The graph builder stood in for: `NODES` before the first turn, `CHANGED` after."""
    asked: list = []

    def fake(adapter, directory, source):
        asked.append((directory, source))
        nodes = NODES if len(asked) == 1 else CHANGED
        return nodes, {"ok": True, "graph_nodes": len(nodes), "triples": 9, "cables": 0, "directory": str(directory)}

    monkeypatch.setattr(KGSimpleContextANIAdapter, "build_graph", staticmethod(fake))
    return asked


def run(tmp_path, *messages):
    ani, model = FakeANI(), model_replying(*messages)
    agent = KGSimpleContextAgent(KGSimpleContextConfig(artifact_directory=str(tmp_path)), ani=ani, model=model)
    return json.loads(agent.invoke(json.dumps(TASK))), ani, model


def offered(adapter):
    return {item.name: convert_to_openai_tool(item) for item in adapter.tools()}


def test_the_tools_are_kg_full_contexts_but_how_a_node_is_named(tmp_path):
    mine = offered(KGSimpleContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path))
    v2 = offered(PlainANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path))
    assert list(mine) == list(full_agent.TOOLS)
    node_ = mine["update_object"]["function"]["parameters"]["properties"]["node"]
    assert node_["description"] == agent_module.NODE
    node_["description"] = v2["update_object"]["function"]["parameters"]["properties"]["node"]["description"]
    checks = mine["execute_validation"]["function"]["parameters"]["properties"]["checks"]["items"]["properties"]
    assert checks["source"]["description"] == agent_module.SOURCE
    checks["source"]["description"] = (v2["execute_validation"]["function"]["parameters"]["properties"]["checks"]
                                       ["items"]["properties"]["source"]["description"])
    assert mine == {name: schema for name, schema in v2.items() if name in mine}


def test_nothing_the_model_reads_names_a_read_tool(tmp_path):
    texts = [json.dumps(schema) for schema in offered(
        KGSimpleContextANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)).values()]
    for text in [*texts, PROMPT.read_text(encoding="utf-8")]:
        assert not re.search(r"\bget_[a-z_]+\b", text), re.search(r"\bget_[a-z_]+\b", text)


def test_the_prompt_is_kg_full_contexts_with_the_simple_ontology(tmp_path):
    prompt, full = (path.read_text(encoding="utf-8") for path in (PROMPT, FULL_PROMPT))

    def outside(text):
        return text[:text.index("# Ontology\n")] + text[text.index("# Configuration compliance\n"):]

    assert outside(prompt) == outside(full)
    ontology = prompt[prompt.index("# Ontology\n"):prompt.index("# Configuration compliance\n")]
    # Each class of the simple ontology is described, and no class of the pipeline's.
    assert all(f"- {kind}:" in ontology for kind in simple.CLASSES)
    assert not any(word in ontology for word in ("L3Address", "PhysicalChassis", "ZonePairPolicy", "taggedWith"))
    agent = KGSimpleContextAgent(KGSimpleContextConfig(artifact_directory=str(tmp_path)), ani=FakeANI(), model=object())
    assert agent.system_prompt == prompt.strip()


def test_the_model_gets_the_graph_in_the_simple_ontology_before_its_first_turn(tmp_path, monkeypatch):
    example = full_example()
    asked: list = []

    def fake(adapter, directory, source):
        asked.append((directory, source))
        return example, {"ok": True, "graph_nodes": len(example), "directory": str(directory)}

    monkeypatch.setattr(KGSimpleContextANIAdapter, "build_graph", staticmethod(fake))
    report, _ani, model = run(tmp_path, SUBMIT)
    task, message = [m.content for m in model.seen[0] if m.type == "human"]
    assert json.loads(task)["tools"] == ["update_config", "submit_result"]
    header, devices, body = message.split("\n\n", 2)
    assert header == GRAPH_HEADER
    assert devices == (agent_module.DEVICES_LEAD + "dns-access-4, dns-dmz, firewall, router-wan, sftp-dmz, srv-site, "
                       "switch-access-1, switch-access-2, wan-edge, web-dmz.")
    assert json.loads(body) == json.loads(EXAMPLE.read_text(encoding="utf-8"))
    directory, source = asked[0]
    assert source == GRAPH_SOURCE and directory.parent == tmp_path / "kg_simple_context"
    record = report["execution"]["knowledge_graph_before_first_turn"]
    assert record["ok"] is True and record["graph_nodes"] == 367 and record["chars"] == len(message)
    assert record["ontology"]["objects"] == 92 and record["ontology"]["kept_as_is"] == ["AddressObject_firewall_GUESTS"]
    # A third of what KG_full_context hands for the same graph.
    whole = full_agent.whole_graph_message(example)
    assert len(message) * 3 < len(whole)
    assert report["sut_identity"] == "KG_simple_context" and model.calls == 1


def test_the_graph_rebuilt_after_a_change_is_in_the_simple_ontology_too(tmp_path, builds):
    report, _ani, model = run(tmp_path, call("update_object", 0, **WRITE), SUBMIT)
    messages = [(m.type, m.content) for m in model.seen[1] if m.type != "system"]
    rebuilt = full_agent.rebuilt_after(["update_object"])
    assert [kind for kind, _content in messages] == ["human", "human", "ai", "tool", "human"]
    assert messages[1][1] == full_agent.superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["update_object"])
    assert messages[4][1] == agent_module.simple_graph_message(CHANGED, [], rebuilt)[0]
    assert by_id(json.loads(messages[4][1].split("\n\n", 2)[2]))["fw:eth1"]["admin_status"] == "down"
    [record] = report["execution"]["knowledge_graph_after_changes"]
    assert record["ok"] is True and record["ontology"]["objects"] == 2
    first, again = (directory for directory, _source in builds)
    assert again == first.with_name(f"{first.name}.after_change_1")


def test_a_graph_that_could_not_be_built_is_said_and_the_episode_goes_on(tmp_path, monkeypatch):
    monkeypatch.setattr(KGSimpleContextANIAdapter, "build_graph",
                        staticmethod(lambda adapter, directory, source: (None, {"ok": False, "error": "stage kg failed"})))
    report, _ani, model = run(tmp_path, SUBMIT)
    message = [m.content for m in model.seen[0] if m.type == "human"][1]
    assert message == f"{GRAPH_HEADER}\n\nThe knowledge graph could not be built: stage kg failed"
    assert report["execution"]["knowledge_graph_before_first_turn"]["ok"] is False


def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("KG_SIMPLE_CONTEXT_MAX_CONTEXT_CHARS", "2048")
    monkeypatch.setenv("KG_FULL_CONTEXT_MAX_CONTEXT_CHARS", "4096")
    assert KGSimpleContextConfig.from_env().max_context_chars == 2048
