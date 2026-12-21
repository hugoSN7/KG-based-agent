"""KG_sparql_simple's episodes: the model changes the simple graph, previews what the network would receive, and
applies the graph, again on the graph rebuilt after an application, as KG_sparql_full's do (test_graph_writes and
test_graph_only_episodes there, whose harness this is). What is tested here is what the simple ontology changes: the graph that is edited, checked, sealed, loaded
and said of in every answer is the simple one, and the commands are the network's."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from rdflib import Literal

from sut.KG_full_context import graph as full_graph
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.tests.test_graph_only_episodes import (ETH2_FORWARD, FORWARD, UNDO, LabANI, apply, own, submit,
                                                              validate)
from sut.KG_sparql_full.tests.test_kg_sparql_full import (PORT_DOWN as PIPELINE_PORT_DOWN, TASK, answer_of, call,
                                                          model_replying, port_down, rows, sent)
from sut.KG_sparql_simple import agent as agent_module
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.vocabulary import SIMPLE

PORT = "d:firewall:eth1"
ROUTE = "d:firewall:route:default:10.1.0.0%2F24"
RULE = "d:firewall:ruleset:TRUST-DMZ:rule:10"


def replace(node, key, old, new):
    return f"DELETE DATA {{ {node} {key} {old} }} ; INSERT DATA {{ {node} {key} {new} }}"


PORT_DOWN = replace(PORT, ":admin_status", '"up"', '"down"')
HOP = replace(ROUTE, ":next_hop", '"10.255.254.1"', '"10.255.254.9"')
#: A change the compiler refuses: a Linux host's forwarding follows its role, no leaf of its configuration.
LINUX_FORWARDING = replace("d:wan-edge", ":ip_forwarding", "true", "false")


def write(position, update):
    return call("execute_sparql_update", position, sparql_update=update)


def query(position, text):
    return call("execute_sparql_query", position, sparql_query=text)


@pytest.fixture
def builds(monkeypatch, turtle_build):
    """The pipeline stood in for: the healthy Turtle before the first turn, then with firewall eth1 down."""
    state = SimpleNamespace(asked=[])

    def fake(adapter, directory, source):
        state.asked.append((Path(directory), source))
        turtle_build(Path(directory), None if len(state.asked) == 1 else port_down)
        nodes, triples = full_graph.graph_nodes(Path(directory))
        return nodes, {"ok": True, "graph_nodes": len(nodes), "triples": triples, "directory": str(directory),
                       "seconds": 1.5}

    monkeypatch.setattr(agent_module.KGSparqlSimpleANIAdapter, "build_turtle", staticmethod(fake))
    return state


def episode(tmp_path, store, index, *messages, ani=None, **config):
    config.setdefault("shacl", False)
    ani = ani or LabANI()
    model = model_replying(*messages)
    agent = agent_module.KGSparqlSimpleAgent(
        agent_module.KGSparqlSimpleConfig(artifact_directory=str(tmp_path), **config), ani=ani, model=model,
        graphdb=store.client(agent_module.DEFAULT_REPOSITORY), index=index)
    return json.loads(agent.invoke(json.dumps(TASK))), model, ani


def answer(model, turn, position):
    return json.loads(answer_of(model, turn, position))


def test_write_preview_apply_rebuild_validate_submit(tmp_path, store, simple_index, builds):
    status = f"SELECT ?status WHERE {{ {PORT} :admin_status|:admin_status_L1 ?status }}"
    report, model, ani = episode(tmp_path, store, simple_index, write(0, PORT_DOWN), query(1, status),
                                 apply(2, dry_run=True), apply(3), query(4, status), validate(5), submit(6),
                                 shacl=True)
    # The write: of the simple graph, said in its terms, and read back from the store.
    written = answer(model, 1, 0)
    assert written["ok"] is True and written["edit"] == 1
    assert written["added"] == [f'{PORT} :admin_status "down" .']
    assert written["removed"] == [f'{PORT} :admin_status "up" .']
    assert written["pending"] == [{"node": PORT, "change": "modified", "predicates": [":admin_status"]}]
    assert written["undo"].startswith(f'DELETE DATA {{ {PORT} :admin_status "down" . }}')
    assert written["structural_check"] == "no rule of the graph's shapes broken"
    assert answer(model, 2, 1)["results"]["rows"] == [["down"]]
    # The preview and the application: the network's commands.
    preview = answer(model, 3, 2)
    [change] = preview["payload"]["changes"]
    assert (change["target"], change["commands"], change["rollback_commands"]) == ("firewall", [FORWARD], [UNDO])
    applied = answer(model, 4, 3)
    assert applied["ok"] is True and applied["changes"] == [{"target": "firewall", "commands": [FORWARD], "ok": True}]
    [payload] = ani.sent("update_config")
    assert payload == preview["payload"]
    # The graph rebuilt from the devices is the simple one again.
    assert answer(model, 5, 4)["results"]["rows"] == [["down"]]
    assert report["status"] == "completed" and report["verified"] is True
    # Nothing the model read names the pipeline's graph.
    assert not any("_firewall" in str(content) for turn in range(1, 7) for _kind, content, _id in sent(model, turn)[1:])

    graphs = report["scenario_graphs"]
    [applied] = graphs["applied"]
    edited = Path(applied)
    assert edited.name == "simple.edit_001" and graphs["edits"] == [applied]
    kept = sparql.read_turtle(edited)
    assert set(kept) ^ set(sparql.read_turtle(SIMPLE.healthy)) == {
        (rdf.iri("firewall:eth1"), rdf.SIMPLE.admin_status, Literal(value)) for value in ("up", "down")}
    # What the compiler read is beside it: the pipeline's graph with the same change.
    compiled = sparql.read_turtle(edited / agent_module.COMPILED_FOLDER)
    expected = wg.copy_graph(sparql.read_turtle(sparql.HEALTHY))
    expected.update(sparql.declare_prefixes(PIPELINE_PORT_DOWN))
    assert set(compiled) == set(expected)


def test_a_second_application_changes_the_simple_graph_rebuilt_after_the_first(tmp_path, store, simple_index, builds):
    """After the first application the simple graph rebuilt from the devices, with the pipeline's it was written from,
    is the model's copy and the reference: the second transaction carries the second change alone, compiled from the
    rebuilt pipeline graph."""
    eth2 = PORT_DOWN.replace("firewall:eth1", "firewall:eth2")
    status = f"SELECT ?status WHERE {{ {PORT} :admin_status|:admin_status_L1 ?status }}"
    report, model, ani = episode(tmp_path, store, simple_index, write(0, PORT_DOWN), apply(1), validate(2),
                                 query(3, status), write(4, eth2), apply(5), validate(6), submit(7), shacl=True)
    assert answer(model, 4, 3)["results"]["rows"] == [["down"]]
    written = answer(model, 5, 4)
    assert written["ok"] is True and written["edit"] == 1
    assert written["pending"] == [{"node": "d:firewall:eth2", "change": "modified", "predicates": [":admin_status"]}]
    assert answer(model, 6, 5)["ok"] is True
    assert [change["commands"] for payload in ani.sent("update_config") for change in payload["changes"]] == [
        [FORWARD], [ETH2_FORWARD]]
    graphs = report["scenario_graphs"]
    assert [Path(directory).name for directory in graphs["applied"]] == ["simple.edit_001", "simple.edit_001"]
    one, two = report["graph_apply"]["applications"]["sent"]
    assert Path(two["compared_with"]).parent == Path(graphs["rebuilt"][0])
    assert report["status"] == "completed" and report["verified"] is True


def test_the_first_message_lists_the_simple_update_examples(tmp_path, store, simple_index, builds):
    _report, model, _ani = episode(tmp_path, store, simple_index, submit(0, "failed"))
    retrieved = next(content for _kind, content, message_id in sent(model, 0) if message_id == agent_module.RETRIEVED_ID)
    assert "Replace the value of a key that holds one value" in retrieved


def test_a_search_of_update_examples_gives_the_simple_ontologys(tmp_path, store, simple_index, builds):
    report, model, _ani = episode(tmp_path, store, simple_index, call(
        "search_sparql_update_examples", 0, change="replace the value of a key: the next hop of a static route"),
        submit(1, "failed"))
    text = answer_of(model, 1, 0)
    assert "```sparql" in text and ":next_hop" in text and ":routeNextHop" not in text
    [row] = rows(report, "search_sparql_update_examples")
    assert "update:value_replaced" in [doc["id"] for doc in row["sparql"]["documents"]]


@pytest.mark.parametrize("update, kind, words", [
    (replace(ROUTE, ":protocol", '"static"', '"ospf"'), "fixed_fact", f":protocol of {ROUTE}"),
    (f"DELETE WHERE {{ {RULE} ?p ?o }}", "dangling", "d:firewall:ruleset:TRUST-DMZ :rules still points at it"),
    (replace(PORT, ":interfaceAdminStatus", '"up"', '"down"'), "vocabulary", ":interfaceAdminStatus"),
    (f"INSERT DATA {{ {ROUTE} :mtu 1500 }}", "not_carried", f":mtu of {ROUTE}"),
])
def test_a_refused_write_changes_nothing(tmp_path, store, simple_index, builds, update, kind, words):
    report, model, _ani = episode(tmp_path, store, simple_index, write(0, update), submit(1, "failed"))
    refused = answer(model, 1, 0)
    assert refused["ok"] is False and refused["dispatched"] is False and refused["kind"] == kind
    assert words in refused["error"]
    assert sum(request.method == "DELETE" for request in store.requests) == 1
    assert report["graph_writes"]["refused_by_kind"] == {kind: 1}


def test_a_write_the_simple_shapes_refuse_never_reaches_the_store(tmp_path, store, simple_index, builds):
    report, model, _ani = episode(tmp_path, store, simple_index, write(0, HOP.replace("254.9", "254.9/31")),
                                  submit(1, "failed"), shacl=True)
    refused = answer(model, 1, 0)
    assert refused["kind"] == "shacl" and "RouteValueShape" in refused["error"] and ROUTE in refused["error"]
    assert report["graph_writes"]["shacl"]["baseline_violations"] == 0


def test_successive_writes_build_on_each_other_and_an_undo_empties_pending(tmp_path, store, simple_index, builds):
    back = replace(ROUTE, ":next_hop", '"10.255.254.9"', '"10.255.254.1"')
    _report, model, ani = episode(tmp_path, store, simple_index, write(0, HOP), write(1, back), apply(2, dry_run=True),
                                  submit(3, "failed"))
    assert answer(model, 2, 1)["edit"] == 2 and answer(model, 2, 1)["pending"] == []
    assert answer(model, 3, 2)["ok"] is False and ani.sent("update_config") == []


def test_a_compiler_refusal_is_said_in_the_simple_ontologys_terms(tmp_path, store, simple_index, builds):
    report, model, ani = episode(
        tmp_path, store, simple_index, write(0, LINUX_FORWARDING), apply(1),
        write(2, replace("d:wan-edge", ":ip_forwarding", "false", "true")), write(3, PORT_DOWN), apply(4),
        submit(5, "failed"))
    refused = answer(model, 2, 1)
    assert refused["ok"] is False and refused["error"].startswith("Nothing was sent")
    [problem] = refused["problems"]
    assert problem["kind"] == "not_expressible" and problem["nodes"] == ["d:wan-edge"]
    assert problem["your_edits"][0]["changed"] == {":ip_forwarding": {"was": "true", "now": "false"}}
    assert "ipForwarding" not in json.dumps(refused) and "Device_wan-edge" not in json.dumps(refused)
    # The application was not used: the next one, of a change the compiler writes, is sent.
    assert answer(model, 5, 4)["ok"] is True and len(ani.sent("update_config")) == 1
    assert report["graph_apply"]["outcomes"] == {"applied": 1, "compiler_refused": 1}


@pytest.mark.parametrize("which", ["edited", "pipeline"])
def test_a_graph_changed_on_disk_after_its_seal_is_not_applied(tmp_path, store, simple_index, builds, monkeypatch,
                                                               which):
    """The model's graph, and the pipeline's it is compared with."""
    original = agent_module.KGSparqlSimpleANIAdapter.graphs_to_compile

    def tampering(self):
        directory = self.working.directory if which == "edited" else self.working.initial_directory.parent
        path = next(iter(sorted(Path(directory).glob("*.ttl"))))
        path.write_text(path.read_text() + "\n# changed\n")
        return original(self)

    monkeypatch.setattr(agent_module.KGSparqlSimpleANIAdapter, "graphs_to_compile", tampering)
    report, model, ani = episode(tmp_path, store, simple_index, write(0, PORT_DOWN), apply(1), submit(2, "failed"),
                                 submit(3, "failed"))
    refused = answer(model, 2, 1)
    assert refused["dispatched"] is False and "changed after it was sealed" in refused["error"]
    assert ani.sent("update_config") == [] and report["graph_apply"]["applications"]["used"] == 0


def test_a_submission_with_changes_never_applied_is_sent_back_once(tmp_path, store, simple_index, builds):
    report, _model, _ani = episode(tmp_path, store, simple_index, write(0, PORT_DOWN), submit(1, "failed"),
                                   submit(2, "failed"))
    assert report["graph_apply"]["unapplied_pushback"]["pending"] == 1
    assert report["execution"]["termination"]["via"] == "submit_result"
