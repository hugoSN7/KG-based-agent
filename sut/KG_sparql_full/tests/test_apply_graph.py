"""The apply's own rules (`graph_management/apply_graph`): graphs read only from their sealed bytes, the devices read
only when the graphs differ, a payload sent exactly as compiled, and a failed transaction compensated only when the
ANI holds a complete compensation for a determinate outcome."""
from __future__ import annotations

import hashlib

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import apply_graph
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.tests.test_graph_compile import records


def _sealed(directory, graph):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "graph.ttl").write_text(graph.serialize(format="turtle"))
    return apply_graph.sealed_graph(directory, wg.seal(directory))


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


def test_a_graph_is_read_only_from_the_bytes_it_was_sealed_with(tmp_path, healthy):
    sealed = _sealed(tmp_path / "g", healthy)
    assert len(sealed.graph()) == len(healthy)
    seal = wg.seal(tmp_path / "g")
    (tmp_path / "g" / "extra.ttl").write_text("")
    with pytest.raises(apply_graph.ApplyError, match="not the ones sealed"):
        apply_graph.sealed_graph(tmp_path / "g", seal)
    (tmp_path / "g" / "extra.ttl").unlink()
    (tmp_path / "g" / "graph.ttl").write_text("# changed\n")
    with pytest.raises(apply_graph.ApplyError, match="changed after it was sealed"):
        apply_graph.assert_unchanged(sealed)
    with pytest.raises(apply_graph.ApplyError, match="no seal"):
        apply_graph.sealed_graph(tmp_path / "g", {})


def test_graphs_that_differ_in_no_configuration_fact_read_no_device(tmp_path, healthy):
    initial = _sealed(tmp_path / "a", healthy)
    edited = _sealed(tmp_path / "b", healthy)

    def never():
        raise AssertionError("the devices were read")

    refusal = apply_graph.prepare(initial, edited, never)
    assert isinstance(refusal, apply_graph.Refusal) and refusal.outcome == "nothing_new"
    assert refusal.result["dispatched"] is False and refusal.result["error"].startswith("Nothing was sent")


def test_the_preview_is_the_payload_that_is_sent(tmp_path, healthy):
    edited = wg.copy_graph(healthy)
    edited.update(f"PREFIX : <{sparql.NS}> DELETE {{ :L1Interface_firewall_eth1 :interfaceAdminStatus ?s }} "
                  "INSERT { :L1Interface_firewall_eth1 :interfaceAdminStatus \"down\" } "
                  "WHERE { :L1Interface_firewall_eth1 :interfaceAdminStatus ?s }")
    data = records()
    prepared = apply_graph.prepare(_sealed(tmp_path / "a", healthy), _sealed(tmp_path / "b", edited),
                                   lambda: ({name: record["kind"] for name, record in data.items()}, data))
    assert isinstance(prepared, apply_graph.PreparedApply)
    preview = prepared.preview()
    assert preview["dry_run"] is True and preview["devices"] == ["firewall"] and preview["commands"] == 1
    sent = []

    class ANI:
        def dispatch(self, operation, arguments, *, task=None):
            sent.append((operation, arguments))
            return {"ok": True, "operation": operation, "transaction_id": "t", "changes": []}

    result = apply_graph.dispatch(prepared, ANI())
    assert sent == [("update_config", preview["payload"])]
    assert result["operation"] == "update_config" and result["graph_plan"]["applied"] is True
    assert prepared.fingerprint == hashlib.sha256(prepared.payload_bytes).hexdigest()


@pytest.mark.parametrize("result, skipped", [
    ({"ok": False, "changes": []}, "no_transaction"),
    ({"ok": False, "transaction_id": "t", "indeterminate": True, "changes": []}, "indeterminate"),
    ({"ok": False, "transaction_id": "t", "rollback_available": False,
      "changes": [{"target": "d", "commands": ["c"], "result": {"ok": False, "stderr": "no"}}]}, "nothing_landed"),
    ({"ok": False, "transaction_id": "t", "rollback_available": False,
      "changes": [{"target": "d", "commands": ["a"], "result": {"ok": True}},
                  {"target": "d", "commands": ["b"], "result": {"ok": False}}]}, "incomplete_compensation"),
])
def test_a_failure_is_compensated_only_when_the_ani_holds_a_complete_compensation(result, skipped):
    class ANI:
        def dispatch(self, *args, **kwargs):
            raise AssertionError("no rollback may be sent")

    apply_graph.compensate(result, ANI(), task={})
    assert result["graph_plan"] == {"rolled_back": False, "rollback_skipped": skipped}
    if skipped == "nothing_landed":
        assert result["error"] == "update_config failed on d: 'c': no"


def test_a_compensation_is_sent_and_carried_on_the_answer():
    result = {"ok": False, "transaction_id": "t", "rollback_available": True,
              "changes": [{"target": "d", "commands": ["a"], "result": {"ok": True}},
                          {"target": "d", "commands": ["b"], "result": {"ok": False, "stderr": "bad"}}]}

    class ANI:
        def dispatch(self, operation, arguments, *, task=None):
            assert (operation, arguments) == ("rollback_config", {"transaction_id": "t"})
            return {"ok": True, "operation": operation, "changes": []}

    apply_graph.compensate(result, ANI(), task={})
    assert result["graph_plan"]["rolled_back"] is True and result["rollback"]["operation"] == "rollback_config"
    assert "update_config failed on d" in result["error"]
