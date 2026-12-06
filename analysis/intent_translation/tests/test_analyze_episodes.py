"""analyze_episodes.py: the labels it derives from a record and the bilan it writes, on made-up records."""
from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("intent_translation_analyze", HERE / "analyze_episodes.py")
analyze = importlib.util.module_from_spec(_spec)
sys.modules["intent_translation_analyze"] = analyze
_spec.loader.exec_module(analyze)


def op(name: str, category: str, ok: bool = True, error: str | None = None, **arguments) -> dict:
    return {"operation": name, "category": category, "ok": ok, "error": error, "arguments": arguments or None,
            "duration_seconds": 1.0}


def turn(tools: list[str], operations: list[int], seconds: float = 10.0) -> dict:
    return {"tool_calls": tools, "operations": operations, "seconds": seconds, "kind": "tool_calls"}


def record(*, success=True, status="completed", conclusion="completed", cause="own_conclusion", repair=True,
           preservation=True, converged=True, verified=True, ops=(), turns=(), fault=("wan-edge",),
           changed=("wan-edge",), without_change=False, scenario="connectivity.disable_interface.high.m1") -> dict:
    return {
        "scenario": {"id": scenario},
        "metrics": {"success": success, "phase_passed": {"repair": repair, "preservation": preservation},
                    "converged": converged, "sut_completed": status == "completed", "sut_verified": verified,
                    "repair_without_change": without_change},
        "sut_result": {
            "status": status,
            "final_response": {"status": conclusion, "diagnosis": "wan-edge eth2 was down"} if conclusion else None,
            "ani_operations": list(ops),
            "execution": {"termination": {"cause": cause}, "model_turns": list(turns), "elapsed_seconds": 100.0,
                          "token_usage": {"input_tokens": 9, "output_tokens": 1, "total_tokens": 10}},
        },
        "device_configurations": {"changes": {"healthy_to_before_sut": {d: {} for d in fault},
                                              "before_sut_to_after_sut": {d: {} for d in changed}}},
    }


CELL = {"model": "m", "topology": "campus_x", "sut": "langchain", "intent": "high"}


def row_of(rec: dict, cell: dict = CELL) -> dict:
    return analyze.analyse(rec, cell, None)[0]


@pytest.mark.parametrize("kwargs, label", [
    ({}, "success"),
    ({"success": False, "status": "failed", "conclusion": None, "cause": "budget"}, "budget_exhausted"),
    ({"success": False, "status": "failed", "conclusion": None, "cause": "context_window"},
     "context_window_exceeded"),
    ({"success": False, "status": "failed", "conclusion": "failed"}, "declared_failed"),
    ({"success": False, "repair": False, "verified": False}, "declared_completed_fault_remains"),
    ({"success": False, "preservation": False}, "declared_completed_broke_other_path"),
    ({"success": False, "converged": False}, "not_converged"),
    ({"success": False, "verified": False}, "declared_completed_unverified"),
])
def test_outcome_labels(kwargs, label):
    assert analyze.outcome(record(**kwargs)) == label


def test_the_reads_a_tool_makes_itself_are_not_the_agents():
    ops = [op("get_topology", "read"),                      # before the first turn, the harness's
           op("build_knowledge_graph", "graph_build"),
           op("get_running_config", "read"), op("apply_graph_to_network", "tool"),      # compile and preview
           op("get_running_config", "read"), op("apply_graph_to_network", "mutation"),  # sent
           op("execute_validation", "validation"), op("submit_result", "submission")]
    turns = [turn(["build_knowledge_graph"], [2]), turn(["apply_graph_to_network"], [3, 4]),
             turn(["apply_graph_to_network"], [5, 6]), turn(["execute_validation"], [7]),
             turn(["submit_result"], [8])]
    row = row_of(record(ops=ops, turns=turns), {**CELL, "sut": "kg_constraint_graph_only"})
    assert row["device_reads"] == 0
    assert row["live_writes"] == 1 and row["how"] == "single_write"
    assert row["trajectory"] == "K P W V S" and row["phases"] == "EMWCS"
    assert row["first_write_seconds"] == 35.0  # three turns of 10 s and five operations of 1 s, not the harness's


def test_a_write_after_a_failed_check_is_a_retry():
    ops = [op("update_config", "mutation", changes=[{"target": "wan-edge"}]),
           op("execute_validation", "validation", ok=False),
           op("update_config", "mutation", changes=[{"target": "wan-edge"}]),
           op("execute_validation", "validation"), op("submit_result", "submission")]
    turns = [turn([o["operation"]], [i]) for i, o in enumerate(ops, 1)]
    row = row_of(record(ops=ops, turns=turns))
    assert row["writes_after_failed_check"] == 1 and row["repeated_writes"] == 1
    assert row["how"] == "several_writes" and row["public_checks_failed"] == 1


def test_two_writes_with_a_passing_check_between_are_no_retry():
    ops = [op("update_object", "mutation", node="web-dmz", kind="interface"),
           op("execute_validation", "validation"),
           op("update_object", "mutation", node="srv-site", kind="route"),
           op("submit_result", "submission")]
    turns = [turn([o["operation"]], [i]) for i, o in enumerate(ops, 1)]
    row = row_of(record(ops=ops, turns=turns))
    assert row["writes_after_failed_check"] == 0
    assert row["repeated_writes"] == 0  # update_object names its device in `node`


def test_a_rejected_write_before_the_only_one():
    ops = [op("update_config", "mutation", ok=False, error="failed backend safety preflight"),
           op("update_config", "mutation", changes=[{"target": "wan-edge"}]), op("submit_result", "submission")]
    turns = [turn([o["operation"]], [i]) for i, o in enumerate(ops, 1)]
    assert row_of(record(ops=ops, turns=turns))["how"] == "single_write_after_rejections"


@pytest.mark.parametrize("kwargs, located, left", [
    ({"success": False, "status": "failed", "conclusion": "failed", "repair": False, "changed": ()},
     "no_change", "fault_remains"),
    ({"success": False, "status": "failed", "conclusion": "failed", "repair": False, "changed": ("firewall",)},
     "other_devices_only", "fault_remains"),
    ({"success": False, "status": "failed", "conclusion": "failed", "changed": (), "without_change": True},
     "no_change", "passed_without_change"),
    ({"fault": ()}, "fault_not_visible", "repaired"),
])
def test_what_was_left(kwargs, located, left):
    row = row_of(record(**kwargs))
    assert (row["located"], row["network_left"]) == (located, left)


def test_errors_lose_identifiers_addresses_and_hosts():
    text = analyze.error_class("get_node names http://example.org/onto#L3Address_10_0_1_1, which no graph answer "
                               "has shown you yet. 10.0.1.1/24 via api.example.net:8443 tx ani_tx_440e35ef7f9c771e")
    assert "http" not in text and "10.0.1.1" not in text and "8443" not in text and "440e35ef" not in text
    assert text.startswith("get_node names <iri>, which no graph answer")


def test_the_campaign_bilan(tmp_path, monkeypatch):
    monkeypatch.setattr(analyze, "CAMPAIGNS", tmp_path)
    for sut, success in (("kg_constraint_graph_only", True), ("langchain", False)):
        folder = tmp_path / "c" / "m" / "campus_small" / sut / "high" / "records"
        folder.mkdir(parents=True)
        rec = record(success=success, status="completed" if success else "failed",
                     conclusion="completed" if success else "failed")
        (folder / "connectivity.disable_interface.high.m1.json").write_text(json.dumps(rec))
    out = tmp_path / "out"
    assert analyze.main(["--campaign", "c", "--no-figures", "--out", str(out)]) == 0
    text = (out / "bilan_intent_translation.md").read_text()
    assert text.startswith("# Intent translation report, campaign c")
    assert "| m | 1 | 1 | 0 | 1.00 | 0 | 0 | 0 | 1.00 |" in text  # the paired table
    assert "—" not in text and "–" not in text
    rows = (out / "episodes.csv").read_text().splitlines()
    assert len(rows) == 3 and rows[0].startswith("model,topology,sut,intent,scenario")
    with gzip.open(out / "steps.csv.gz", "rt") as f:
        assert f.readline().startswith("model,topology,sut,intent,scenario,step")


def test_three_subjects_are_compared_two_by_two(tmp_path, monkeypatch):
    monkeypatch.setattr(analyze, "CAMPAIGNS", tmp_path)
    for sut, success in (("a_sut", True), ("b_sut", False), ("c_sut", True)):
        folder = tmp_path / "c" / "m" / "campus_small" / sut / "medium" / "records"
        folder.mkdir(parents=True)
        rec = record(success=success, status="completed" if success else "failed",
                     conclusion="completed" if success else "failed")
        (folder / "connectivity.disable_interface.medium.m1.json").write_text(json.dumps(rec))
    out = tmp_path / "out"
    assert analyze.main(["--campaign", "c", "--no-figures", "--out", str(out)]) == 0
    text = (out / "bilan_intent_translation.md").read_text()
    assert "## The agents on the same episodes, two by two" in text
    for first, second in (("a_sut", "b_sut"), ("a_sut", "c_sut"), ("b_sut", "c_sut")):
        assert f"`{first}` against `{second}`" in text
    assert "| m | 1 | 1 | 0 | 1.00 | 0 | 0 | 0 | 1.00 |" in text  # a against b
    assert "| m | 1 | 0 | 0 | 1.00 | 1 | 0 | 0 | 1.00 |" in text  # a against c, both repaired
    out_pair = tmp_path / "pair"
    assert analyze.main(["--campaign", "c", "--no-figures", "--out", str(out_pair), "--pair", "c_sut", "a_sut"]) == 0
    text = (out_pair / "bilan_intent_translation.md").read_text()
    assert "## The two agents on the same episodes" in text and "against" not in text.split("## Failures")[0]


# --- a fault on a DHCP client, replayed without the lease renewal ------------------------------------------------

def snapshot(*, address="172.16.1.10/24", up=True, default="default via 172.16.1.254 dev eth1") -> str:
    flags = "BROADCAST,MULTICAST,UP,LOWER_UP" if up else "BROADCAST,MULTICAST"
    lines = [f"1013: eth1@if1012: <{flags}> mtu 1500 qdisc noqueue state {'UP' if up else 'DOWN'} group default ",
             "    link/ether 02:00:00:00:01:10 brd ff:ff:ff:ff:ff:ff link-netnsid 1"]
    lines += [f"    inet {address} scope global eth1", "       valid_lft forever preferred_lft forever"] if address else []
    lines += [default] if default else []
    lines += ["qdisc noqueue 0: root refcnt 2 "]
    return "\n".join(lines) + "\n"


def client_fault(tmp_path, before: str, changes: list[tuple[str, str, bool]], clients=("sftp-dmz",)) -> dict:
    """The row of an episode whose fault is on sftp-dmz, with these (device, command, ok) applied changes."""
    device = tmp_path / "sftp-dmz"
    device.mkdir(exist_ok=True)
    (device / "healthy.txt").write_text(snapshot())
    (device / "before_sut.txt").write_text(before)
    rec = record(fault=("sftp-dmz",), changed=("sftp-dmz",), scenario="connectivity.remove_ip.m3")
    rec["convergence_result"] = {"lease_renewal": {"clients": [{"client": c, "ok": True} for c in clients]}}
    rec["sut_result"]["device_changes"] = [
        {"action": {"machine": d, "command": c}, "result": {"ok": ok}} for d, c, ok in changes]
    return analyze.analyse(rec, CELL, None, tmp_path)[0]


WRONG_SUBNET = snapshot(address="192.0.2.10/24", default=None)  # remove_ip m3: the kernel dropped the default route


@pytest.mark.parametrize("changes, replay, missing", [
    ([("sftp-dmz", "ip address replace 172.16.1.10/24 dev eth1", True)], "not_restored", "default_route"),
    ([("sftp-dmz", "ip address del 192.0.2.10/24 dev eth1", True),
      ("sftp-dmz", "ip address add 172.16.1.10/24 dev eth1", True),
      ("sftp-dmz", "ip route replace default via 172.16.1.254 dev eth1", True)], "restored", ""),
    ([("sftp-dmz", "ip address replace 172.16.1.10/24 dev eth1", True),
      ("sftp-dmz", "ip route replace default via 172.16.1.254", True)], "restored_extra_address", ""),
    # a gateway outside every connected subnet is refused, so the route sent before the address is lost
    ([("sftp-dmz", "ip route replace default via 172.16.1.254 dev eth1", True),
      ("sftp-dmz", "ip address replace 172.16.1.10/24 dev eth1", True)], "not_restored", "default_route"),
    # a change the ANI refused is not replayed
    ([("sftp-dmz", "ip address replace 172.16.1.10/24 dev eth1", True),
      ("sftp-dmz", "ip route add default via 172.16.1.254 dev eth1", False)], "not_restored", "default_route"),
    ([("firewall", "set protocols static route 172.16.1.0/24 next-hop 10.255.254.1", True)],
     "no_write_on_fault_device", ""),
    ([("sftp-dmz", "udhcpc -i eth1", True)], "unparsed", ""),
])
def test_a_fault_on_a_dhcp_client_is_replayed_without_the_renewal(tmp_path, changes, replay, missing):
    row = client_fault(tmp_path, WRONG_SUBNET, changes)
    assert (row["client_fault_replay"], row["client_fault_missing"]) == (replay, missing)


def test_a_link_brought_back_up_does_not_bring_back_the_default_route(tmp_path):
    down = snapshot(up=False, default=None)  # disable_interface m2: the routes went with the link
    row = client_fault(tmp_path, down, [("sftp-dmz", "ip link set dev eth1 up", True)])
    assert (row["client_fault_replay"], row["client_fault_missing"]) == ("not_restored", "default_route")


def test_a_fault_off_the_dhcp_clients_is_not_replayed(tmp_path):
    row = client_fault(tmp_path, WRONG_SUBNET, [("sftp-dmz", "ip address replace 172.16.1.10/24 dev eth1", True)],
                       clients=("host-access-1",))
    assert (row["client_fault_replay"], row["client_fault_missing"]) == ("", "")


def test_the_bilan_counts_the_successes_the_renewal_completed(tmp_path, monkeypatch):
    monkeypatch.setattr(analyze, "CAMPAIGNS", tmp_path)
    scenario = "connectivity.remove_ip.m3"
    command = "ip address replace 172.16.1.10/24 dev eth1"  # the address back, not the default route
    for sut in ("kg_constraint_graph_only", "langchain"):
        cell = tmp_path / "c" / "m" / "campus_small" / sut / "high"
        (cell / "records").mkdir(parents=True)
        device = cell / "logs" / "devices" / scenario / "sftp-dmz"
        device.mkdir(parents=True)
        (device / "healthy.txt").write_text(snapshot())
        (device / "before_sut.txt").write_text(WRONG_SUBNET)
        rec = record(fault=("sftp-dmz",), changed=("sftp-dmz",), scenario=scenario)
        rec["convergence_result"] = {"lease_renewal": {"clients": [{"client": "sftp-dmz", "ok": True}]}}
        rec["sut_result"]["device_changes"] = [{"action": {"machine": "sftp-dmz", "command": command},
                                                "result": {"ok": True}}]
        (cell / "records" / f"{scenario}.json").write_text(json.dumps(rec))
    out = tmp_path / "out"
    assert analyze.main(["--campaign", "c", "--no-figures", "--out", str(out)]) == 0
    text = (out / "bilan_intent_translation.md").read_text()
    assert "### The judge's lease renewal" in text
    assert "| m | langchain | 1 | 1 | 0 | 0 | 1 | 0 | 1 of 1 | 0 of 1 |" in text
    assert "| connectivity.remove_ip | m3 | default route | 2 |" in text
    assert "—" not in text and "–" not in text
