"""KG_sparql_full's episodes in graph-only mode: the model changes the graph, previews what the network would receive
as often as it likes, and applies the graph (`apply_graph_to_network`); when the validation after an application shows
the fault is still there, it changes the graph rebuilt from the devices and applies again, up to `max_applications`.

The harness is test_kg_sparql_full's (a scripted model, the healthy campus_small Turtle, GraphDB as an rdflib graph
behind httpx's MockTransport), with an ANI whose structured read answers campus_small's recorded device records
(tests/fixtures/campus_small_devices): the compiler judges every seat on them, as it does on the lab. The change is
firewall's eth1 taken down (`PORT_DOWN`), which the rebuilt graph shows (`builds`), and which compiles to
`set interfaces ethernet eth1 disable` on the healthy records; a second application takes eth2 down (`ETH2_DOWN`).
"""
from __future__ import annotations

import json
from pathlib import Path

from sut.KG_sparql_full import agent as agent_module
from langchain_core.messages import AIMessage

from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    PORT_DOWN, TASK, FakeANI, KGSparqlFullAgent, KGSparqlFullConfig, answer_of, builds, call, model_replying,
    rows, sent)
from sut.KG_sparql_full.tests.test_update_examples import replace

WRITE = call("execute_sparql_update", 0, sparql_update=PORT_DOWN)
FORWARD = "set interfaces ethernet eth1 disable"
UNDO = "delete interfaces ethernet eth1 disable"
#: A second change, made on the graph rebuilt after the first application (which shows eth1 down).
ETH2_DOWN = PORT_DOWN.replace("firewall_eth1", "firewall_eth2")
ETH2_FORWARD = "set interfaces ethernet eth2 disable"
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
    applications = record["applications"]
    assert (applications["limit"], applications["used"]) == (agent_module.MAX_APPLICATIONS, 1)
    [sent] = applications["sent"]
    assert (sent["number"], sent["outcome"], sent["transaction_id"], sent["round"], sent["edit"]) == (
        1, "applied", "ani_tx_1", 0, 1)
    assert sent["changed_network"] is True and sent["index"] == index
    assert applied["applications_left"] == agent_module.MAX_APPLICATIONS - 1
    assert report["graph_tool_access"]["graph_only"] is True and report["graph_tool_access"]["apply_tool"] is True
    graphs = report["scenario_graphs"]
    [edited] = graphs["applied"]
    assert edited.endswith(".edit_001") and graphs["edits"] == [edited] and sent["directory"] == edited
    assert sent["compared_with"] == graphs["initial"]
    assert graphs["rebuilt"] == [rebuild["directory"]]
    # The graph rebuilt after the application is the model's copy now: the record names it as the second round's.
    assert report["graph_writes"]["started_from"] == [graphs["initial"], rebuild["directory"]]
    assert [item["round"] for item in report["graph_writes"]["edits"]] == [0]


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
    assert len(ani.sent("update_config")) == 1
    assert [item["outcome"] for item in report["graph_apply"]["applications"]["sent"]] == ["applied"]
    assert report["status"] == "completed" and report["verified"] is True


def test_a_second_application_repairs_what_the_first_did_not(tmp_path, store, words_index, builds):
    """The first application takes eth1 down; the validation after it fails; the model changes the graph rebuilt from
    the devices and applies again. The second transaction carries the second change alone: it is compared with the
    rebuilt graph, which already has the first."""
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), validate(2),
                                 call("execute_sparql_update", 3, sparql_update=ETH2_DOWN), apply(4), validate(5),
                                 submit(6))
    first = json.loads(answer_of(model, 2, 1))
    assert first["ok"] is True and first["applications_left"] == 2 and "apply again" in first["next"]
    # The message after the rebuild says the rebuilt graph is the model's now.
    rebuilt = [content for kind, content, _id in sent(model, 2) if kind == "human" and agent_module.RESTARTED in content]
    assert len(rebuilt) == 1 and "2 application(s) left" in rebuilt[0]
    written = json.loads(answer_of(model, 4, 3))
    assert written["ok"] is True and written["edit"] == 1
    assert written["pending"] == [{"node": ":L1Interface_firewall_eth2", "change": "modified",
                                   "predicates": [":interfaceAdminStatus"]}]
    second = json.loads(answer_of(model, 5, 4))
    assert second["ok"] is True and second["applications_left"] == 1
    assert [change["commands"] for payload in ani.sent("update_config") for change in payload["changes"]] == [
        [FORWARD], [ETH2_FORWARD]]
    record = report["graph_apply"]
    assert record["outcomes"] == {"applied": 2} and record["applications"]["used"] == 2
    one, two = record["applications"]["sent"]
    graphs = report["scenario_graphs"]
    assert one["compared_with"] == graphs["initial"] and two["compared_with"] == graphs["rebuilt"][0]
    assert (two["round"], two["edit"]) == (1, 1) and len(graphs["rebuilt"]) == 2
    assert graphs["applied"] == [one["directory"], two["directory"]] == graphs["edits"]
    assert [item["round"] for item in report["graph_writes"]["edits"]] == [0, 1]
    assert report["execution"]["mutations"] == 2
    assert report["status"] == "completed" and report["verified"] is True


def test_an_application_waits_for_a_validation_of_the_one_before(tmp_path, store, words_index, builds):
    """The model applies again without checking the first: refused, nothing sent, no application used. A preview is
    not held back."""
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1),
                                 call("execute_sparql_update", 2, sparql_update=ETH2_DOWN), apply(3, dry_run=True),
                                 apply(4), validate(5), apply(6), submit(7, "failed"))
    assert json.loads(answer_of(model, 4, 3))["ok"] is True
    waiting = json.loads(answer_of(model, 5, 4))
    assert waiting["dispatched"] is False and "no execute_validation has checked the network" in waiting["error"]
    assert json.loads(answer_of(model, 7, 6))["ok"] is True
    assert len(ani.sent("update_config")) == 2
    assert report["graph_apply"]["outcomes"] == {"applied": 2, "not_validated": 1, "previewed": 1}
    assert report["graph_apply"]["applications"]["used"] == 2


def test_the_applications_end_at_the_limit(tmp_path, store, words_index, builds):
    """`max_applications`=1 is the one application of 3.x: past it, an apply and a write are refused."""
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), validate(2), apply(3),
                                 call("execute_sparql_update", 4, sparql_update=ETH2_DOWN), submit(5, "failed"),
                                 max_applications=1)
    first = json.loads(answer_of(model, 2, 1))
    assert first["applications_left"] == 0 and agent_module.NONE_LEFT in first["next"]
    again = json.loads(answer_of(model, 4, 3))
    assert again["ok"] is False and again["dispatched"] is False
    assert "every application of this episode was made (1" in again["error"]
    write = json.loads(answer_of(model, 5, 4))
    assert write["kind"] == "applied" and write["dispatched"] is False
    assert len(ani.sent("update_config")) == 1
    second = own(report, "apply_graph_to_network")[1]
    assert second["category"] == "tool" and second["dispatched"] is False
    assert second["graph_apply"]["outcome"] == "already_applied"
    assert report["graph_apply"]["outcomes"] == {"already_applied": 1, "applied": 1}
    assert report["graph_apply"]["applications"] == {"limit": 1, "used": 1,
                                                     "sent": report["graph_apply"]["applications"]["sent"]}
    # Nothing left to apply: the submission is not sent back.
    assert report["graph_apply"]["unapplied_pushback"] is None


def test_a_write_in_the_turn_of_the_application_waits_for_the_rebuild(tmp_path, store, words_index, builds):
    """Two calls in one turn: the write after the application finds the graph sealed until the rebuild."""
    both = AIMessage(content="", tool_calls=[
        {"name": "apply_graph_to_network", "args": {}, "id": "c1", "type": "tool_call"},
        {"name": "execute_sparql_update", "args": {"sparql_update": ETH2_DOWN}, "id": "c2", "type": "tool_call"}])
    report, model, ani = episode(tmp_path, store, words_index, WRITE, both, submit(3, "failed"))
    assert json.loads(answer_of(model, 2, 1))["ok"] is True
    write = json.loads(answer_of(model, 2, 2))
    assert write["kind"] == "applied" and "rebuilt from the devices before your next turn" in write["error"]
    assert len(ani.sent("update_config")) == 1


def test_a_graph_that_cannot_be_rebuilt_takes_no_write_nor_application(tmp_path, store, words_index, builds):
    builds.fail = "the lab did not answer"
    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), validate(2),
                                 call("execute_sparql_update", 3, sparql_update=ETH2_DOWN), apply(4),
                                 submit(5, "failed"))
    message = [content for kind, content, _id in sent(model, 2) if kind == "human" and "could not be rebuilt" in content]
    assert len(message) == 1 and agent_module.NOT_RESTARTED in message[0]
    write = json.loads(answer_of(model, 4, 3))
    assert write["kind"] == "not_rebuilt" and "the lab did not answer" in write["error"]
    refused = json.loads(answer_of(model, 5, 4))
    assert refused["dispatched"] is False and "could not be rebuilt" in refused["error"]
    assert len(ani.sent("update_config")) == 1
    assert report["graph_apply"]["outcomes"] == {"applied": 1, "not_rebuilt": 1}
    assert report["graph_writes"]["refused_by_kind"] == {"not_rebuilt": 1}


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
    # A change landed before the rollback: the graph is rebuilt, and is the model's next copy.
    assert "rebuilt from the devices" in failed["next"] and "execute_validation" in failed["next"]
    apply_row = own(report, "apply_graph_to_network")[0]
    assert apply_row["category"] == "mutation" and apply_row["ok"] is False
    # The compensation is the subject's own row, right after the application it undid.
    index = report["ani_operations"].index(apply_row)
    compensation = report["ani_operations"][index + 1]
    assert compensation["operation"] == "rollback_config" and compensation["source"] == "apply_compensation_rollback"
    assert [change["operation"] for change in report["device_changes"]] == [
        "update_config", "update_config", "rollback_config"]
    [sent] = report["graph_apply"]["applications"]["sent"]
    assert sent["outcome"] == "device_failed" and sent["changed_network"] is True
    assert json.loads(answer_of(model, 3, 2))["error"].startswith("Nothing was sent: no write was kept, so your graph "
                                                                  "is the graph rebuilt from the devices")


def test_a_transaction_no_device_kept_is_not_sent_again_unchanged(tmp_path, store, words_index, builds):
    """A device refuses the first change and nothing lands: nothing is rebuilt, the model's copy and its reference
    stay, the same transaction is refused before it is sent again, and once the graph changes it is sent, the first
    change with the second, without a validation between them."""

    class RefusedOnce(LabANI):
        def dispatch(self, operation, arguments, *, task=None):
            if operation == "update_config" and not self.sent("update_config"):
                self.calls.append((operation, arguments))
                change = arguments["changes"][0]
                return {"ok": False, "operation": operation, "transaction_id": "ani_tx_0", "rollback_available": False,
                        "indeterminate": False, "changes": [{
                            "target": change["target"], "commands": change["commands"],
                            "result": {"ok": False, "safe": True, "stderr": "rejected"}}]}
            return super().dispatch(operation, arguments, task=task)

    report, model, ani = episode(tmp_path, store, words_index, WRITE, apply(1), apply(2),
                                 call("execute_sparql_update", 3, sparql_update=ETH2_DOWN), apply(4),
                                 validate(5), submit(6), ani=RefusedOnce())
    failed = json.loads(answer_of(model, 2, 1))
    assert failed["ok"] is False and "no change stayed on the network" in failed["next"]
    assert agent_module.RETRY_THEN.format(left=2) in failed["next"]
    same = json.loads(answer_of(model, 3, 2))
    assert same["dispatched"] is False and "the same transaction would be sent again" in same["error"]
    assert json.loads(answer_of(model, 5, 4))["ok"] is True
    _first, second = ani.sent("update_config")
    assert [change["commands"] for change in second["changes"]] == [[FORWARD, ETH2_FORWARD]]
    assert report["graph_apply"]["outcomes"] == {"applied": 1, "device_failed": 1, "not_edited": 1}
    assert len(report["execution"]["knowledge_graph_after_changes"]) == 1
    assert [item["round"] for item in report["graph_apply"]["applications"]["sent"]] == [0, 0]


def test_an_ani_refusal_does_not_use_the_application(tmp_path, store, words_index, builds):
    report, model, _ani = episode(tmp_path, store, words_index, WRITE, apply(1), submit(2, "failed"),
                                  submit(3, "failed"), ani=LabANI(refuse=True))
    answer = json.loads(answer_of(model, 2, 1))
    assert answer["dispatched"] is False and "interaction limit" in answer["error"]
    assert report["graph_apply"]["applications"]["used"] == 0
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
    assert ani.sent("update_config") == [] and report["graph_apply"]["applications"]["used"] == 0
    assert report["graph_apply"]["outcomes"] == {"error": 1}


def test_the_tool_and_its_description(tmp_path):
    description = agent_module.GRAPH_DESCRIPTIONS["apply_graph_to_network"]
    assert "dry_run=true" in description and "only once your graph holds every change" in description
    assert agent_module.LIMIT_SLOT in description
    adapter = agent_module.KGSparqlFullANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    adapter.max_applications = 2
    [tool] = [item for item in adapter.tools() if item.name == "apply_graph_to_network"]
    assert "sends at most 2:" in tool.description and agent_module.LIMIT_SLOT not in tool.description
    assert tool.args_schema.model_validate({}).dry_run is False
    assert tool.args_schema.model_validate({"dry_run": "true"}).dry_run is True
