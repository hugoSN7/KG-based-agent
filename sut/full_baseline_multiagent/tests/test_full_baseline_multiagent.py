"""full_baseline_multiagent: full_baseline's network read by a reader agent, its changes staged by a writer agent and
sent by an orchestrator agent, every agent's model calls counted. A fake ANI, a scripted model for each agent."""
from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from benchmarks.platforms.containerlab import ANIRequestError
from benchmarks.platforms.containerlab.env import ContainerLabEnvConfig
from benchmarks.platforms.containerlab.types import LabNode
from sut.common.langchain import delegation
from sut.common.langchain.delegation import prompt_sections
from sut.common.prompt_variants import available_variants
from sut.full_baseline.agent import FullBaselineANIAdapter
from sut.full_baseline_multiagent import agent as module
from sut.full_baseline_multiagent.agent import FullBaselineMultiAgent, FullBaselineMultiAgentConfig

TASK = {"intent": "repair", "execution_budget": {"wall_clock_seconds": 120}, "success_criteria": {"all_of": []},
        "tools": ["get_topology", "get_state", "get_running_config", "update_config", "execute_validation",
                  "submit_result"]}
CONFIG_LINE = "set interfaces ethernet eth2 address 10.0.2.1/24"
READ_REQUEST = "Give the running configuration of firewall's interface eth2, with the firewall's platform."
WRITE_REQUEST = f"On firewall (VyOS), add the line `{CONFIG_LINE}`: eth2 has no address today."
READER_ANSWER = "firewall (vyos): eth2 has no address line; its configuration holds `set interfaces ethernet eth2`."
WRITER_ANSWER = f"Staged #1 on firewall: {CONFIG_LINE}, undone by its delete."
#: Every tool a prompt could name: each agent's prompt names its own alone.
EVERY_TOOL = {*module.ORCHESTRATOR_TOOLS, *module.READER_TOOLS, *module.WRITER_TOOLS, "update_config",
              "rollback_config", "update_object", "get_object"}


class FakeANI:
    """Answers each operation; `update_config` fails on the target named `fail_on`, after the changes before it
    landed, and raises `refuse` (the ANI's check of the whole request) when one is set."""

    def __init__(self, *, fail_on: str | None = None, refuse: str | None = None, passing: bool = True):
        self.calls: list[tuple[str, dict]] = []
        self.fail_on, self.refuse, self.passing = fail_on, refuse, passing

    @property
    def operations(self):
        return [operation for operation, _ in self.calls]

    def dispatch(self, operation, arguments, *, task=None):
        self.calls.append((operation, arguments))
        if operation == "submit_result":
            return {"ok": True, "operation": operation, "submitted": True, **arguments}
        if operation == "execute_validation":
            return {"ok": True, "operation": operation, "passed": self.passing,
                    "checks": [{"type": "public_success_criteria", "passed": self.passing}]}
        if operation == "update_config":
            if self.refuse:
                raise ANIRequestError(self.refuse)
            changes, ok = [], True
            for change in arguments["changes"]:
                landed = change["target"] != self.fail_on
                changes.append({"target": change["target"], "commands": change["commands"],
                                "result": {"ok": landed, "safe": True,
                                           **({} if landed else {"stderr": "Invalid command"})}})
                if not landed:
                    ok = False
                    break
            return {"ok": ok, "operation": operation, "transaction_id": f"ani_tx_{len(self.calls)}",
                    "changes": changes, "rollback_available": any(item["result"]["ok"] for item in changes),
                    "indeterminate": False}
        if operation == "rollback_config":
            return {"ok": True, "operation": operation, "transaction_id": arguments["transaction_id"],
                    "changes": [{"target": "switch", "commands": ["delete vlan 10"], "result": {"ok": True}}]}
        if operation == "get_topology":
            return {"ok": True, "operation": operation, "nodes": [{"name": "firewall", "kind": "vyos"}], "links": []}
        return {"ok": True, "operation": operation, "nodes": [{"name": "firewall", "text": "set interfaces ethernet eth2"}]}


def counted(message: AIMessage, input_tokens: int, output_tokens: int) -> AIMessage:
    """`message` as a provider answers it: the tokens it cost, and the model that answered."""
    return message.model_copy(update={
        "usage_metadata": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                           "total_tokens": input_tokens + output_tokens},
        "response_metadata": {"model_name": "provider/scripted"}})


def call(tool, position, /, tokens=(0, 0), **args):
    return counted(AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": f"c{position}",
                                                      "type": "tool_call"}]), *tokens)


def said(text, tokens=(0, 0)):
    return counted(AIMessage(content=text), *tokens)


def model_replying(*messages):
    class Model(GenericFakeChatModel):
        calls: int = 0
        seen: list = Field(default_factory=list)
        bound: list = Field(default_factory=list)

        def bind_tools(self, tools, *, tool_choice=None, **kwargs):
            self.bound = [getattr(item, "name", None) for item in tools]
            return self

        def _generate(self, messages, *args, **kwargs):
            self.calls += 1
            self.seen.append(messages)
            return super()._generate(messages, *args, **kwargs)

    return Model(messages=iter(messages))


def make_agent(tmp_path, orchestrator, *, reader=None, writer=None, ani=None, **config):
    return FullBaselineMultiAgent(
        FullBaselineMultiAgentConfig(artifact_directory=str(tmp_path), **config), ani=ani or FakeANI(),
        model=orchestrator,
        role_models={role: model for role, model in (("reader", reader), ("writer", writer)) if model is not None})


def make_adapter(tmp_path, ani=None, *, max_applications=module.MAX_APPLICATIONS):
    adapter = module.FullBaselineMultiAgentANIAdapter(ani or FakeANI(), task=TASK, artifact_directory=tmp_path,
                                                      deadline=time.monotonic() + 600, budget_seconds=600)
    adapter.configure(max_applications=max_applications)
    return adapter


def stage(adapter, target="firewall", commands=(CONFIG_LINE,), rollback=None):
    rollback = list(rollback or [command.replace("set ", "delete ", 1) for command in commands])
    return json.loads(adapter._batch_call(module.STAGE_TOOL, {}, lambda: adapter._stage(
        target, list(commands), rollback, None)))


def apply(adapter, dry_run=False):
    return json.loads(adapter._apply_call(dry_run))


def validate(adapter):
    return adapter._invoke("execute_validation", {"checks": [{"type": "public_success_criteria"}]})


def submit(adapter):
    envelope = json.loads(adapter._invoke("submit_result", {"status": "completed", "summary": "x", "diagnosis": None}))
    return json.loads(envelope["data"])


def rows(report, operation):
    return [row for row in report["ani_operations"] if row["operation"] == operation]


# --- the prompts and the tools ------------------------------------------------------------------

def test_each_agent_has_its_own_prompt_built_on_full_baselines_compliance_rules(tmp_path):
    agent = make_agent(tmp_path, model_replying())
    base = prompt_sections(agent.base_prompt().read_text(encoding="utf-8"))
    prompts = {"orchestrator": agent.system_prompt, **agent.agent_prompts}
    assert all("{BASE_SECTION" not in text for text in prompts.values())
    assert base["Configuration compliance"] in prompts["orchestrator"]
    assert all(base["Configuration compliance"] not in prompts[role] for role in ("reader", "writer"))
    # full_baseline's task rules are the orchestrator's, its management-port rule the reader's too.
    assert "Never infer hidden benchmark metadata." in prompts["orchestrator"]
    assert "out-of-band management port, which `get_topology_simple` does not declare" in prompts["reader"]
    # Each prompt names its own agent's tools, and no other agent's.
    for role, tools in module.TOOL_SETS.items():
        named = {name for name in EVERY_TOOL if re.search(rf"\b{name}\b", prompts[role])}
        assert named <= set(tools), (role, named - set(tools))
    assert available_variants(agent.subject_dir) == ["default"]


class _RecordingLinuxANI:
    """Enough of ContainerLabANI for its Linux reads to run on no lab: each shell command is recorded."""

    def __init__(self):
        self.commands: list[str] = []
        node = LabNode(name="host", kind="linux", container_name="clab-lab-host")
        self.env = SimpleNamespace(config=SimpleNamespace(nodes={"host": node}),
                                   executor=SimpleNamespace(run_shell=self._run))
        self._node = lambda name: node
        self._selected_nodes = lambda nodes, required=False: ["host"]

    def _run(self, node, command, **_):
        from benchmarks.platforms.containerlab.types import CommandResult
        self.commands.append(command)
        return CommandResult(target=node.name, command=command, returncode=0)

    _configuration_paths = staticmethod(lambda paths: ["/"])
    _result_dict = staticmethod(lambda result: {"command": result.command})


def test_the_prompts_say_what_the_reads_and_the_writes_reach_as_the_ani_does():
    """Since 1.2.0 the orchestrator and the reader know what the reads show on a Linux host, and the orchestrator and
    the writer what a Linux host accepts, as KG_sparql_full_multiagent's agents know what their graph holds. The words
    are held to the ANI: a read that came to show a sysctl, or a write the ANI came to accept, would fail here."""
    from benchmarks.platforms.containerlab.ani import ContainerLabANI
    from benchmarks.platforms.containerlab.safety import parse_linux_config_command

    orchestrator = (module.FullBaselineMultiAgent.subject_dir / "prompts" / "default.txt").read_text(encoding="utf-8")
    reader = delegation.load_agent_prompt(module.FullBaselineMultiAgent.subject_dir, "reader")
    writer = delegation.load_agent_prompt(module.FullBaselineMultiAgent.subject_dir, "writer")
    assert "not its kernel settings (`sysctl`, such as IPv4 forwarding) nor its packet filter" in orchestrator
    assert "No read shows a Linux host's kernel settings (`sysctl`" in reader
    assert "say at once that your reads cannot show them" in reader
    assert "every level of the configuration they sit under" in reader
    assert "`set firewall ipv4 name POLICY-A rule 30 action accept`" in writer
    assert "the ANI accepts no other program, such as `sysctl`, `iptables` or `nft`" in writer
    assert "On a Linux host, a change is an `ip` command" in orchestrator
    # The task's lines read as KG_sparql_full_multiagent's.
    kg = (module.FullBaselineMultiAgent.subject_dir.parent / "KG_sparql_full_multiagent" / "prompts"
          / "default.txt").read_text(encoding="utf-8")
    success = next(line for line in orchestrator.splitlines() if line.startswith("- `success_criteria`"))
    assert success in kg.splitlines()

    # What a Linux host's reads run: iproute2, tc, ss, its OS and kernel names; never a sysctl, /proc/sys or a filter.
    ani = _RecordingLinuxANI()
    for view in ("interfaces", "routes", "qdisc", "system"):
        ContainerLabANI._state_command(ani, "linux", "host", view)
    ContainerLabANI.get_running_config(ani, ["host"])
    ran = [*ani.commands, *ContainerLabANI._LINUX_NODE_COMMANDS.values(),
           *ContainerLabANI._LINUX_INTERFACE_COMMANDS.values()]
    assert ran and all(command.split()[0] in {"ip", "tc", "ss", "cat", "uname"} for command in ran), ran
    assert not any(word in command for command in ran for word in ("sysctl", "/proc/sys", "iptables", "nft"))
    # What the writer is told a Linux host accepts, the ANI accepts; a sysctl it refuses.
    for command in ("ip link set dev eth1 up", "ip link set dev eth1 mtu 1400", "ip address add 192.0.2.1/24 dev eth1",
                    "ip route replace default via 192.0.2.254 dev eth1", "tc qdisc del dev eth1 root"):
        parse_linux_config_command(command)
    for command in ("sysctl -w net.ipv4.ip_forward=1", "iptables -P FORWARD ACCEPT", "nft flush ruleset"):
        with pytest.raises(ValueError, match="expected ip or tc"):
            parse_linux_config_command(command)
    # The staging examples show VyOS 1.4 and later's ruleset path, and pass the staging's own check.
    vyos = dict(module.STAGE_EXAMPLES)["VyOS, a firewall rule added"]
    assert all(command.startswith(("set firewall ipv4 name ", "delete firewall ipv4 name "))
               for command in [*vyos["commands"], *vyos["rollback_commands"]])
    assert not any(module.command_problem(command) for _, example in module.STAGE_EXAMPLES
                   for command in [*example["commands"], *example["rollback_commands"]])


def test_each_agent_is_handed_its_own_tools_and_the_reader_full_baselines_reads(tmp_path):
    agent = make_agent(tmp_path, model_replying())
    adapter = agent.adapter_class(agent.ani, task=TASK, artifact_directory=tmp_path)
    orchestrator = agent._tools(adapter)
    assert [item.name for item in orchestrator] == list(module.ORCHESTRATOR_TOOLS)
    assert [item.name for item in adapter.reader_tools()] == list(module.READER_TOOLS)
    assert [item.name for item in adapter.writer_tools()] == list(module.WRITER_TOOLS)
    assert set(adapter.delegates) == {"reader", "writer"}
    baseline = {item.name: convert_to_openai_tool(item)
                for item in FullBaselineANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path).tools()}
    # The reads, the validation and the submission are full_baseline's, word for word.
    for item in [*adapter.reader_tools(), *orchestrator[3:]]:
        assert convert_to_openai_tool(item) == baseline[item.name], item.name
    described = {item.name: item.description for item in [*orchestrator, *adapter.writer_tools()]}
    assert "at most 3:" in described[module.APPLY_TOOL]
    assert "rollback_commands" in described[module.STAGE_TOOL] and "Example arguments" in described[module.STAGE_TOOL]
    schema = convert_to_openai_tool(adapter.writer_tools()[0])["function"]["parameters"]
    assert set(schema["required"]) == {"target", "commands", "rollback_commands"}


# --- an episode -----------------------------------------------------------------------------------

def test_an_episode_reads_stages_previews_applies_and_counts_every_agents_calls(tmp_path):
    orchestrator = model_replying(
        call("execute_validation", 0, tokens=(100, 10), checks=[{"type": "public_success_criteria"}]),
        call(module.READ_TOOL, 1, tokens=(110, 11), request=READ_REQUEST),
        call(module.WRITE_TOOL, 2, tokens=(120, 12), request=WRITE_REQUEST),
        call(module.APPLY_TOOL, 3, tokens=(130, 13), dry_run=True),
        call(module.APPLY_TOOL, 4, tokens=(140, 14)),
        call("execute_validation", 5, tokens=(150, 15), checks=[{"type": "public_success_criteria"}]),
        call("submit_result", 6, tokens=(160, 16), status="completed", summary="added eth2's address",
             diagnosis="firewall eth2: address missing"))
    reader = model_replying(call("get_topology_simple", 0, tokens=(10, 1)),
                            call("get_running_config", 1, tokens=(20, 2), nodes=["firewall"],
                                 line_filter="eth2"),
                            said(READER_ANSWER, tokens=(30, 3)))
    writer = model_replying(call(module.STAGE_TOOL, 0, tokens=(40, 4), target="firewall", commands=[CONFIG_LINE],
                                 rollback_commands=[CONFIG_LINE.replace("set ", "delete ", 1)]),
                            said(WRITER_ANSWER, tokens=(50, 5)))
    ani = FakeANI()
    agent = make_agent(tmp_path, orchestrator, reader=reader, writer=writer, ani=ani)
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["sut_identity"] == "full_baseline_multiagent"
    assert ani.operations == ["execute_validation", "get_topology", "get_running_config", "update_config",
                              "execute_validation", "submit_result"]
    sent = dict(ani.calls)["update_config"]
    assert sent == {"changes": [{"target": "firewall", "commands": [CONFIG_LINE],
                                 "rollback_commands": [CONFIG_LINE.replace("set ", "delete ", 1)]}]}
    # Every agent's model calls are counted, and each one's is in the record.
    execution = report["execution"]
    agents = execution["agents"]
    assert (agents["orchestrator"]["llm_calls"], agents["reader"]["llm_calls"], agents["writer"]["llm_calls"]) == (
        7, 3, 2)
    assert execution["llm_calls"] == 12
    assert execution["token_usage"]["input_tokens"] == sum(range(100, 170, 10)) + 10 + 20 + 30 + 40 + 50
    assert execution["token_usage"]["output_tokens"] == sum(range(10, 17)) + 1 + 2 + 3 + 4 + 5
    assert agents["reader"]["tools"] == list(module.READER_TOOLS) and agents["writer"]["requests"] == 1
    # Each row names its agent; each request is a row after its agent's, with its delegation.
    by_operation = {row["operation"]: row for row in report["ani_operations"]}
    assert by_operation["get_running_config"]["agent"] == "reader"
    assert by_operation[module.STAGE_TOOL]["agent"] == "writer"
    assert all(row["agent"] == "orchestrator" for row in rows(report, module.APPLY_TOOL))
    read_row = by_operation[module.READ_TOOL]
    assert read_row["delegation"]["agent"] == "reader" and read_row["delegation"]["llm_calls"] == 3
    assert [report["ani_operations"][index]["operation"] for index in read_row["delegation"]["operations"]] == [
        "get_topology", "get_running_config"]
    assert by_operation[module.WRITE_TOOL]["delegation"]["writes"] == {"staged": 1, "refused": 0, "withdrawn": 0,
                                                                       "pending": 1}
    assert [item["agent"] for item in report["delegations"]] == ["reader", "writer"]
    # The application is a mutation, the preview a call that sent nothing.
    applies = rows(report, module.APPLY_TOOL)
    assert [(row["category"], row["network_apply"]["outcome"]) for row in applies] == [
        ("tool", "previewed"), ("mutation", "applied")]
    assert execution["mutations"] == 1 and execution["reads"] == 2
    assert report["network_apply"]["applications"]["used"] == 1 and report["network_apply"]["unsent"] == []
    assert report["tool_access"]["agents"]["writer"] == list(module.WRITER_TOOLS)
    # What each agent read: the orchestrator the answers, the reader the state then the request, the writer's answer
    # under the system's note.
    answers = {message.tool_call_id: message.content for message in orchestrator.seen[-1]
               if message.type == "tool"}
    assert answers["c1"] == READER_ANSWER
    assert answers["c2"].startswith(WRITER_ANSWER) and "Recorded by the system" in answers["c2"]
    assert CONFIG_LINE in answers["c2"]
    reader_first = [message.content for message in reader.seen[0] if message.type == "human"]
    assert reader_first[0].startswith("No transaction was sent to the network in this episode")
    assert reader_first[-1] == f"{delegation.REQUEST_LEAD}\n\n{READ_REQUEST}"
    writer_first = [message.content for message in writer.seen[0] if message.type == "human"]
    assert "No change is staged." in writer_first[0]
    assert all("set interfaces ethernet eth2\"" not in str(message.content) for message in orchestrator.seen[-1])
    assert reader.bound == list(module.READER_TOOLS) and writer.bound == list(module.WRITER_TOOLS)


# --- the batch and its applications ---------------------------------------------------------------

def test_a_change_the_ani_would_refuse_is_not_staged(tmp_path):
    adapter = make_adapter(tmp_path)
    for commands in (["commit"], [f"{CONFIG_LINE}; commit"], ["sr_cli set / interface ethernet-1/1"]):
        answer = stage(adapter, commands=commands, rollback=["delete x"])
        assert answer["ok"] is False and answer["error"].startswith("Not staged:") and answer["batch"] == []
    answer = stage(adapter, rollback=["exit"])
    assert answer["ok"] is False and "rollback command 'exit'" in answer["error"]
    assert stage(adapter)["number"] == 1 and len(adapter.staged) == 1


class LabANI(FakeANI):
    """The fake ANI with a lab, as `ContainerLabANI` exposes its own (`env.config`): its name and its nodes."""

    env = SimpleNamespace(config=ContainerLabEnvConfig(lab_name="campus_small", nodes={
        "firewall": LabNode("firewall", "vyos", "clab-campus_small-firewall"),
        "switch": LabNode("switch", "arista_ceos", "clab-campus_small-switch"),
        "wan-edge": LabNode("wan-edge", "linux", "clab-campus_small-wan-edge"),
        "bridge": LabNode("bridge", "bridge", "clab-campus_small-bridge")}))


def test_a_change_for_a_target_no_node_of_the_lab_is_named_is_not_staged(tmp_path):
    # campaign_multi_agent-20261216T140445Z staged these two: the ANI refused the batch at the apply.
    adapter = make_adapter(tmp_path, LabANI())
    for target in ("VyOS firewall", "vyos-firewall", "Firewall"):
        answer = stage(adapter, target=target)
        assert answer["ok"] is False and answer["batch"] == []
        assert answer["error"].startswith(f"Not staged: unknown lab node: {target}.")
        # The refusal sends the writer back to the orchestrator, which names the node, and names no other node: the
        # writer still reads nothing of the network.
        assert "the orchestrator must give it" in answer["error"] and "switch" not in answer["error"]
    # A target and a command refused at once: both are said.
    answer = stage(adapter, target="vyos-firewall", commands=["commit"], rollback=["delete x"])
    assert "unknown lab node: vyos-firewall" in answer["error"] and "command 'commit'" in answer["error"]
    # A node of a platform the ANI does not write is refused as the ANI refuses it.
    answer = stage(adapter, target="bridge")
    assert answer["ok"] is False and "unsupported write platform 'bridge' for target 'bridge'" in answer["error"]
    assert apply(adapter)["error"].startswith("Nothing was sent: no change is staged")
    # The lab's prefix and spaces are the ANI's to strip: the batch holds the node's name.
    assert stage(adapter, target=" clab-campus_small-firewall ")["ok"] is True
    assert stage(adapter, target="switch", commands=["vlan 10"], rollback=["no vlan 10"])["ok"] is True
    assert [item["target"] for item in adapter.staged] == ["firewall", "switch"]
    assert [change["target"] for change in apply(adapter, dry_run=True)["payload"]["changes"]] == ["firewall", "switch"]


def test_a_linux_change_the_ani_would_refuse_is_not_staged(tmp_path):
    """Since 1.2.0 a Linux host's change is checked at the staging as the apply checks it: in the ANI's Linux grammar,
    one command and one undo. Before, a sysctl was staged, previewed, and refused only at the apply."""
    adapter = make_adapter(tmp_path, LabANI())
    answer = stage(adapter, target="wan-edge", commands=["sysctl -w net.ipv4.ip_forward=1"],
                   rollback=["sysctl -w net.ipv4.ip_forward=0"])
    assert answer["ok"] is False and answer["batch"] == []
    assert "command 'sysctl -w net.ipv4.ip_forward=1': unsupported Linux configuration grammar; expected ip or tc" \
        in answer["error"]
    assert "rollback command 'sysctl -w net.ipv4.ip_forward=0'" in answer["error"]
    assert answer["error"].endswith(module.LINUX_CHANGE) and answer["error"].count(module.LINUX_CHANGE) == 1
    # Several commands in one Linux change, and a form of ip the ANI's compiler cannot compensate.
    answer = stage(adapter, target="wan-edge", commands=["ip link set dev eth1 up", "ip link set dev eth2 up"],
                   rollback=["ip link set dev eth1 down", "ip link set dev eth2 down"])
    assert "2 commands for one Linux change" in answer["error"] and "2 rollback commands" in answer["error"]
    answer = stage(adapter, target="wan-edge", commands=["ip netconf show dev eth1"], rollback=["ip link set eth1 up"])
    assert "command 'ip netconf show dev eth1': unsupported Linux configuration grammar" in answer["error"]
    # A command the staging's own check refuses is said once, not again in Linux's words.
    answer = stage(adapter, target="wan-edge", commands=["ip link set eth1 up; reboot"],
                   rollback=["ip link set eth1 down"])
    assert answer["error"].count("'ip link set eth1 up; reboot'") == 1
    assert adapter.staged == []
    # A change in the grammar is staged; another platform is left to its own syntax; an ANI with no lab checks at the
    # apply.
    assert stage(adapter, target="wan-edge", commands=["ip link set dev eth1 up"],
                 rollback=["ip link set dev eth1 down"])["ok"] is True
    assert stage(adapter, target="firewall", commands=["set system ip disable-forwarding", "set system host-name x"],
                 rollback=["delete system ip disable-forwarding", "delete system host-name"])["ok"] is True
    assert [item["target"] for item in adapter.staged] == ["wan-edge", "firewall"]
    assert stage(make_adapter(tmp_path), target="wan-edge", commands=["sysctl -w net.ipv4.ip_forward=1"],
                 rollback=["sysctl -w net.ipv4.ip_forward=0"])["ok"] is True


def test_each_agent_reads_the_names_of_the_labs_nodes_first(tmp_path):
    # As each of KG_sparql_full_multiagent's agents reads the devices of its graph, the orchestrator after its task.
    names = f"{module.NODES_LEAD}bridge, firewall, switch, wan-edge."
    adapter = make_adapter(tmp_path, LabANI())
    for context, request in ((adapter.writer_context, WRITE_REQUEST), (adapter.reader_context, READ_REQUEST)):
        assert context(request)[0][0].content.startswith(f"{names}\n\nNo transaction was sent")
    orchestrator = model_replying(call("submit_result", 0, status="failed", summary="x", diagnosis=None))
    make_agent(tmp_path, orchestrator, ani=LabANI()).invoke(json.dumps(TASK))
    first = [message.content for message in orchestrator.seen[0] if message.type == "human"]
    assert len(first) == 2 and json.loads(first[0])["intent"] == TASK["intent"] and first[1] == names
    # An ANI that exposes no lab names none.
    assert make_adapter(tmp_path).writer_context(WRITE_REQUEST)[0][0].content.startswith("No transaction was sent")
    orchestrator = model_replying(call("submit_result", 0, status="failed", summary="x", diagnosis=None))
    make_agent(tmp_path, orchestrator).invoke(json.dumps(TASK))
    assert [message.type for message in orchestrator.seen[0]].count("human") == 1


def test_a_staged_change_is_withdrawn_by_its_number(tmp_path):
    adapter = make_adapter(tmp_path)
    stage(adapter)
    stage(adapter, target="switch", commands=["set vlans vlan 10"])
    answer = json.loads(adapter._batch_call(module.WITHDRAW_TOOL, {}, lambda: adapter._withdraw(1)))
    assert answer["ok"] is True and [item["number"] for item in answer["batch"]] == [2]
    assert json.loads(adapter._batch_call(module.WITHDRAW_TOOL, {}, lambda: adapter._withdraw(7)))["ok"] is False


def test_an_application_waits_for_a_validation_and_an_episode_sends_at_most_its_limit(tmp_path):
    adapter = make_adapter(tmp_path, max_applications=2)
    assert apply(adapter)["error"].startswith("Nothing was sent: no change is staged")
    stage(adapter)
    first = apply(adapter)
    assert first["applied"] is True and first["applications_left"] == 1 and adapter.staged == []
    assert "Check the network with execute_validation" in first["next"]
    stage(adapter, target="switch", commands=["set vlans vlan 10"])
    refused = apply(adapter)
    assert refused["dispatched"] is False and "no execute_validation has checked" in refused["error"]
    validate(adapter)
    second = apply(adapter)
    assert second["applied"] is True and second["applications_left"] == 0 and "No application is left" in second["next"]
    # None left: the writer stages nothing, and the orchestrator sends nothing.
    assert "every application of this episode was made" in stage(adapter)["error"]
    assert "every application of this episode was made" in apply(adapter)["error"]
    record = adapter.network_apply_record()
    assert record["applications"]["used"] == 2 and record["outcomes"] == {
        "already_applied": 1, "applied": 2, "nothing_staged": 1, "not_validated": 1}


def test_a_transaction_a_device_fails_is_rolled_back_and_the_batch_stays_staged(tmp_path):
    adapter = make_adapter(tmp_path, FakeANI(fail_on="firewall"))
    stage(adapter, target="switch", commands=["set vlans vlan 10"])
    stage(adapter)
    failed = apply(adapter)
    assert failed["ok"] is False and failed["plan"]["rolled_back"] is True and failed["rollback"]["ok"] is True
    assert "failed on firewall" in failed["error"] and "the batch stays staged" in failed["next"].lower()
    assert len(adapter.staged) == 2 and adapter.applications_left() == 2
    compensation = [row for row in adapter.trace.operations if row.get("source") == module.COMPENSATION_SOURCE]
    assert len(compensation) == 1 and compensation[0]["category"] == "mutation"
    assert [change["operation"] for change in adapter.trace.device_changes] == [
        "update_config", "update_config", "rollback_config"]
    # The same batch again is refused, sending nothing; corrected, it waits for a validation.
    assert "the batch is the one a device failed" in apply(adapter)["error"]
    adapter._withdraw(2)
    assert "no execute_validation has checked" in apply(adapter)["error"]


def test_a_batch_the_ani_refuses_before_any_device_uses_no_application(tmp_path):
    adapter = make_adapter(tmp_path, FakeANI(refuse="update_config.change.commands refused: management plane"))
    stage(adapter)
    answer = apply(adapter)
    assert answer["dispatched"] is False and "before any device ran it" in answer["error"]
    assert adapter.applications == [] and len(adapter.staged) == 1
    row = adapter.trace.operations[-1]
    assert row["network_apply"]["outcome"] == "ani_refused" and row["dispatched"] is False


def test_a_submission_with_changes_never_sent_is_sent_back_once(tmp_path):
    adapter = make_adapter(tmp_path)
    stage(adapter)
    first = submit(adapter)
    assert first["submitted"] is False and "never sent to the network" in first["error"]
    assert submit(adapter)["submitted"] is True
    assert adapter.network_apply_record()["unapplied_pushback"]["pending"] == 1


def test_a_preview_sends_nothing_and_shows_the_batch_in_order(tmp_path):
    ani = FakeANI()
    adapter = make_adapter(tmp_path, ani)
    stage(adapter, target="switch", commands=["set vlans vlan 10"])
    stage(adapter)
    preview = apply(adapter, dry_run=True)
    assert ani.calls == [] and preview["dry_run"] is True and preview["change_count"] == 2
    assert [change["target"] for change in preview["payload"]["changes"]] == ["switch", "firewall"]
    assert preview["devices"] == ["firewall", "switch"] and "3 application(s) left" in preview["next"]


# --- the configuration ----------------------------------------------------------------------------

def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("FULL_BASELINE_MULTIAGENT_DELEGATE_MAX_TURNS", "7")
    monkeypatch.setenv("FULL_BASELINE_MULTIAGENT_MAX_APPLICATIONS", "2")
    monkeypatch.setenv("FULL_BASELINE_MULTIAGENT_MAX_CONTEXT_CHARS", "2048")
    monkeypatch.setenv("FULL_BASELINE_MAX_CONTEXT_CHARS", "4096")
    config = FullBaselineMultiAgentConfig.from_env()
    assert (config.delegate_max_turns, config.max_applications, config.max_context_chars) == (7, 2, 2048)
    assert FullBaselineMultiAgent.reasoning_turns_sent_back is None


@pytest.mark.parametrize("role", ["reader", "writer"])
def test_a_request_past_its_turns_is_told_to_answer(tmp_path, role):
    tool = {"reader": ("get_topology_simple", {}), "writer": (module.WITHDRAW_TOOL, {"number": 1})}[role]
    agent_model = model_replying(*[call(tool[0], index, **tool[1]) for index in range(3)])
    request = {"reader": module.READ_TOOL, "writer": module.WRITE_TOOL}[role]
    orchestrator = model_replying(call(request, 0, request="x"),
                                  call("submit_result", 1, status="failed", summary="x"))
    agent = make_agent(tmp_path, orchestrator, delegate_max_turns=2, **{role: agent_model})
    report = json.loads(agent.invoke(json.dumps(TASK)))
    last_turn = {"reader": module.READER_LAST_TURN, "writer": module.WRITER_LAST_TURN}[role]
    assert agent_model.calls == 2 and agent_model.seen[1][-1].content == last_turn
    row = rows(report, request)[0]
    assert row["ok"] is False and row["delegation"]["turn_limit_reached"] is True
    assert f"The {role} gave no answer to this request within its 2 turns." in json.dumps(report["delegations"])
