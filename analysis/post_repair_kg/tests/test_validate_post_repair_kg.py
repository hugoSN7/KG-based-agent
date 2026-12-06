"""The parts of validate_post_repair_kg.py that need no lab: finding a cell and its episodes, the replay's
fidelity against the record, the replay itself on a fake ANI, and the comparison of two kgfv runs."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "validate_post_repair_kg.py"
SPEC = importlib.util.spec_from_file_location("validate_post_repair_kg", SCRIPT)
tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tool  # dataclasses resolve their module's annotations through sys.modules
SPEC.loader.exec_module(tool)

TESTBEDS = {"campus_small": Path("campus_small.toml"), "campus_medium": Path("campus_medium.toml"),
            "sme01-small": Path("sme01-small.toml")}


def record(scenario_id: str, *, lab: str = "campus_small-b", success: bool = True,
           changes: list | None = None) -> dict:
    return {"scenario": {"id": scenario_id, "domain": scenario_id.split(".")[0], "version": "1.0.0"},
            "experiment_id": f"{lab}-x", "provenance": {"scenario_seed": 9},
            "convergence_result": {"observation": {"lab_name": lab}},
            "metrics": {"success": success}, "sut_result": {"device_changes": changes or []}}


def write_cell(cell: Path, intent: str, records: dict[str, dict]) -> None:
    (cell / intent / "records").mkdir(parents=True, exist_ok=True)
    for plate, document in records.items():
        (cell / intent / "records" / f"{plate}.json").write_text(json.dumps(document), encoding="utf-8")


def test_find_cell_reads_both_layouts(tmp_path):
    (tmp_path / "main01" / "luna" / "campus_small" / "langchain").mkdir(parents=True)
    (tmp_path / "qwen" / "e19" / "langchain").mkdir(parents=True)
    assert tool.find_cell("main01", "luna", "campus_small", "langchain", tmp_path) == (
        tmp_path / "main01" / "luna" / "campus_small" / "langchain", tool.LAYOUT_CAMPAIGN_FIRST)
    assert tool.find_cell("e19", "qwen", "campus_small", "langchain", tmp_path) == (
        tmp_path / "qwen" / "e19" / "langchain", tool.LAYOUT_MODEL_FIRST)
    with pytest.raises(LookupError, match="holds: campus_small"):
        tool.find_cell("main01", "luna", "campus_large", "langchain", tmp_path)


def test_record_testbed_drops_the_lane_suffix():
    assert tool.record_testbed(record("a.b.m1", lab="campus_small-b"), TESTBEDS) == "campus_small"
    assert tool.record_testbed(record("a.b.m1", lab="campus_medium"), TESTBEDS) == "campus_medium"
    assert tool.record_testbed(record("a.b.m1", lab="sme01-small"), TESTBEDS) == "sme01-small"
    unobserved = {"experiment_id": "campus_medium-qos-shaping-repair-c-laneC"}
    assert tool.record_testbed(unobserved, TESTBEDS) == "campus_medium"
    assert tool.record_testbed({"experiment_id": "elsewhere"}, TESTBEDS) is None


def test_select_episodes_applies_the_filters(tmp_path):
    cell = tmp_path / "cell"
    write_cell(cell, "high", {"qos.x.high.m1": record("qos.x.high.m1"),
                              "connectivity.y.high.m2": record("connectivity.y.high.m2", success=False),
                              "connectivity.z.high.m3": record("connectivity.z.high.m3", lab="campus_medium")})
    write_cell(cell, "low", {"qos.x.low.m1": record("qos.x.low.m1")})
    select = lambda **kw: [e.key for e in tool.select_episodes(cell, tool.LAYOUT_CAMPAIGN_FIRST, "campus_small",
                                                                testbeds=TESTBEDS, **kw)]
    # The campus_medium record is not this topology's, whatever folder it sits in.
    assert select() == ["high/connectivity.y.high.m2", "high/qos.x.high.m1", "low/qos.x.low.m1"]
    assert select(intents=["low"]) == ["low/qos.x.low.m1"]
    assert select(patterns=["qos.*"]) == ["high/qos.x.high.m1", "low/qos.x.low.m1"]
    assert select(patterns=["*.m2"]) == ["high/connectivity.y.high.m2"]
    assert select(successes_only=True) == ["high/qos.x.high.m1", "low/qos.x.low.m1"]
    episode = tool.select_episodes(cell, tool.LAYOUT_CAMPAIGN_FIRST, "campus_small", testbeds=TESTBEDS)[0]
    assert (episode.seed, episode.domain, episode.fault_applicable) == (9, "connectivity", True)
    assert episode.devices_dir == cell / "high" / "logs" / "devices" / "connectivity.y.high.m2"


def test_suite_for_picks_the_testbeds_own_suite():
    assert tool.suite_for("campus_small", "connectivity").name == "campus_small-connectivity.toml"
    assert tool.suite_for("campus_medium", "qos").name == "campus_medium-qos-shaping-repair.toml"
    with pytest.raises(LookupError):
        tool.suite_for("campus_small", "no_such_domain")


LINUX_HEALTHY = """\
517: eth2@if518: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc htb state UP group default qlen 1000
    link/ether aa:c1:ab:26:60:ce brd ff:ff:ff:ff:ff:ff link-netnsid 1
    altname clab-o-2f555df2c4bbce18
    inet 10.1.0.1/24 scope global eth2
       valid_lft forever preferred_lft forever
    inet6 fe80::a8c1:abff:fe26:60ce/64 scope link
class htb 1:10 parent 1:1 prio 1 rate 8Mbit ceil 10Mbit burst 1600b cburst 1600b
"""


def redeployed(text: str) -> str:
    """The same configuration on a fresh deployment: other indexes, MAC and link-local addresses."""
    return (text.replace("517: eth2@if518", "611: eth2@if612").replace("aa:c1:ab:26:60:ce", "aa:c1:ab:00:11:22")
            .replace("link-netnsid 1", "link-netnsid 3").replace("2f555df2c4bbce18", "0000000000000000")
            .replace("fe80::a8c1:abff:fe26:60ce", "fe80::a8c1:abff:fe00:1122"))


def test_comparable_lines_drop_what_a_deployment_changes():
    assert tool.comparable_lines("linux", LINUX_HEALTHY) == tool.comparable_lines("linux", redeployed(LINUX_HEALTHY))
    # Not on the other platforms, whose snapshots carry no such noise in these forms.
    assert tool.comparable_lines("vyos", "a\nb  \n") == ["a", "b"]
    faulty = LINUX_HEALTHY.replace("rate 8Mbit", "rate 757Kbit")
    added, removed = tool.change_delta("linux", LINUX_HEALTHY, faulty)
    assert list(added) == [line.replace("rate 8Mbit", "rate 757Kbit") for line in removed]
    assert tool.change_delta("linux", "a\nb\n", "b\na\n") == (tool.Counter(), tool.Counter())


def snapshot_dir(root: Path, moments: dict[str, dict[str, str]], kinds: dict[str, str]) -> Path:
    for moment, devices in moments.items():
        for name, text in devices.items():
            (root / name).mkdir(parents=True, exist_ok=True)
            (root / name / f"{moment}.txt").write_text(text, encoding="utf-8")
    manifest = {"snapshots": {"healthy": {"ok": True, "devices": {n: {"kind": k} for n, k in kinds.items()}}}}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_compare_snapshots_compares_changes_not_texts(tmp_path):
    kinds = {"wan-edge": "linux", "firewall": "vyos"}
    faulty = LINUX_HEALTHY.replace("rate 8Mbit", "rate 757Kbit")
    recorded = snapshot_dir(tmp_path / "recorded", {
        "healthy": {"wan-edge": LINUX_HEALTHY, "firewall": "set a\n"},
        "before_sut": {"wan-edge": faulty, "firewall": "set a\n"},
        "after_sut": {"wan-edge": LINUX_HEALTHY, "firewall": "set a\nset b\n"}}, kinds)
    # The replay ran on another deployment and its agent write on the firewall did not take.
    replayed = snapshot_dir(tmp_path / "replayed", {
        "healthy": {"wan-edge": redeployed(LINUX_HEALTHY), "firewall": "set a\n"},
        "before_sut": {"wan-edge": redeployed(faulty), "firewall": "set a\n"},
        "after_sut": {"wan-edge": redeployed(LINUX_HEALTHY), "firewall": "set a\n"}}, kinds)
    comparison = tool.compare_snapshots(recorded, replayed)
    assert comparison["before_sut"] == {"devices": 2, "matching": 2, "unchecked": [], "mismatched": {}}
    assert comparison["after_sut"]["matching"] == 1
    assert comparison["after_sut"]["mismatched"]["firewall"]["added_only_in_record"] == ["set b"]
    assert tool.compare_snapshots(tmp_path / "nothing", replayed) == {
        "available": False, "why": "the record keeps no device snapshots"}


def kgfv_run(directory: Path, checks: dict[str, tuple[str, int]], findings: list[tuple[str, str, str]],
             rule_timeout: int | None = None) -> Path:
    directory.mkdir(parents=True)
    (directory / "checks.json").write_text(json.dumps(
        [{"rule_id": rule, "status": status, "finding_count": count} for rule, (status, count) in checks.items()]))
    (directory / "findings.json").write_text(json.dumps(
        [{"rule_id": rule, "severity": severity, "message": message} for rule, severity, message in findings]))
    command = ["kgfv", "verify"] + (["--rule-timeout", str(rule_timeout)] if rule_timeout else [])
    (directory / "run.json").write_text(json.dumps({"ok": True, "command": command}))
    return directory


def test_compare_to_baseline_by_rule_status_and_count(tmp_path):
    healthy = kgfv_run(tmp_path / "healthy", {
        "QOS": ("fail", 2), "SINGLE_FAILURE": ("warn", 1), "LOOP": ("pass", 0), "HLD_QOS": ("warn", 2),
        "FLOW": ("pass", 0), "DNS": ("error", 1)},
        [("QOS", "fail", "rate a"), ("QOS", "fail", "rate b"), ("SINGLE_FAILURE", "warn", "cut x from y (e.g.)"),
         ("HLD_QOS", "warn", "q1"), ("HLD_QOS", "warn", "q2"), ("DNS", "error", "Z3 could not decide")])
    after = kgfv_run(tmp_path / "after", {
        "QOS": ("fail", 2), "SINGLE_FAILURE": ("warn", 3), "LOOP": ("fail", 1), "HLD_QOS": ("pass", 0),
        "FLOW": ("error", 1), "DNS": ("fail", 1)},
        [("QOS", "fail", "rate a"), ("QOS", "fail", "rate b"), ("SINGLE_FAILURE", "warn", "cut x from z (e.g.)"),
         ("SINGLE_FAILURE", "warn", "s2"), ("SINGLE_FAILURE", "warn", "s3"), ("LOOP", "fail", "loop via fw"),
         ("FLOW", "error", "Z3 could not decide"), ("DNS", "fail", "dns unreachable")])
    comparison = tool.compare_to_baseline(healthy, after)
    assert comparison["rules_worse"] == [{"rule_id": "LOOP", "healthy": "pass", "post_repair": "fail"}]
    assert comparison["rules_better"] == [{"rule_id": "HLD_QOS", "healthy": "warn", "post_repair": "pass"}]
    assert comparison["more_findings"] == [{"rule_id": "LOOP", "healthy": 0, "post_repair": 1},
                                           {"rule_id": "SINGLE_FAILURE", "healthy": 1, "post_repair": 3}]
    assert comparison["fewer_findings"] == [{"rule_id": "HLD_QOS", "healthy": 2, "post_repair": 0}]
    # Undecided on either side: compared neither way, its error finding is no extra defect.
    assert comparison["undecided"] == [{"rule_id": "DNS", "healthy": "error", "post_repair": "fail"},
                                       {"rule_id": "FLOW", "healthy": "pass", "post_repair": "error"}]
    # The same defect named with another example is not a new one: QOS moved neither way.
    assert {f["rule_id"] for f in comparison["findings_of_flagged_rules"]} == {"LOOP", "SINGLE_FAILURE"}
    assert tool.compare_to_baseline(healthy, healthy) == {
        "rules_worse": [], "rules_better": [], "more_findings": [], "fewer_findings": [],
        "undecided": [{"rule_id": "DNS", "healthy": "error", "post_repair": "error"}],
        "findings_of_flagged_rules": []}
    assert tool.compare_to_baseline(tmp_path / "missing", after) is None
    assert tool.verification_summary(after)["failing"] == ["DNS", "FLOW", "LOOP", "QOS"]


def test_a_rule_left_undecided_is_verified_again_under_a_longer_timeout(tmp_path):
    undecided = kgfv_run(tmp_path / "undecided", {"FLOW": ("error", 1), "LOOP": ("pass", 0)}, [], rule_timeout=300)
    decided = kgfv_run(tmp_path / "decided", {"FLOW": ("fail", 1)}, [], rule_timeout=300)
    unknown = kgfv_run(tmp_path / "unknown", {"FLOW": ("error", 1)}, [])
    assert tool.run_rule_timeout(undecided) == 300 and tool.run_rule_timeout(unknown) is None
    assert not tool.verified(undecided, 1800)  # a longer timeout may decide it
    assert tool.verified(undecided, 300) and tool.verified(undecided)  # the same one would not: no loop
    assert tool.verified(decided, 1800)
    assert not tool.verified(unknown, 1800)
    assert not tool.verified(tmp_path / "missing")


class FakeANI:
    """The ANI's write path: one call per recorded change, failing where told to."""

    calls: list = []

    def __init__(self, env, topology_document=None):
        self.env = env

    def _execute_native_commands(self, node, commands):
        FakeANI.calls.append((node.name, list(commands)))
        failed = any("bad" in command for command in commands)
        result = SimpleNamespace(ok=not failed, stderr="RTNETLINK answers: Invalid argument" if failed else "",
                                 reason=None)
        return SimpleNamespace(result=result, noop=False, indeterminate=False)


def test_replay_changes_follows_the_ani_write_path(monkeypatch):
    import benchmarks.platforms.containerlab as containerlab

    monkeypatch.setattr(containerlab, "ContainerLabANI", FakeANI)
    FakeANI.calls = []
    nodes = {"wan-edge": SimpleNamespace(name="wan-edge", kind="linux"),
             "firewall": SimpleNamespace(name="firewall", kind="vyos")}
    platform = SimpleNamespace(env=SimpleNamespace(config=SimpleNamespace(nodes=nodes)), topology_document={})
    change = lambda machine, command, ok: {"operation": "update_config", "transaction_id": "t",
                                           "action": {"machine": machine, "command": command},
                                           "result": {"ok": ok}}
    replay = tool.replay_changes(platform, [
        change("firewall", "delete protocols static route 10.1.0.0/24\nset protocols static route 10.1.0.0/24 "
                           "next-hop 10.255.254.1", True),
        change("wan-edge", "tc qdisc replace dev eth2 root handle 1: htb default bad", False),
        change("wan-edge", "ip link set dev eth2 up", False),
        change("router-x", "ip link set dev eth1 up", True)])
    assert FakeANI.calls == [
        ("firewall", ["delete protocols static route 10.1.0.0/24",
                      "set protocols static route 10.1.0.0/24 next-hop 10.255.254.1"]),
        ("wan-edge", ["tc qdisc replace dev eth2 root handle 1: htb default bad"]),
        ("wan-edge", ["ip link set dev eth2 up"])]
    assert (replay["changes"], replay["replayed"], replay["same_outcome"]) == (4, 3, 2)
    # A write that failed in the episode and fails again replays as recorded; one that now succeeds does not.
    assert replay["divergent"] == [2, 3]
    assert replay["rows"][3]["error"] == "no node 'router-x' in the lab"


def test_leases_are_renewed_when_the_agent_validated_after_its_last_write():
    operations = lambda *names: {"sut_result": {"ani_operations": [
        {"operation": name, "category": "mutation" if name.startswith("update") else "validation"
         if name == "execute_validation" else "read"} for name in names]}}
    assert tool.renewed_after_last_write(operations("get_state", "update_config", "execute_validation"))
    assert not tool.renewed_after_last_write(operations("execute_validation", "update_config", "submit_result"))
    assert not tool.renewed_after_last_write(operations("get_state", "execute_validation"))
    assert not tool.renewed_after_last_write({"sut_result": {}})


def test_summary_markdown_names_the_regressions():
    parameters = {"campaign": "main01", "model": "luna", "topology": "campus_small", "sut": "langchain",
                  "cell": "reports/campaigns/main01/luna/campus_small/langchain", "layout": tool.LAYOUT_CAMPAIGN_FIRST,
                  "filters": "", "pipeline": "tool_kg_based_agentic_ai", "kgfv_repo": "/kgfv", "kgfv_commit": "abc",
                  "rule_timeout": 300, "explain": True, "git_commit": "def"}
    baseline = {"rules": {"fail": 3, "pass": 100}, "failing": ["QOS"], "warning": []}
    rows = [{"episode": "high/qos.x.high.m1", "intent": "high", "scenario_id": "qos.x.high.m1", "ok": True,
             "judge": {"success": True}, "replay": {"changes": 2, "same_outcome": 2, "divergent": []},
             "fidelity": {"available": True, "before_sut": {"devices": 15, "matching": 15, "mismatched": {}},
                          "after_sut": {"devices": 15, "matching": 14, "mismatched": {"wan-edge": {}}}},
             "convergence": {"converged": True}, "graph": {"triples": 2604},
             "kgfv": {"rules": {"fail": 4, "warn": 7, "pass": 100}},
             "against_healthy": {"rules_worse": [{"rule_id": "LOOP", "healthy": "pass", "post_repair": "fail"}],
                                 "rules_better": [], "more_findings": [], "fewer_findings": []}},
            {"episode": "high/qos.x.high.m2", "intent": "high", "scenario_id": "qos.x.high.m2", "ok": False,
             "judge": {"success": False}, "error": "RuntimeError: testbed deployment failed: boom"}]
    text = tool.summary_markdown(parameters, baseline, rows)
    assert ("| high | `qos.x.high.m1` | success | 2/2 | 15/15 | 14/15 | yes | 2604 | 4 / 7 / 0 "
            "| `LOOP` pass→fail |") in text
    assert "## Rules worse than at the healthy state" in text and "| `LOOP` | 1 | 1 |" in text
    assert "- `high/qos.x.high.m1`: devices wan-edge differ" in text
    assert "- `high/qos.x.high.m2`: RuntimeError: testbed deployment failed: boom" in text


def test_an_intent_folder_of_repeats_gives_one_episode_per_repeat(tmp_path):
    """<intent>/r1/records/, <intent>/r2/records/, … (main09): the same plate once per repeat, each its own
    episode and its own output folder, the repeats in their order (r2 before r10)."""
    cell = tmp_path / "cell"
    for repeat in ("r1", "r2", "r10"):
        write_cell(cell, f"medium/{repeat}", {"combined.a__b.m1": record("combined.a__b.m1", success=repeat != "r2")})
    (cell / "medium" / "notes.md").write_text("not a repeat")
    episodes = tool.select_episodes(cell, tool.LAYOUT_CAMPAIGN_FIRST, "campus_small", testbeds=TESTBEDS)
    assert [e.key for e in episodes] == ["medium/r1/combined.a__b.m1", "medium/r2/combined.a__b.m1",
                                         "medium/r10/combined.a__b.m1"]
    assert [(e.intent, e.repeat, e.success) for e in episodes] == [
        ("medium", "r1", True), ("medium", "r2", False), ("medium", "r10", True)]
    assert episodes[1].devices_dir == cell / "medium" / "r2" / "logs" / "devices" / "combined.a__b.m1"
    assert tool.episode_dir(tmp_path / "out", episodes[1]) == tmp_path / "out" / "medium" / "r2" / "combined.a__b.m1"
    assert tool.episode_row(episodes[1])["repeat"] == "r2"
    assert [e.key for e in tool.select_episodes(cell, tool.LAYOUT_CAMPAIGN_FIRST, "campus_small",
                                                testbeds=TESTBEDS, intents=["medium"], successes_only=True)] == [
        "medium/r1/combined.a__b.m1", "medium/r10/combined.a__b.m1"]
    assert len(tool.cell_records(cell)) == 3
    # An intent folder of records keeps its episodes without a repeat.
    write_cell(cell, "high", {"qos.x.high.m1": record("qos.x.high.m1")})
    plain = tool.select_episodes(cell, tool.LAYOUT_CAMPAIGN_FIRST, "campus_small", testbeds=TESTBEDS,
                                 intents=["high"])[0]
    assert (plain.key, plain.repeat) == ("high/qos.x.high.m1", None)
    assert tool.episode_dir(tmp_path / "out", plain) == tmp_path / "out" / "high" / "qos.x.high.m1"
