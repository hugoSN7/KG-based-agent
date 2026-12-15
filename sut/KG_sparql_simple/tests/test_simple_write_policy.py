"""What a write to the simple graph may change (graph_management/write_policy), what of it the devices can be given
(graph_management/translate), and how the compiler's answers are said of the simple graph (graph_management/wording).
One case for each kind of refusal, and the forms of the writes a repair makes; the examples are
test_simple_update_examples.py's."""
from __future__ import annotations

import pytest
from rdflib.namespace import OWL

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.graph_management import translate as tr
from sut.KG_sparql_simple.graph_management import write_policy as wp
from sut.KG_sparql_simple.graph_management.wording import Wording
from sut.KG_sparql_simple.vocabulary import SIMPLE

ROUTE = "d:firewall:route:default:10.1.0.0%2F24"
RULES = "d:firewall:ruleset:TRUST-DMZ"
RULE = f"{RULES}:rule:20"
ETH = "d:firewall:eth1.100"


def replace(node, key, value):
    return f"DELETE {{ {node} {key} ?o }} INSERT {{ {node} {key} {value} }} WHERE {{ {node} {key} ?o }}"


def new_route(iri="d:firewall:route:default:10.9.0.0%2F24", extra=""):
    return (f'INSERT DATA {{ {iri} a :Route ; :id "firewall:route:default:10.9.0.0/24" ; :device d:firewall ; '
            f':vrf "default" ; :destination "10.9.0.0/24" ; :next_hop "10.255.254.1" ; :interface d:firewall:eth7 ; '
            f':protocol "static" ; :discard false {extra}}}')


def new_rule(iri=f"{RULES}:rule:99", link=True, label='; :label "TRUST-DMZ-99"'):
    held = f"{RULES} :rules {iri} . " if link else ""
    return (f'INSERT DATA {{ {held}{iri} a :Rule ; :order 99 ; :action "drop" ; '
            f':source "any (0.0.0.0/0)" ; :destination "any (0.0.0.0/0)" '
            f"{label} }}")


@pytest.fixture(scope="module")
def source():
    return tr.Source(sparql.read_turtle(sparql.HEALTHY), sparql.read_turtle(SIMPLE.healthy))


@pytest.fixture(scope="module")
def schema(source):
    return sparql.schema_for_validation(source.simple, SIMPLE)


def edited(update, source, schema):
    checked = sparql.check_update(update, schema, SIMPLE)
    assert checked.refusal is None, checked.refusal
    after = wg.copy_graph(source.simple)
    after.update(checked.prepared)
    delta = wg.delta_between(source.simple, after)
    assert not delta.empty
    return after, delta


def problems(update, source, schema, **limits):
    after, delta = edited(update, source, schema)
    return wp.check_delta(source, source.simple, after, set(delta.added), set(delta.removed), **limits) \
        or tr.translate(source, after).problems


@pytest.mark.parametrize("update", [
    replace(ROUTE, ":next_hop", '"10.255.254.9"'),
    new_route(),
    f"DELETE WHERE {{ {RULE} ?p ?o }} ; DELETE WHERE {{ ?s :rules {RULE} }}",
    new_rule(),
    # An address in another subnet, which the graph holds nowhere: no other fact to change with it.
    replace(ETH, ":addresses", '"10.0.9.1/24"'),
    f'INSERT DATA {{ {ETH} :addresses "10.0.0.2/24" }}',
    # A rule's protocol and a reservation's MAC address are configured, a route's and an interface's are not.
    replace(RULE, ":protocol", '"tcp"'),
    replace("d:firewall:dhcp:KG_VLAN_110:mapping:host-access-2", ":mac", '"02:00:0a:00:01:97"'),
])
def test_the_writes_a_repair_makes_break_no_rule(update, source, schema):
    assert problems(update, source, schema) == []


@pytest.mark.parametrize("update, kind, words", [
    (replace("?i", ":admin_status", '"down"'), "too_broad", "VALUES ?object"),
    ("DELETE WHERE { d:firewall:arp:eth3:172.16.2.10 ?p ?o }", "not_configuration", "what a device reported"),
    (replace("d:host-access-1:eth1", ":name", '"eth2"'), "not_configuration", "declared topology"),
    ("DELETE WHERE { d:firewall:route:default:10.0.0.0%2F24 ?p ?o }", "not_configuration", "a connected route"),
    (f"DELETE DATA {{ {ROUTE} a :Route }} ; INSERT DATA {{ {ROUTE} a :Interface }}", "type_change", ":Interface"),
    (replace(ROUTE, ":protocol", '"ospf"'), "fixed_fact", ":protocol"),
    (replace(ETH, ":name", '"x"'), "fixed_fact", "delete it and create the new one"),
    ("DELETE WHERE { d:firewall:eth1 :cabled_to ?x }", "fixed_fact", ":cabled_to"),
    ("INSERT DATA { d:firewall:eth1.10 :mtu 1500 }", "unknown_node", "d:firewall:eth1.100"),
    (replace(ROUTE, ":interface", "d:firewall:eth99"), "unknown_node", "d:firewall:eth99"),
    ('INSERT DATA { d:x a :Route ; :protocol "ospf" }', "new_node", ':protocol "static"'),
    (new_route("d:firewall:route:new"), "new_node", "d:firewall:route:default:10.9.0.0%2F24"),
    ('INSERT DATA { d:firewall:eth1.120 a :Interface ; :id "firewall:eth1.120" ; :device d:firewall ; '
     ':name "eth1.120" }', "new_node", "an Interface comes from the network"),
    (new_rule(link=False), "new_node", f":rules {RULES}:rule:99"),
    (new_rule("d:deny99"), "new_node", f"write {RULES}:rule:99"),
    (new_rule(label=""), "new_node", ":label"),
    ("DELETE WHERE { d:firewall:eth1 ?p ?o }", "not_carried", "an Interface comes from the network"),
    (f"DELETE WHERE {{ {RULE} ?p ?o }}", "dangling", f"{RULES} :rules still points at it"),
    (f"DELETE DATA {{ {RULES} :rules {RULE} }}", "dangling", f"DELETE WHERE {{ {RULE} ?p ?o }}"),
    (replace(ROUTE, ":interface", '"eth7"'), "datatype", "whose IRI it takes"),
    (f"DELETE {{ d:dns-dmz:eth1 :mtu ?m }} INSERT {{ d:dns-dmz:eth1 :mtu ?n }} "
     "WHERE { d:dns-dmz:eth1 :mtu ?m BIND(STR(1400) AS ?n) }", "datatype", "a number without quotes"),
    # Said by the translation: the devices could not be given it.
    (replace(ETH, ":addresses", '"10.0.0.1"'), "datatype", "no prefix length"),
    (replace(RULE, ":destination", '"NEWOBJ (10.9.9.9/32)"'), "not_carried", "no address object written so"),
    (replace(RULE, ":destination", '"any"'), "not_carried", '"any (0.0.0.0/0)"'),
    (f"INSERT DATA {{ {ROUTE} :mtu 1500 }}", "not_carried", ":mtu"),
])
def test_what_is_refused_and_why(update, kind, words, source, schema):
    found = problems(update, source, schema)
    assert found and found[0].kind == kind, [(problem.kind, problem.message) for problem in found]
    text = " ".join(problem.message for problem in found)
    assert words in text and "Interface_" not in text and "Route_" not in text


def test_an_object_no_command_changes_is_refused_once(source, schema):
    """Not for its type and its keys as well."""
    found = problems("DELETE WHERE { d:firewall:arp:eth3:172.16.2.10 ?p ?o }", source, schema)
    assert [problem.kind for problem in found] == ["not_configuration"]


def test_the_limits_of_one_write_are_settings(source, schema):
    update = replace(ROUTE, ":next_hop", '"10.255.254.9"')
    assert [problem.kind for problem in problems(update, source, schema, max_triples=1)] == ["too_broad"]
    assert problems(update, source, schema, max_triples=2) == []


# --- the change as the compiler reads it ------------------------------------------------------------

def test_an_edit_undone_gives_the_first_graph_back(source, schema):
    after, _delta = edited(f"DELETE WHERE {{ {RULE} ?p ?o }} ; DELETE WHERE {{ ?s :rules {RULE} }}", source, schema)
    assert set(tr.translate(source, after).full) != set(source.full)
    back = wg.copy_graph(after)
    for triple in set(source.simple) - set(after):
        back.add(triple)
    translated = tr.translate(source, back)
    assert translated.problems == [] and set(translated.full) == set(source.full)


def test_a_loaded_graph_that_is_not_the_builds_is_refused(source):
    other = wg.copy_graph(source.simple)
    other.remove((rdf.iri("firewall:eth1"), rdf.SIMPLE.admin_status, None))
    with pytest.raises(ValueError, match="not the one"):
        tr.Source(source.full, other)


def test_a_change_touches_no_other_object(source, schema):
    after, _delta = edited(replace(ROUTE, ":next_hop", '"10.255.254.9"'), source, schema)
    changed = set(tr.translate(source, after).full) ^ set(source.full)
    assert {(sparql.compact(str(node)), sparql.compact(str(key)), str(value)) for node, key, value in changed} == {
        (":Route_firewall_default_10_1_0_0_24", ":routeNextHop", hop) for hop in ("10.255.254.1", "10.255.254.9")}


# --- the compiler's answers -------------------------------------------------------------------------

def test_the_compilers_names_are_said_as_the_simple_graphs(source, schema):
    after, _delta = edited(replace(RULE, ":destination", '"10.9.9.9/32"'), source, schema)
    translated = tr.translate(source, after)
    wording = Wording({**source.sources, **translated.nodes}, {**source.shown, **translated.shown})
    assert wording.text(":L3Interface_firewall_eth1_100 :interfaceAddress on :Subnet_10_0_0_0_24") == (
        f'{ETH} :addresses on "10.0.0.0/24"')
    assert wording.text(f"{rdf.NM_NS}FirewallRule_firewall_TRUST-DMZ_20 :fw_action") == f"{RULE} :action"
    # The layers of one interface are one object, said once in a list.
    assert wording.value([":L1Interface_firewall_eth1", ":L2Interface_firewall_eth1"]) == ["d:firewall:eth1"]
    assert wording.value({":fw_action": {"was": "accept", "now": "drop"}}) == {
        ":action": {"was": "accept", "now": "drop"}}
    # An address, a MAC address, a name of no graph stay as they are.
    for text in ("10.0.0.0/24", "02:00:0a:00:01:96", "firewall: rejected", ":Unknown_thing"):
        assert wording.text(text) == text


def test_every_object_of_the_pipelines_graph_has_a_name_in_the_simple_one(source):
    """So that no answer can name what the model never reads: a node is an object, a part or a value."""
    wording = Wording(source.sources, source.shown)
    files = set(source.full.subjects(rdf.RDF.type, OWL.Ontology))  # the header of each Turtle file, no node
    unnamed = {sparql.compact(str(node)) for node in set(source.full.subjects(rdf.RDF.type, None)) - files
               if wording.text(sparql.compact(str(node))) == sparql.compact(str(node))}
    assert unnamed == set()
