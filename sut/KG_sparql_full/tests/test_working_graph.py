"""The model's copy of the graph (graph_management/working_graph.py): a write tried, kept or not, undone; the graph the
episode started from sealed; what the copy changes compared to it."""
from __future__ import annotations

import json
import shutil

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg

HOP = ('DELETE { ?r :routeNextHop ?o } INSERT { ?r :routeNextHop "10.255.254.9" } '
       'WHERE { VALUES ?r { :Route_firewall_default_10_1_0_0_24 } ?r :routeNextHop ?o }')


@pytest.fixture(scope="module")
def schema():
    return sparql.schema_for_validation(sparql.read_turtle(sparql.HEALTHY))


@pytest.fixture
def work(tmp_path):
    first = tmp_path / "graph"
    shutil.copytree(sparql.HEALTHY, first)
    return wg.WorkingGraph(sparql.read_turtle(first), first, sparql.NS)


class Loads:
    """The store's load stood in for: each directory loaded, and the ones that fail."""

    def __init__(self, fail=()):
        self.loaded, self.fail = [], set(fail)

    def __call__(self, directory, expected):
        self.loaded.append((directory.name, expected))
        if directory.name in self.fail:
            return {"ok": False, "error": "store failure"}
        return {"ok": True, "triples": expected}


def prepared(text, schema):
    checked = sparql.check_update(text, schema)
    assert checked.refusal is None, checked.refusal
    return checked


def test_a_trial_keeps_nothing_and_gives_the_delta(work, schema):
    before = len(work.graph)
    after, delta = work.trial(prepared(HOP, schema).prepared)
    assert len(work.graph) == before and work.version == 0
    assert [wg.triple_lines(delta.added, sparql.NS), wg.triple_lines(delta.removed, sparql.NS)] == [
        [':Route_firewall_default_10_1_0_0_24 :routeNextHop "10.255.254.9" .'],
        [':Route_firewall_default_10_1_0_0_24 :routeNextHop "10.255.254.1" .']]
    assert len(after) == before and delta.size() == 2


def test_a_commit_writes_its_directory_loads_it_and_becomes_the_copy(work, schema):
    checked = prepared(HOP, schema)
    after, delta = work.trial(checked.prepared)
    loads = Loads()
    record = work.commit(after, delta, checked.sent, loads, {"call": 3})
    directory = work.initial_directory.with_name("graph.edit_001")
    assert record == {"ok": True, "triples": len(after), "directory": str(directory)}
    assert loads.loaded == [("graph.edit_001", len(after))] and work.version == 1 and work.graph is after
    assert sorted(path.name for path in directory.iterdir()) == ["delta.nt", "graph.ttl", "manifest.json", "update.rq"]
    manifest = json.loads((directory / "manifest.json").read_text())
    assert (manifest["edit"], manifest["added"], manifest["removed"], manifest["call"]) == (1, 1, 1, 3)
    assert len(sparql.read_turtle(directory)) == len(after)
    assert work.pending() == [{"node": ":Route_firewall_default_10_1_0_0_24", "change": "modified",
                               "predicates": [":routeNextHop"]}]
    [edit] = work.history
    assert (edit["edit"], edit["added"], edit["removed"], edit["nodes"]) == (1, 1, 1, 1)


def test_the_undo_puts_the_graph_back(work, schema):
    after, delta = work.trial(prepared(HOP, schema).prepared)
    work.commit(after, delta, HOP, Loads())
    undo = wg.undo_text(delta, sparql.NS)
    assert undo.startswith("DELETE DATA {") and "INSERT DATA {" in undo
    after, delta = work.trial(prepared(undo, schema).prepared)
    work.commit(after, delta, undo, Loads())
    assert work.pending() == [] and work.version == 2


def test_a_load_that_fails_loads_the_graph_before_and_keeps_nothing(work, schema):
    after, delta = work.trial(prepared(HOP, schema).prepared)
    loads = Loads(fail={"graph.edit_001"})
    record = work.commit(after, delta, HOP, loads)
    assert record["ok"] is False and record["restored"] is True and work.version == 0
    assert loads.loaded == [("graph.edit_001", len(after)), ("graph", len(work.graph))]
    assert work.pending() == [] and work.history == []


def test_a_load_that_raises_is_a_failed_load(work, schema):
    after, delta = work.trial(prepared(HOP, schema).prepared)

    def load(directory, expected):
        if directory.name.endswith("edit_001"):
            raise RuntimeError("store down")
        return {"ok": True}

    record = work.commit(after, delta, HOP, load)
    assert record["ok"] is False and "store down" in record["error"] and record["restored"] is True


def test_the_graph_the_episode_started_from_is_sealed(work, schema):
    work.check_seals()
    after, delta = work.trial(prepared(HOP, schema).prepared)
    work.commit(after, delta, HOP, Loads())
    work.check_seals()
    (work.directory / "graph.ttl").write_text("# changed\n")
    with pytest.raises(wg.SealBroken, match="graph.ttl"):
        work.check_seals()
    (work.initial_directory / "extra.ttl").write_text("")
    with pytest.raises(wg.SealBroken, match="extra.ttl"):
        wg.assert_sealed(work.initial_directory, work.initial_seal)


@pytest.mark.parametrize("update, words", [
    # Its WHERE finds nothing: the route does not exist.
    ('DELETE { ?r :routeNextHop ?o } INSERT { ?r :routeNextHop "1.1.1.1" } '
     "WHERE { VALUES ?r { :Route_firewall_default_10_9_0_0_24 } ?r :routeNextHop ?o }", "matches nothing"),
    # A value the graph does not hold.
    ('DELETE DATA { :Route_firewall_default_10_1_0_0_24 :routeNextHop "10.9.9.9" }',
     ':Route_firewall_default_10_1_0_0_24 :routeNextHop "10.9.9.9" is not in the graph'),
    # Each solution's triples are already there.
    ('DELETE { ?i :interfaceAdminStatus ?s } INSERT { ?i :interfaceAdminStatus "up" } '
     'WHERE { ?i :interfaceAdminStatus ?s FILTER(?s = "up") }', "already in the graph"),
    ('INSERT DATA { :Route_firewall_default_10_1_0_0_24 :routeNextHop "10.255.254.1" }', "already in the graph"),
])
def test_an_update_that_changes_nothing_says_why(update, words, work, schema):
    checked = prepared(update, schema)
    _after, delta = work.trial(checked.prepared)
    assert delta.empty
    assert words in wg.no_change_reason(checked.prepared, work.graph, sparql.NS)
