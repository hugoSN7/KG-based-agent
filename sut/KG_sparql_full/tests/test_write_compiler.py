"""What the compiler of the network would refuse of a write, said at the write (graph_management/write_compiler.py):
the compiler's own audit of the graph a write leaves against the graph built before the first turn, differential."""
from __future__ import annotations

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.graph_management import write_compiler

PREFIXES = """PREFIX : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
"""
MAC = ":MACAddress_02_00_0a_00_01_99"
#: The campaign's write: a MAC address node created with :attachTo, copied from the observed L2 MAC nodes. The
#: registry grants a :MACAddress its value, its kind and its label only.
ATTACHED_MAC = f"""INSERT DATA {{ {MAC} a :MACAddress, owl:NamedIndividual ; :factKind "configuration" ;
  :hasMacValue "02:00:0a:00:01:99" ; rdfs:label "02:00:0a:00:01:99" ; :attachTo :L1Interface_firewall_eth1 }}"""
PORT_DOWN = ('DELETE DATA { :L1Interface_firewall_eth1 :interfaceAdminStatus "up" } ; '
             'INSERT DATA { :L1Interface_firewall_eth1 :interfaceAdminStatus "down" }')


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


def updated(graph, update):
    after = wg.copy_graph(graph)
    after.update(PREFIXES + update)
    return after


def test_the_healthy_graph_and_a_write_the_compiler_writes_are_not_refused(healthy):
    assert write_compiler.audit(healthy, healthy).refused == ()
    compiler = write_compiler.WriteCompiler(healthy)
    assert compiler.problems(healthy, updated(healthy, PORT_DOWN)) == [] and compiler.error is None


def test_a_fact_the_registry_grants_no_class_is_refused_as_the_apply_would_say_it(healthy):
    compiler = write_compiler.WriteCompiler(healthy)
    [problem] = compiler.problems(healthy, updated(healthy, ATTACHED_MAC))
    assert problem.kind == write_compiler.KIND == "compiler" and problem.nodes == (MAC,)
    assert problem.message.startswith(f"{MAC}: The compiler would create {MAC} and drop its :attachTo, which {MAC} "
                                      "holds (:attachTo: the compiler writes no command for it).")
    assert problem.message.endswith(write_compiler.WHY)


def test_a_problem_the_graph_had_before_the_write_is_not_this_writes(healthy):
    attached = updated(healthy, ATTACHED_MAC)
    compiler = write_compiler.WriteCompiler(healthy)
    assert compiler.problems(attached, updated(attached, PORT_DOWN)) == []
    # The write that removes it is not refused either.
    assert compiler.problems(attached, updated(attached, f"DELETE DATA {{ {MAC} :attachTo :L1Interface_firewall_eth1 }}"
                                               )) == []


def test_the_audit_is_against_the_graph_built_before_the_first_turn(healthy):
    """A graph that starts with the fact has it in the compiler's baseline: it is no change for the apply."""
    attached = updated(healthy, ATTACHED_MAC)
    assert write_compiler.audit(attached, updated(attached, PORT_DOWN)).refused == ()


def test_an_audit_that_fails_refuses_nothing_and_says_why(healthy, monkeypatch):
    compiler = write_compiler.WriteCompiler(healthy)

    def broken(initial, graph):
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(write_compiler, "audit", broken)
    assert compiler.problems(healthy, updated(healthy, ATTACHED_MAC)) == []
    assert compiler.error == "RuntimeError: registry unreadable"


def test_the_graph_a_kept_write_leaves_is_audited_once(healthy, monkeypatch):
    calls = []
    real = write_compiler.audit

    def counted(initial, graph):
        calls.append(graph)
        return real(initial, graph)

    monkeypatch.setattr(write_compiler, "audit", counted)
    compiler = write_compiler.WriteCompiler(healthy)
    first = updated(healthy, PORT_DOWN)
    compiler.problems(healthy, first)
    compiler.problems(first, updated(first, ATTACHED_MAC))
    assert len(calls) == 3 and calls[0] is healthy and calls[1] is first
