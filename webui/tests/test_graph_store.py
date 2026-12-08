"""A subject whose GraphDB repository does not exist is refused before anything runs."""
from __future__ import annotations

import importlib
import io
import urllib.error
from types import SimpleNamespace

import pytest

from webui import graph_store
from webui.argv import build_sut_argv
from webui.catalog import preset
from webui.catalog.architectures import ARCHITECTURES
from webui.form import EpisodeRequest

BY_KEY = {architecture.key: architecture for architecture in ARCHITECTURES}
SPARQL = BY_KEY["KG_sparql_full"]


def request(architecture: str = "KG_sparql_full", **overrides) -> EpisodeRequest:
    return EpisodeRequest(architecture=architecture, experiment="campus_small-combined",
                          scenario_id="connectivity.disable_interface.m1", model="openai/gpt-4o-mini",
                          execution_budget_seconds=1600, **overrides)


class Store:
    """GraphDB as `urlopen` meets it: the repositories it holds, and every URL asked."""

    def __init__(self, *held: str, down: bool = False) -> None:
        self.held, self.down, self.asked = set(held), down, []

    def __call__(self, url: str, timeout: float):
        self.asked.append(url)
        if self.down:
            raise urllib.error.URLError("Connection refused")
        repository = url.split("/repositories/", 1)[1].split("/", 1)[0]
        if repository not in self.held:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        return io.BytesIO(b"0")


def test_a_repository_graphdb_holds_passes():
    store = Store("network-kg-sparql")
    assert graph_store.repository_problem(request(), SPARQL, opener=store) is None
    assert store.asked == ["http://localhost:7200/repositories/network-kg-sparql/size"]


def test_a_repository_graphdb_does_not_hold_is_named_with_its_store_and_how_to_create_it():
    problem = graph_store.repository_problem(request(), SPARQL, opener=Store("network-kg"))
    assert problem is not None
    assert "network-kg-sparql" in problem and "http://localhost:7200" in problem and SPARQL.label in problem
    assert "scripts/graphdb_setup.py" in problem


def test_the_repository_a_request_names_is_the_one_asked_about():
    store = Store("elsewhere")
    named = SimpleNamespace(graphdb_url="http://graphdb:7200/", graphdb_repository="elsewhere")
    assert graph_store.repository_problem(named, SPARQL, opener=store) is None
    assert store.asked == ["http://graphdb:7200/repositories/elsewhere/size"]


def test_a_store_that_does_not_answer_is_said():
    problem = graph_store.repository_problem(request(), SPARQL, opener=Store(down=True))
    assert problem is not None and "does not answer" in problem


@pytest.mark.parametrize("key", [architecture.key for architecture in ARCHITECTURES
                                 if not architecture.default_graphdb_repository])
def test_a_subject_with_no_repository_is_not_asked_about(key):
    store = Store()
    assert graph_store.repository_problem(request(key), BY_KEY[key], opener=store) is None
    assert store.asked == []


def test_every_missing_repository_is_named_at_once():
    with pytest.raises(RuntimeError) as raised:
        graph_store.check_repositories([(request(), SPARQL), (request("full_baseline"), BY_KEY["full_baseline"])],
                                       opener=Store())
    assert str(raised.value).count("has no repository") == 1


@pytest.mark.parametrize("architecture", [architecture for architecture in ARCHITECTURES
                                          if architecture.default_graphdb_repository],
                         ids=lambda architecture: architecture.key)
def test_the_catalog_names_the_store_the_subject_itself_defaults_to(architecture):
    """The check asks about the catalog's default: it must be the one the subject loads into."""
    graphdb = importlib.import_module(architecture.module.rsplit(".", 1)[0] + ".graphdb")
    assert architecture.default_graphdb_repository == graphdb.DEFAULT_REPOSITORY
    assert architecture.default_graphdb_url == graphdb.DEFAULT_URL


def test_the_subject_is_started_on_the_store_that_was_checked():
    argv = build_sut_argv(request(), SPARQL, preset("campus_small-combined"))
    assert argv[argv.index("--graphdb-url") + 1] == "http://localhost:7200"
    assert argv[argv.index("--graphdb-repository") + 1] == "network-kg-sparql"
    assert "--graphdb-url" not in build_sut_argv(request("full_baseline"), BY_KEY["full_baseline"],
                                                  preset("campus_small-combined"))
