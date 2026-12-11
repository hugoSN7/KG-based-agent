"""KG_sparql_full's episodes in graph-only mode: the model changes the graph, previews what the network would receive
as often as it likes, and applies the graph once (`apply_graph_to_network`).

The harness is test_kg_sparql_full's (a scripted model, the healthy campus_small Turtle, GraphDB as an rdflib graph
behind httpx's MockTransport), with an ANI whose structured read answers campus_small's recorded device records
(tests/fixtures/campus_small_devices): the compiler judges every seat on them, as it does on the lab. The change is
firewall's eth1 taken down (`PORT_DOWN`), which the rebuilt graph shows (`builds`), and which compiles to
`set interfaces ethernet eth1 disable` on the healthy records.
"""
from __future__ import annotations

import json
from pathlib import Path

from sut.KG_sparql_full import agent as agent_module
from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    PORT_DOWN, TASK, FakeANI, KGSparqlFullAgent, KGSparqlFullConfig, answer_of, builds, call, model_replying,
    rows)
from sut.KG_sparql_full.tests.test_update_examples import replace

WRITE = call("execute_sparql_update", 0, sparql_update=PORT_DOWN)
FORWARD = "set interfaces ethernet eth1 disable"
UNDO = "delete interfaces ethernet eth1 disable"
#: A change the compiler refuses: a Linux host's forwarding follows its role, no leaf of its configuration.
LINUX_FORWARDING = replace(":Device_wan-edge", ":ipForwarding", "true", "false")


def apply(position, dry_run=None):
    return call("apply_graph_to_network", position, **({} if dry_run is None else {"dry_run": dry_run}))


def validate(position):
    return call("execute_validation", position, checks=[{"type": "public_success_criteria"}])


def submit(position, status="completed"):
    return call("submit_result", position, status=status, summary="x")


class LabANI(FakeANI):
    """FakeANI whose transaction answers each change it is sent, and can fail or refuse one."""

    def __init__(self, *, fail: bool = False, refuse: bool = False, no_records: bool = False) -> None:
        super().__init__()
        self.fail, self.refuse, self.no_records = fail, refuse, no_records

    def dispatch(self, operation, arguments, *, task=None):
        if operation == "get_running_config" and self.no_records:
            self.calls.append((operation, arguments))
            return {"ok": False, "operation": operation, "error": "the lab did not answer"}
        if operation == "update_config":
            self.calls.append((operation, arguments))
            if self.refuse:
                return {"ok": False, "operation": operation, "dispatched": False,
                        "error": "ANI interaction limit reached"}
            changes = [{"target": change["target"], "commands": change["commands"], "reason": change.get("reason"),
                        "result": {"ok": not self.fail, "safe": True, "stderr": "rejected" if self.fail else ""}}
                       for change in arguments["changes"]]
            # A first change that landed, so that the failure has something to compensate.
            if self.fail:
                changes = [{**changes[0], "result": {"ok": True, "safe": True}},
                           {**changes[0], "result": {"ok": False, "safe": True, "stderr": "rejected"}}]
            return {"ok": not self.fail, "operation": operation, "transaction_id": "ani_tx_1", "changes": changes,
                    "rollback_available": self.fail, "indeterminate": False}
        if operation == "rollback_config":
            self.calls.append((operation, arguments))
            return {"ok": True, "operation": operation, "transaction_id": arguments["transaction_id"],
                    "changes": [{"target": "firewall", "commands": [UNDO], "result": {"ok": True}}]}
        return super().dispatch(operation, arguments, task=task)

    def sent(self, operation):
        return [arguments for name, arguments in self.calls if name == operation]


def episode(tmp_path, store, index, *messages, ani=None, **config):
    config.setdefault("shacl", False)
    ani = ani or LabANI()
    model = model_replying(*messages)
    agent = KGSparqlFullAgent(KGSparqlFullConfig(artifact_directory=str(tmp_path), **config), ani=ani, model=model,
                              graphdb=store.client(), index=index)
    return json.loads(agent.invoke(json.dumps(TASK))), model, ani


def own(report, operation):
    return [row for row in rows(report, operation) if not row.get("source")]


def test_write_preview_apply_rebuild_validate_submit(tmp_path, store, words_index, builds):
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1, dry_run=True), apply(2),
                                 validate(3), submit(4))
    preview = json.loads(answer_of(model, 2, 1))
    assert preview["ok"] is True and preview["dry_run"] is True and preview["applied"] is False
    [change] = preview["payload"]["changes"]
    assert (change["target"], change["commands"], change["rollback_commands"]) == ("firewall", [FORWARD], [UNDO])
    assert preview["devices"] == ["firewall"] and "Nothing was sent" in preview["next"]
    applied = json.loads(answer_of(model, 3, 2))
    assert applied["ok"] is True and applied["applied"] is True and applied["transaction_id"] == "ani_tx_1"
    assert applied["changes"] == [{"target": "firewall", "commands": [FORWARD], "ok": True}]
    assert "execute_validation" in applied["next"]
    # One transaction reached the ANI, exactly what the preview showed.
    [payload] = ani.sent("update_config")
    assert payload == preview["payload"]
    # The preview is the model's call that sent nothing; the application is its one change to the network.
    first, second = own(report, "apply_graph_to_network")
    assert first["category"] == "tool" and "dispatched" not in first and first["arguments"] == {"dry_run": True}
    assert second["category"] == "mutation" and second["ok"] is True and second["arguments"] == {"dry_run": False}
    assert second["transaction_id"] == "ani_tx_1"
    # Each apply read the devices afresh on its own behalf, filed before it.
    refreshes = [row for row in report["ani_operations"] if row.get("source") == "apply_evidence_refresh"]
    assert len(refreshes) == 2 and all(row["operation"] == "get_running_config" for row in refreshes)
    assert report["execution"]["mutations"] == 1
    [device_change] = report["device_changes"]
    assert device_change["action"]["machine"] == "firewall" and device_change["action"]["command"] == FORWARD
    # The graph was rebuilt after the application, and the validation after it backs the completion.
    [rebuild] = report["execution"]["knowledge_graph_after_changes"]
    index = report["ani_operations"].index(second)
    assert rebuild["after"] == [{"operation": "apply_graph_to_network", "index": index}]
    assert report["status"] == "completed" and report["verified"] is True
    record = report["graph_apply"]
    assert (record["calls"], record["dry_runs"], record["outcomes"]) == (2, 1, {"applied": 1, "previewed": 1})
    assert record["one_shot"]["used"] is True and record["one_shot"]["outcome"] == "applied"
    assert record["one_shot"]["transaction_id"] == "ani_tx_1" and record["one_shot"]["edit"] == 1
    assert report["graph_tool_access"]["graph_only"] is True and report["graph_tool_access"]["apply_tool"] is True
    graphs = report["scenario_graphs"]
    assert graphs["applied"].endswith(".edit_001") and graphs["edits"] == [graphs["applied"]]
    assert graphs["rebuilt"] == [rebuild["directory"]]


def test_the_validation_before_the_first_query_says_what_fails_and_costs_nothing(tmp_path, store, words_index, builds):
    """The prompt's first step (3.2.0): the network is measured before any change. Its failure neither uses the one
    application nor stands against the completion the second validation backs."""
    pairs = [{"source": "host-access-3", "destination": "web-dmz", "destination_ip": "172.16.1.80", "success": False}]

    class FailingUntilApplied(LabANI):
        def dispatch(self, operation, arguments, *, task=None):
            if operation == "execute_validation" and not self.sent("update_config"):
                self.calls.append((operation, arguments))
                return {"ok": False, "operation": operation, "checks": [
                    {"type": "public_success_criteria", "passed": False, "checks": [
                        {"type": "lab_connectivity", "passed": False, "connectivity": pairs}]}]}
            return super().dispatch(operation, arguments, task=task)

    queries = [call("execute_sparql_query", number, sparql_query=f"SELECT ?d WHERE {{ ?d a :Device }} LIMIT {number}")
               for number in range(1, 13)]
    write = call("execute_sparql_update", 13, sparql_update=PORT_DOWN)
    report, model, ani = episode(tmp_path, store, words_index, validate(0), *queries, write, apply(14), validate(15),
                                 submit(16), ani=FailingUntilApplied())
    # The model reads the pairs, and still has them whole past the ten reads kept: a validation is no read.
    assert "host-access-3" in answer_of(model, 1, 0) and answer_of(model, 14, 0) == answer_of(model, 1, 0)
    assert json.loads(answer_of(model, 14, 1)).get("elided") is True
    assert [row["ok"] for row in own(report, "execute_validation")] == [False, True]
    assert len(ani.sent("update_config")) == 1 and report["graph_apply"]["one_shot"]["outcome"] == "applied"
    assert report["status"] == "completed" and report["verified"] is True


def test_a_second_application_and_a_write_after_it_are_refused(tmp_path, store, words_index, builds):
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), apply(2),
                                 call("execute_sparql_update", 3, sparql_update=PORT_DOWN.replace('"down"', '"up"')),
                                 submit(4, "failed"))
    again = json.loads(answer_of(model, 3, 2))
    assert again["ok"] is False and again["dispatched"] is False and "applies its graph once" in again["error"]
    write = json.loads(answer_of(model, 4, 3))
    assert write["kind"] == "applied" and write["dispatched"] is False
    assert len(ani.sent("update_config")) == 1
    second = own(report, "apply_graph_to_network")[1]
    assert second["category"] == "tool" and second["dispatched"] is False
    assert second["graph_apply"]["outcome"] == "already_applied"
    assert report["graph_apply"]["outcomes"] == {"already_applied": 1, "applied": 1}


def test_a_compiler_refusal_sends_nothing_and_keeps_the_application(tmp_path, store, words_index, builds):
    undo_forwarding = replace(":Device_wan-edge", ":ipForwarding", "false", "true")
    report, model, ani = episode(tmp_path, store, words_index,
                                 call("execute_sparql_update", 0, sparql_update=LINUX_FORWARDING), apply(1),
                                 call("execute_sparql_update", 2, sparql_update=undo_forwarding),
                                 call("execute_sparql_update", 3, sparql_update=PORT_DOWN), apply(4),
                                 submit(5, "failed"))
    refused = json.loads(answer_of(model, 2, 1))
    assert refused["ok"] is False and refused["dispatched"] is False and refused["error"].startswith("Nothing was sent")
    [problem] = refused["problems"]
    assert problem["kind"] == "not_expressible" and problem["nodes"] == [":Device_wan-edge"]
    assert "not a leaf this compiler writes" in problem["problem"]
    assert problem["your_edits"][0]["changed"] == {":ipForwarding": {"was": "true", "now": "false"}}
    # The problem is stated; what to do instead is not.
    assert "unrepresentable" not in refused
    row = own(report, "apply_graph_to_network")[0]
    assert row["category"] == "tool" and row["dispatched"] is False and row["unrepresentable"]
    assert row["graph_apply"]["kinds"] == {"not_expressible": 1}
    # The application was not used: the next one, of a change the compiler writes, is sent.
    applied = json.loads(answer_of(model, 5, 4))
    assert applied["ok"] is True and len(ani.sent("update_config")) == 1
    assert report["graph_apply"]["outcomes"] == {"applied": 1, "compiler_refused": 1}


def test_a_device_failure_is_compensated_and_uses_the_application(tmp_path, store, words_index, builds):
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), apply(2), submit(3, "failed"),
                                 ani=LabANI(fail=True))
    failed = json.loads(answer_of(model, 2, 1))
    assert failed["ok"] is False and failed["applied"] is False and "rejected" in failed["error"]
    assert failed["graph_plan"]["rolled_back"] is True and failed["rollback"]["ok"] is True
    assert "rolled back" in failed["next"]
    assert ani.sent("rollback_config") == [{"transaction_id": "ani_tx_1"}]
    apply_row = own(report, "apply_graph_to_network")[0]
    assert apply_row["category"] == "mutation" and apply_row["ok"] is False
    # The compensation is the subject's own row, right after the application it undid.
    index = report["ani_operations"].index(apply_row)
    compensation = report["ani_operations"][index + 1]
    assert compensation["operation"] == "rollback_config" and compensation["source"] == "apply_compensation_rollback"
    assert [change["operation"] for change in report["device_changes"]] == [
        "update_config", "update_config", "rollback_config"]
    assert report["graph_apply"]["one_shot"]["outcome"] == "device_failed"
    assert json.loads(answer_of(model, 3, 2))["error"].startswith("Nothing was sent: the graph was applied")


def test_an_ani_refusal_does_not_use_the_application(tmp_path, store, words_index, builds):
    report, model, _ani = episode(tmp_path, store, words_index, WRITE, apply(1), submit(2, "failed"),
                                  submit(3, "failed"), ani=LabANI(refuse=True))
    answer = json.loads(answer_of(model, 2, 1))
    assert answer["dispatched"] is False and "interaction limit" in answer["error"]
    assert report["graph_apply"]["one_shot"]["used"] is False
    assert report["graph_apply"]["outcomes"] == {"ani_refused": 1} and report["device_changes"] == []
    assert report["execution"]["knowledge_graph_after_changes"] == []


def test_devices_that_cannot_be_read_refuse_the_apply_before_it_compiles(tmp_path, store, words_index, builds):
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), submit(2, "failed"),
                                 submit(3, "failed"), ani=LabANI(no_records=True))
    answer = json.loads(answer_of(model, 2, 1))
    assert answer["dispatched"] is False and "could not be read" in answer["error"]
    assert ani.sent("update_config") == [] and report["graph_apply"]["outcomes"] == {"evidence_failed": 1}
    [refresh] = [row for row in report["ani_operations"] if row.get("source") == "apply_evidence_refresh"]
    assert refresh["ok"] is False


def test_an_apply_before_any_write_and_a_dry_run_send_nothing(tmp_path, store, words_index, builds):
    report, model, ani = episode(tmp_path, store, words_index, apply(0), WRITE, apply(2, dry_run=True),
                                 submit(3, "failed"), submit(4, "failed"))
    assert "no write was kept" in json.loads(answer_of(model, 1, 0))["error"]
    assert ani.sent("update_config") == []
    assert report["graph_apply"]["outcomes"] == {"not_edited": 1, "previewed": 1}
    assert report["execution"]["knowledge_graph_after_changes"] == []


def submission_answer(model, turn, position):
    """A submission's answer, inside the envelope the ANI's answers come in."""
    answer = json.loads(answer_of(model, turn, position))
    return json.loads(answer["data"]) if isinstance(answer.get("data"), str) else answer


def test_a_submission_with_changes_never_applied_is_sent_back_once(tmp_path, store, words_index, builds):
    report, model, _ani = episode(tmp_path, store, words_index, WRITE, submit(1, "failed"), submit(2, "failed"))
    pushed = submission_answer(model, 2, 1)
    assert pushed["submitted"] is False and "never applied" in pushed["error"]
    assert "apply_graph_to_network" in pushed["error"] and "rollback_config" not in pushed["error"]
    assert report["graph_apply"]["unapplied_pushback"]["pending"] == 1
    assert report["execution"]["termination"]["via"] == "submit_result" and report["status"] == "failed"


def test_after_the_application_a_submission_is_never_sent_back(tmp_path, store, words_index, builds):
    """v2 sends no submission back: once the graph is applied, a completion without a validation after it is
    taken as it is, and the record says it is not verified."""
    report, _model, _ani = episode(tmp_path, store, words_index, WRITE, apply(1), submit(2))
    assert report["execution"]["termination"]["via"] == "submit_result"
    assert report["graph_apply"]["unapplied_pushback"] is None
    assert report["verified"] is False


def test_a_graph_changed_on_disk_after_its_seal_is_not_applied(tmp_path, store, words_index, builds, monkeypatch):
    """The edited graph's file changes while the apply compiles (between the read of its sealed bytes and the
    payload): nothing is sent, and the application is not used."""
    original = agent_module.KGSparqlFullANIAdapter._apply_evidence

    def tampering(self):
        edited = Path(self.working.directory) / "graph.ttl"
        edited.write_text(edited.read_text() + "\n# changed\n")
        return original(self)

    monkeypatch.setattr(agent_module.KGSparqlFullANIAdapter, "_apply_evidence", tampering)
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), submit(2, "failed"),
                                 submit(3, "failed"))
    answer = json.loads(answer_of(model, 2, 1))
    assert answer["dispatched"] is False and "changed after it was sealed" in answer["error"]
    assert ani.sent("update_config") == [] and report["graph_apply"]["one_shot"]["used"] is False
    assert report["graph_apply"]["outcomes"] == {"error": 1}


def test_the_tool_and_its_description(tmp_path):
    description = agent_module.GRAPH_DESCRIPTIONS["apply_graph_to_network"]
    assert "dry_run=true" in description and "once an episode" in description
    adapter = agent_module.KGSparqlFullANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    [tool] = [item for item in adapter.tools() if item.name == "apply_graph_to_network"]
    assert tool.args_schema.model_validate({}).dry_run is False
    assert tool.args_schema.model_validate({"dry_run": "true"}).dry_run is True
