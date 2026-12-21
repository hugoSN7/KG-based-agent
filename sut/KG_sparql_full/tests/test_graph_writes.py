"""KG_sparql_full's writes to the graph in an episode (`execute_sparql_update`): checked, run on the model's copy of the
graph, kept and loaded into GraphDB, or refused with nothing changed; filed as the model's calls, never as changes to
the network. The harness is test_kg_sparql_full's: a fake ANI, a scripted model, the healthy campus_small Turtle,
GraphDB as an rdflib graph behind httpx's MockTransport."""
from __future__ import annotations

import json

import rdflib

from sut.KG_sparql_full import agent as agent_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    SUBMIT, answer_of, builds, call, rows, run)

NS = rdflib.Namespace(sparql.NS)
ROUTE = ":Route_firewall_default_10_1_0_0_24"
HOP = (f'DELETE {{ ?r :routeNextHop ?o }} INSERT {{ ?r :routeNextHop "10.255.254.9" }} '
       f"WHERE {{ VALUES ?r {{ {ROUTE} }} ?r :routeNextHop ?o }}")
READ_HOP = f"SELECT ?hop WHERE {{ {ROUTE} :routeNextHop ?hop }}"


def write(position, update):
    return call("execute_sparql_update", position, sparql_update=update)


def loads(store):
    return sum(request.method == "DELETE" for request in store.requests)


def test_a_write_is_checked_kept_loaded_and_read_back(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, write(0, HOP),
                        call("execute_sparql_query", 1, sparql_query=READ_HOP), SUBMIT, shacl=True)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["edit"] == 1
    assert answer["added"] == [f'{ROUTE} :routeNextHop "10.255.254.9" .']
    assert answer["removed"] == [f'{ROUTE} :routeNextHop "10.255.254.1" .']
    assert answer["structural_check"] == "no rule of the graph's shapes broken"
    assert answer["pending"] == [{"node": ROUTE, "change": "modified", "predicates": [":routeNextHop"]}]
    assert answer["undo"].startswith(f'DELETE DATA {{ {ROUTE} :routeNextHop "10.255.254.9" . }}')
    assert "apply_graph_to_network" in answer["next"] and "update_run" in answer
    # The store holds the edited graph: the query reads it.
    assert json.loads(answer_of(model, 2, 1))["results"]["rows"] == [["10.255.254.9"]]
    assert loads(store) == 2
    [row] = rows(report, "execute_sparql_update")
    assert row["category"] == "tool" and row["ok"] is True and "source" not in row and "dispatched" not in row
    record = row["graph_write"]
    assert (record["kind"], record["added"], record["removed"], record["edit"]) == (None, 1, 1, 1)
    assert record["shacl"]["checked"] is True and record["shacl"]["new"] == 0
    [query] = rows(report)
    assert query["sparql"]["edit"] == 1 and query["sparql"]["graph_version"] == 0
    writes = report["graph_writes"]
    assert (writes["calls"], writes["kept"], writes["refused"]) == (1, 1, 0)
    assert writes["shacl"]["enabled"] is True and writes["shacl"]["baseline_violations"] == 0
    [edit] = writes["edits"]
    assert edit["edit"] == 1 and edit["directory"].endswith(".edit_001")
    # No change to the network: nothing reached the ANI's writes, and no graph was rebuilt.
    assert report["execution"]["knowledge_graph_after_changes"] == []
    assert not [operation for operation in report["ani_operations"] if operation["category"] == "mutation"]


def test_a_write_the_policy_refuses_changes_nothing(tmp_path, store, words_index, builds):
    update = (f'DELETE DATA {{ {ROUTE} :routeProtocol "static" }} ; '
              f'INSERT DATA {{ {ROUTE} :routeProtocol "ospf" }}')
    report, model = run(tmp_path, store, words_index, write(0, update), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is False and answer["dispatched"] is False and answer["kind"] == "fixed_fact"
    assert answer["error"].startswith("refused: ") and "configurable false" in answer["error"]
    assert loads(store) == 1
    [row] = rows(report, "execute_sparql_update")
    assert row["dispatched"] is False and row["graph_write"]["kind"] == "fixed_fact"
    assert report["graph_writes"]["refused_by_kind"] == {"fixed_fact": 1}


def test_a_write_the_shapes_refuse_never_reaches_the_store(tmp_path, store, words_index, builds):
    update = HOP.replace('"10.255.254.9"', '"10.255.254.9/31"')
    report, model = run(tmp_path, store, words_index, write(0, update),
                        call("execute_sparql_query", 1, sparql_query=READ_HOP), SUBMIT, shacl=True)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["kind"] == "shacl" and "RouteNextHopValueShape" in answer["error"] and ROUTE in answer["error"]
    assert json.loads(answer_of(model, 2, 1))["results"]["rows"] == [["10.255.254.1"]]
    assert loads(store) == 1
    shacl = rows(report, "execute_sparql_update")[0]["graph_write"]["shacl"]
    assert shacl["new"] == 1 and shacl["violations"][0]["shape"] == "RouteNextHopValueShape"


def test_a_write_the_compiler_of_the_network_would_refuse_is_refused_at_the_write(tmp_path, store, words_index, builds):
    """The campaign's write: a MAC address node with :attachTo, which every check kept and every apply refused."""
    mac = ":MACAddress_02_00_0a_00_01_99"
    update = (f'INSERT DATA {{ {mac} a :MACAddress, owl:NamedIndividual ; :factKind "configuration" ; '
              f':hasMacValue "02:00:0a:00:01:99" ; rdfs:label "02:00:0a:00:01:99" ; '
              f":attachTo :L1Interface_firewall_eth1 }}")
    report, model = run(tmp_path, store, words_index, write(0, update), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is False and answer["kind"] == "compiler"
    assert f"The compiler would create {mac} and drop its :attachTo" in answer["error"]
    assert "apply_graph_to_network refuse the whole graph" in answer["error"]
    assert loads(store) == 1
    [row] = rows(report, "execute_sparql_update")
    assert row["graph_write"]["kind"] == "compiler" and "compiler_error" not in row["graph_write"]
    assert report["graph_writes"]["refused_by_kind"] == {"compiler": 1}


def test_a_pool_left_without_a_reservation_is_refused_by_the_compilers_shapes(tmp_path, store, words_index, builds):
    mapping = ":DHCPStaticMapping_firewall_KG_VLAN_110_10_0_1_0_24_host-access-2"
    report, model = run(tmp_path, store, words_index, write(0, f"DELETE WHERE {{ {mapping} ?p ?o }}"), SUBMIT,
                        shacl=True)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["kind"] == "shacl" and "DHCPPoolShape" in answer["error"]
    assert "write a pool and its reservations in one update" in answer["error"]
    assert loads(store) == 1


def test_a_write_the_store_cannot_load_is_not_kept_and_the_graph_before_is_loaded_again(
        tmp_path, make_store, words_index, builds):
    store = make_store("network-kg-sparql", fail_loads={2})
    report, model = run(tmp_path, store, words_index, write(0, HOP),
                        call("execute_sparql_query", 1, sparql_query=READ_HOP), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["kind"] == "store" and "loaded again: nothing changed" in answer["error"]
    assert json.loads(answer_of(model, 2, 1))["results"]["rows"] == [["10.255.254.1"]]
    assert loads(store) == 3
    writes = report["graph_writes"]
    assert writes["kept"] == 0 and writes["edits"] == [] and writes["pending"] == []


def test_an_update_that_changes_nothing_is_refused_with_why(tmp_path, store, words_index, builds):
    _report, model = run(tmp_path, store, words_index,
                         write(0, f'INSERT DATA {{ {ROUTE} :routeNextHop "10.255.254.1" }}'), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["kind"] == "no_change" and "already in the graph" in answer["error"]


def test_a_query_still_refuses_an_update_and_names_the_write_tool(tmp_path, store, words_index, builds):
    _report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=HOP), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is False and "refused" in answer["error"]
    assert "execute_sparql_update" in agent_module.GRAPH_DESCRIPTIONS["execute_sparql_query"]


def test_writes_count_in_the_graph_call_limit(tmp_path, store, words_index, builds):
    report, _model = run(tmp_path, store, words_index, write(0, HOP), write(1, HOP), SUBMIT, graph_call_limit=1)
    first, second = rows(report, "execute_sparql_update")
    assert first["ok"] is True and second["dispatched"] is False and "graph call limit" in second["error"]


def test_successive_writes_build_on_each_other_and_an_undo_empties_pending(tmp_path, store, words_index, builds):
    _report, model = run(tmp_path, store, words_index, write(0, HOP),
                         write(1, f'DELETE DATA {{ {ROUTE} :routeNextHop "10.255.254.9" }} ; '
                                  f'INSERT DATA {{ {ROUTE} :routeNextHop "10.255.254.1" }}'), SUBMIT)
    second = json.loads(answer_of(model, 2, 1))
    assert second["ok"] is True and second["edit"] == 2 and second["pending"] == []


def test_a_search_of_update_examples_finds_the_change_and_names_it(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index,
                        call("search_sparql_update_examples", 0,
                             change="replace the value of a predicate: the next hop of a static route"), SUBMIT)
    text = answer_of(model, 1, 0)
    assert "```sparql" in text and "DELETE { ?route :routeNextHop ?old }" in text
    [row] = rows(report, "search_sparql_update_examples")
    assert row["category"] == "tool" and row["sparql"]["doc_type"] == "SPARQL endpoints update examples"
    assert row["sparql"]["documents"][0] == {**row["sparql"]["documents"][0], "id": "update:value_replaced",
                                             "type": "update_example"}
    assert report["execution"]["sparql"]["searches"] == 1
