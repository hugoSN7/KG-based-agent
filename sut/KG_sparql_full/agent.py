"""KG_sparql_full: the lab's graph in the baseV2 ontology, loaded in GraphDB and read in SPARQL, with sparql-llm's
retrieval and validation.

The graph is built by this subject's own pipeline (`graph.build_graph`, graph_management/generation), in baseV2
(ontology/ontologyMultiLayers.ttl): the evidence KG_full_context reads, and the lab's declared topology for the cables
and the user endpoints, which the graph holds as inventory devices. It is built before the first turn and again after
each change the model makes to the network (KG_full_context's `GraphMessages`). The model is not handed it: each
build is loaded into a GraphDB repository (`graphdb.GraphDB.load`), and the model reads it with SPARQL.

Before the first turn, after the graph's message (what was loaded, the device names, the nodes the graph leaves
out), the subject joins what sparql-llm's agent retrieves before it answers (its `retrieve` node): the query examples
and the class schemas closest to the task, searched with the intent and each public success criterion
(`sparql.retrieval_queries`), in a message of their own that no rebuild replaces (`SparqlGraphMessages`).

The model has the three tools of sparql-llm's MCP server, written here: `search_sparql_examples`,
`search_sparql_classes`, `execute_sparql_query`. Since 3.0.0 it changes the network through the graph alone
(`GRAPH_TOOLS`): `search_sparql_update_examples` and `execute_sparql_update` change the model's copy of the graph,
each write checked (syntax, write policy, SHACL) before it is kept and loaded; `apply_graph_to_network` compiles the
difference between the graph the model started from and the edited one against the devices read afresh
(graph_management/kg2network) and sends it as one transaction (a dry run sends nothing, as often as the model likes);
then `execute_validation` and `submit_result`. The ANI's writes (update_config, update_object, rollback_config) are
not offered. After an application that changed the network the graph is rebuilt from the devices (`GraphMessages`),
and that graph becomes the model's copy and what the next application compares with: when the validation after it
shows the fault is still there, the model changes the graph again and applies it again, up to `max_applications`
times an episode, each time after an `execute_validation` of the last one. A query is checked
before it runs (`sparql.check`, verifications/syntaxical: prefixes declared, updates and federated queries
refused, sparql-llm's validation against the graph's schema as warnings), runs without inference within `query_seconds`, and comes back at most
`sparql.MAX_ROWS` rows, cut to `max_context_chars`. A SELECT's answer says when a label it writes for a node it does
not select is carried by several of the nodes it matches (verifications/content, `shared_label`). Each SPARQL call is a row of `ani_operations` (category `tool`, no
`source`: the model's call) with a `sparql` object for the record and the report.

KG_sparql_simple subclasses the adapter and the agent: the adapter's `vocabulary` (prefixes, schema, examples,
documents), `descriptions`, `graph_header` and `graph_text` are what a subject that loads the graph in other terms
changes, with the lead of the lab's nodes outside the graph (`outside_lead`, in the simple ontology's words). For the
writes, it changes the shapes (`validate_shapes`), the rules of a write (`check_write`), what the working copy is made
of (`start_writes`) and the graphs the compiler reads (`graphs_to_compile`). The rest stays this subject's.
"""
from __future__ import annotations

import collections
import dataclasses
import functools
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import rdflib
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from benchmarks.platforms.containerlab import ContainerLabANI
from sut.common.ani_report import (SUBMISSION_OPERATION, device_changes_from_ani_result, operation_summary,
                                   public_task_for_model)
from sut.common.langchain.baseline_tools import ANIArguments, ExecutionBudgetExceeded
from sut.common.langchain.baseline_tools import ExecuteValidationArguments as V2ExecuteValidationArguments
from sut.common.langchain.baseline_tools import ValidationCheck as V2ValidationCheck
from sut.common.langchain.own_reads import read_on_own_behalf
from sut.common.langchain.v2_agent import LangChainAgentV2
from sut.common.langchain.v2_tools import UpdateObjectArguments as V2UpdateObjectArguments

from sut.KG_full_context import agent as _full

from . import graph as _graph
from . import index as _index
from . import sparql
from .graph_management import apply_evidence as _evidence
from .graph_management import apply_feedback as _feedback
from .graph_management import apply_graph as _apply
from .graph_management import working_graph as _working
from .graph_management import write_compiler as _compiler
from .graph_management import write_policy as _policy
from .graphdb import DEFAULT_REPOSITORY, DEFAULT_URL, GraphDB
from .sparql_llm.formatting import format_docs
from .sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from .verifications.content import shared_labels as _shared
from .verifications.structural.gate import StructuralGate, Verdict
from .verifications.structural.shacl import Violation

KGFullContextAgent = _full.KGFullContextAgent
KGFullContextANIAdapter = _full.KGFullContextANIAdapter
KGFullContextConfig = _full.KGFullContextConfig
BUILT_BEFORE_FIRST_TURN = _full.BUILT_BEFORE_FIRST_TURN
GRAPH_SOURCE = _full.GRAPH_SOURCE
GraphMessages = _full.GraphMessages
outside_attachments = _full.outside_attachments

#: The tools of sparql-llm's MCP server, offered before KG_full_context's.
SPARQL_TOOLS = ("search_sparql_examples", "search_sparql_classes", "execute_sparql_query")
#: Every tool the model is handed, in order, by a subject that reads the graph and changes the devices
#: (KG_sparql_full before 3.0.0, KG_sparql_simple too): none today (`graph_writes`).
TOOLS = (*SPARQL_TOOLS, *_full.TOOLS)
#: The tools that change the graph: the update examples, and the update itself, checked then kept.
WRITE_TOOLS = ("search_sparql_update_examples", "execute_sparql_update")
#: The tool that carries the graph's changes to the devices, up to `MAX_APPLICATIONS` times an episode.
APPLY_TOOL = "apply_graph_to_network"
#: How many transactions an episode may send by `apply_graph_to_network`: the first, and two more when the validation
#: after one shows the fault is still there. A refusal before sending uses none.
MAX_APPLICATIONS = 3
#: Where the apply tool's description says the episode's limit, written in when the tool is made (`graph_apply_tool`).
LIMIT_SLOT = "<max_applications>"
#: The tools of the graph alone: every change to the network goes through the graph.
GRAPH_TOOLS = (*SPARQL_TOOLS, *WRITE_TOOLS, APPLY_TOOL, "execute_validation", "submit_result")
#: How many of the triples a write added or removed its answer lists.
TRIPLES_SHOWN = 40
#: How many shape violations an answer lists.
VIOLATIONS_SHOWN = 8
#: The id of the message with what the retrieval found before the first turn: no rebuild touches it.
RETRIEVED_ID = "retrieved_docs"
#: How many documents the retrieval keeps, as sparql-llm's `default_number_of_retrieved_docs`; half of them for each
#: search when there are more than three queries, as sparql-llm halves them past three steps.
RETRIEVED_EXAMPLES = 10
#: How many class schemas the retrieval before the first turn keeps: sparql-llm searches the classes a model
#: extracted from the question; here they are searched with the same queries as the examples, and fewer are kept.
RETRIEVED_CLASSES = 5
#: How many documents a search tool returns.
SEARCHED = 10


def graph_header(built: str = BUILT_BEFORE_FIRST_TURN) -> str:
    """The first line of the message about the graph, saying when it was `built`."""
    return (f"The knowledge graph of the lab, {built} from the configuration and state of its devices read through "
            "the ANI, is loaded in a SPARQL store: read it with execute_sparql_query. Its classes and predicates are "
            f"those of the # Ontology section, in the namespace of the prefix `:` <{sparql.NS}>.")


GRAPH_HEADER = graph_header()

#: Said before the device names: the names the tools take, and that a node's id is none of them.
DEVICES_LEAD = ("Devices whose configuration the graph holds, by the name the tools take (the rdfs:label of each "
                ":Device; a node's id, such as :Device_node1, is not a device name): ")
#: Said before the lab's nodes whose configuration was not read: the user endpoints, which the graph holds as
#: inventory devices (`graph.inventory_facts`).
OUTSIDE_LEAD = ("Nodes of the lab whose configuration the graph does not hold (user endpoints), by the name the tools "
                "take: the graph has each from the lab's declared topology only, as a :Device with :factKind "
                "\"inventory\", its chassis and its cabled ports, and shows its addresses only as entries in the ARP "
                "and MAC tables of the devices that learnt them. Each with the ports it shares a segment with, as the "
                "declared topology gives them (the lab as designed, not its state):")
#: The fact kind of what only the lab's declared topology states (`fact_kind.INVENTORY`).
INVENTORY = "inventory"

#: How a node is named where v2 says "as get_topology_simple lists it".
NODE = "One node name: a device's name, the rdfs:label of its :Device in the graph."
#: How a ping's source is named, where v2 says "the node".
SOURCE = ("icmp: the node the pings are sent from, by its name: a device's name (the rdfs:label of its :Device), "
          "or as the public validation names the ends of its pings. A node's id is not a node name.")


def _types(node: dict[str, Any]) -> list[str]:
    return node["type"] if isinstance(node.get("type"), list) else [node.get("type")]


def device_names(nodes: list[dict[str, Any]]) -> list[str]:
    """The label of every :Device of these nodes whose configuration was read (not the inventory's alone), sorted."""
    return sorted({str(node["label"]) for node in nodes
                   if node.get("label") and "Device" in _types(node)
                   and INVENTORY not in (node.get("values") or {}).get("factKind", [])})


def outside_block(attachments: list[str], lead: str = OUTSIDE_LEAD) -> str:
    """The lines on the lab's nodes whose configuration the graph does not hold, or nothing when there are none."""
    return "\n".join([lead, *(f"- {line}" for line in attachments)]) if attachments else ""


class UpdateObjectArguments(V2UpdateObjectArguments):
    node: str = Field(min_length=1, description=NODE)


class ValidationCheck(V2ValidationCheck):
    source: str | None = Field(default=None, description=SOURCE)


class ExecuteValidationArguments(V2ExecuteValidationArguments):
    checks: list[ValidationCheck] = Field(
        min_length=1, description=V2ExecuteValidationArguments.model_fields["checks"].description)


class SearchExamplesArguments(ANIArguments):
    question: str = Field(min_length=1, description="The question to be answered with a SPARQL query.")
    steps: list[str] | None = Field(default=None, description=(
        "The question split in standalone smaller parts, each searched too; leave empty if the question is one step."))


class SearchClassesArguments(ANIArguments):
    classes: list[str] = Field(min_length=1, description=(
        "High level concepts and potential classes of the graph, such as 'firewall rule' or 'VLAN'."))


class ExecuteSparqlArguments(ANIArguments):
    sparql_query: str = Field(min_length=1, description="One SPARQL query: SELECT, ASK, CONSTRUCT or DESCRIBE.")


class SearchUpdateExamplesArguments(ANIArguments):
    change: str = Field(min_length=1, description="The change to make to the graph, such as 'set the next hop of a "
                                                  "static route' or 'recreate a deleted firewall rule'.")


class ApplyGraphArguments(ANIArguments):
    dry_run: bool = Field(default=False, description=(
        "true: compile the graph's changes and show what the network would receive, sending nothing (as often as "
        "you like). false: send them to the network, only once your graph holds every change you believe the repair "
        "needs: each sent transaction uses one of the episode's few applications."))


class ExecuteSparqlUpdateArguments(ANIArguments):
    sparql_update: str = Field(min_length=1, description=(
        "One SPARQL update: INSERT DATA, DELETE DATA, DELETE WHERE or DELETE { } INSERT { } WHERE { }; several "
        "operations separated by `;` are one write, kept whole or not at all."))


#: The guidelines of sparql-llm's tools and prompts (`SPARQL_QUERY_GUIDELINES`, `RESOLUTION_INSTRUCTIONS`,
#: `FIX_QUERY_PROMPT`), for one graph and no endpoint.
GUIDELINES = ("Base the query on the query examples and the classes schemas, with their prefixes, classes and "
              "predicates. Use DISTINCT as much as possible, and LIMIT when you do not need every row.")

DESCRIPTIONS = {
    "search_sparql_examples": (
        "Search SPARQL query examples relevant to a question about the lab's network. Use the examples as a base to "
        "write a SPARQL query answering the question, then use search_sparql_classes to check the details of the "
        "classes and predicates used in the query. Returns each example's question and query (their names and values are made up, none of them this network's). "
        + GUIDELINES),
    "search_sparql_classes": (
        "Search classes and their schema (predicates and the types of their values) in the graph. Returns the "
        "relevant classes schemas in ShEx format."),
    "execute_sparql_query": (
        "Execute a SPARQL query on the lab's knowledge graph. The query is checked first: undeclared prefixes of "
        "the graph (:, rdf, rdfs, owl, xsd) are declared, a name of one of them written after `:` (`:rdfs:label`) "
        "is read with its own prefix (`rdfs:label`), a named inverse the graph never stores (`:hosts`) is read as "
        "the relation it is the inverse of, walked backwards (`^:hostedOn`), an update or a federated query "
        "(SERVICE) is refused, and a class the graph does not have, a predicate a class does not carry or a "
        "selected variable no pattern binds comes back as a warning beside the results. If the query returns no results, make it less restrictive (e.g. case-insensitive CONTAINS or "
        "REGEX instead of exact string match, no variable overridden with BIND), or break it down in smaller parts "
        "and check them one by one. Returns, for a SELECT, its columns and rows (at most "
        f"{sparql.MAX_ROWS}, with the total number of rows), each IRI of the graph written :local; for an ASK, a "
        "boolean; for a CONSTRUCT or DESCRIBE, the graph in Turtle. " + GUIDELINES),
}


#: The tools' descriptions where the graph is changed in SPARQL and applied to the network (`GRAPH_TOOLS`).
GRAPH_DESCRIPTIONS = {
    **DESCRIPTIONS,
    "execute_sparql_query": DESCRIPTIONS["execute_sparql_query"].replace(
        "an update or a federated query (SERVICE) is refused",
        "an update is refused (execute_sparql_update changes the graph), a federated query (SERVICE) too"),
    "search_sparql_update_examples": (
        "Search SPARQL update examples relevant to a change to make to the lab's knowledge graph: each says the "
        "change it makes (a value replaced or added, a link added, a node created, copied from a sibling or "
        "deleted) and gives its update, written with made-up IRIs and values, none of them this network's. Use one "
        "as a base for execute_sparql_update, with the IRIs and values of the nodes you found with "
        "execute_sparql_query."),
    "execute_sparql_update": (
        "Change the lab's knowledge graph with one SPARQL update: the graph alone changes, no device does "
        "(apply_graph_to_network carries the graph's changes to the devices). The update is checked as a "
        "query is (prefixes declared, a name of another prefix and a named inverse read as the graph stores them) "
        "and refused when it is no update, works on whole graphs (LOAD, CLEAR, DROP, CREATE, COPY, MOVE, ADD), names "
        "a graph (GRAPH, WITH, USING), has a blank node, a template variable its WHERE does not bind, a class or "
        "predicate the ontology does not have, or a literal of another datatype than its predicate's. It then runs "
        "on a copy of the graph and is refused when it changes nothing (with why), changes what is no configuration "
        "(a fact :factKind \"observed\", \"inventory\" or \"deployment-default\"), a node's class or name, or a "
        "fact the ontology marks not configurable, leaves a link to a node it deleted, creates a node without its "
        "class, :factKind \"configuration\", the label and the id form of its siblings, changes too many nodes at "
        "once, or breaks a rule of the graph's shapes (SHACL) that the graph kept before it. Returns the triples it "
        "added and removed, the shape violations it removed, your graph's changes not yet applied to the network "
        "(pending) and the update that undoes it."),
    "apply_graph_to_network": (
        "Carry the graph's changes to the network. The graph you edited is compared with the graph you started from "
        "(built before your first turn, or rebuilt from the devices after your last application; configuration "
        "facts only), the devices are read afresh, and the difference is compiled into ordered device commands, "
        "each with the commands that undo it; a difference the compiler cannot write refuses the whole application, "
        "with the problem of each edit it refused, and nothing is sent. dry_run=true shows what the network would "
        "receive and sends nothing, as often as you like. dry_run=false sends it as one transaction: do it only "
        "once your graph holds every change you believe the repair needs, not after each write. An episode sends "
        f"at most {LIMIT_SLOT}: a refusal before sending uses none, a transaction sent uses one, even when a "
        "device fails it (the changes that landed are then rolled back). After a transaction that changed the "
        "network, the graph is rebuilt from the devices and becomes your graph: check the network with "
        "execute_validation. Only if it shows the fault is still there, find why in the rebuilt graph, change it "
        "and apply again; an application is refused until execute_validation has checked the one before."),
}


def graph_lines(nodes: list[dict[str, Any]], report: dict[str, Any], load: dict[str, Any] | None,
                outside: list[str], built: str, rebuilt: bool, *, header: Any = graph_header,
                devices_lead: str = DEVICES_LEAD, names: list[str] | None = None, counted: str | None = None,
                outside_lead: str = OUTSIDE_LEAD) -> str:
    """The message about one build: what was loaded and when, or why it was not; the device names; the lab's nodes
    whose configuration the graph does not hold. A subject that writes the graph otherwise (KG_sparql_simple) gives
    its own `header`, `devices_lead`, device `names`, what it `counted` (`363 nodes` here) and `outside_lead`."""
    lines = [header(built)]
    stamp = time.strftime("%H:%M:%S UTC", time.gmtime())
    if load is not None and load.get("ok"):
        count = counted if counted is not None else f"{report.get('graph_nodes', len(nodes))} nodes"
        lines.append(f"Loaded at {stamp}: {count}, {load.get('triples')} "
                     "triples." + (" Every query reads this graph from now on." if rebuilt else ""))
    elif load is not None:
        lines.append(f"The graph could not be loaded into the SPARQL store: {load.get('error')}. "
                     + ("The store may now be empty or hold part of the graph: a query may miss facts."
                        if rebuilt else "execute_sparql_query answers that the graph is not loaded."))
    names = device_names(nodes) if names is None else names
    if names:
        lines.append(f"{devices_lead}{', '.join(names)}.")
    block = outside_block(list(outside), outside_lead)
    if block:
        lines.append(block)
    return "\n\n".join(lines)


def rewritten_note(rewritten: list[tuple[str, str]]) -> str:
    """What the answer says of the names `check` rewrote (`:rdfs:label` read as `rdfs:label`)."""
    pairs = ", ".join(f"{written} as {read}" for written, read in rewritten)
    return (f"read {pairs}: a name of another prefix is written with that prefix alone, without `:` before it "
            "(`:rdfs:label` would name a predicate of the graph's namespace that no node carries).")


def inverted_note(inverted: list[tuple[str, str]]) -> str:
    """What the answer says of the named inverses `check` read backwards (`:macTableOf` read as `^:hasMACTable`)."""
    pairs = ", ".join(f"{written} as {read}" for written, read in inverted)
    return (f"read {pairs}: the graph never stores a named inverse, and reads it as the relation it is the inverse "
            "of, walked backwards with `^`.")


def swapped_note(swapped: list[tuple[str, str]]) -> str:
    """What a write's answer says of the triples whose named inverse `check_update` wrote as the stored relation."""
    pairs = "; ".join(f"{written} as {stored}" for written, stored in swapped)
    return (f"wrote {pairs}: the graph never stores a named inverse, and an update that names one is written with the "
            "relation it is the inverse of, its subject and object swapped.")


def unbound_note(unbound: list[str], bound: list[str]) -> str:
    """What the answer says of the variables a SELECT projects and no pattern of its WHERE binds."""
    names = ", ".join(f"?{name}" for name in unbound)
    one = len(unbound) == 1
    binds = ", ".join(f"?{name}" for name in bound) or "no variable"
    return (f"{names} {'is' if one else 'are'} selected but no pattern of the query binds {'it' if one else 'them'}: "
            f"{'its column is' if one else 'their columns are'} empty in every row, which says nothing of the graph. "
            f"The query binds {binds}.")


def iri_string_note(strings: list[str], namespace: str) -> str:
    """What the answer says of the strings a query writes as a prefixed name (`":L3Interface"`)."""
    one = len(strings) == 1
    return (f"{', '.join(strings)} {'is a string' if one else 'are strings'} written as a prefixed name, which no "
            f"value of the graph equals or starts with: STR() of a node is its whole IRI (\"{namespace}...\"), and a "
            "label is a name on the device. Compare the node itself (`?x = :Device_node1`, `?x a :Device`) or its "
            "rdfs:label.")


def disjoint_note(groups: list[list[str]]) -> str:
    """What the answer says of the groups of variables of a SELECT that no pattern links."""
    listed = "; ".join(" ".join(f"?{name}" for name in group) for group in groups)
    return (f"the patterns fall into {len(groups)} groups that share no variable ({listed}): each row of one group is "
            "paired with each row of the others, so a value of one group says nothing of the others on its row. "
            "Link the groups by a variable (the node they are about), or query them apart.")


#: How many of the nodes a shared label matches its note names.
SHARED_SHOWN = 6


def shared_label_note(shared: _shared.SharedLabel, vocabulary: sparql.Vocabulary = sparql.FULL) -> str:
    """What the answer says of a label the query writes for a node it does not select, which several nodes it
    matches carry (`verifications/content/shared_labels.py`): the nodes, and how to keep one."""
    ids = [sparql.compact(node, vocabulary) for node in shared.nodes]
    listed = ", ".join(ids[:SHARED_SHOWN]) + (", ..." if len(ids) > SHARED_SHOWN else "")
    variable = f"?{shared.variable}"
    word = sparql.local_name(shared.predicate)
    note = (f'"{shared.label}" is the {word} of {len(ids)} nodes this query matches ({listed}), and {variable} is not '
            f"selected: a row does not say which of them it comes from, unless another column does. Select {variable}")
    if shared.path and shared.device is not None:
        steps = "/".join(("^" if backwards else "") + sparql.compact(predicate, vocabulary)
                         for predicate, backwards in shared.path)
        name = sparql.compact(vocabulary.device_name, vocabulary)
        note += f', or keep one of them ({variable} {steps}/{name} "{shared.device}")'
    return note + "."


@functools.cache
def _update_documents(vocabulary: sparql.Vocabulary) -> tuple[Any, ...]:
    """The update examples of `vocabulary`, as the index holds them, sorted by IRI."""
    if vocabulary.update_examples_file is None:
        return ()
    docs = SparqlExamplesLoader(sparql.ENDPOINT, examples_file=str(vocabulary.update_examples_file),
                                doc_type=_index.UPDATES).load()
    return tuple(sorted(docs, key=lambda doc: str(doc.metadata.get("iri"))))


def violation_line(violation: Violation, vocabulary: sparql.Vocabulary = sparql.FULL) -> str:
    """One shape violation as an answer says it: the node, the predicate and the value, the rule, the shape."""
    def name(text: str | None) -> str:
        return sparql.compact(text, vocabulary) if text and "://" in text and not text.startswith('"') else (text or "")
    where = " ".join(part for part in (name(violation.focus), name(violation.path), violation.value or "") if part)
    shape = f" ({violation.shape})" if violation.shape else ""
    return f"{where}: {violation.message}{shape}"


def violation_lines(violations: tuple[Violation, ...] | list[Violation],
                    vocabulary: sparql.Vocabulary = sparql.FULL) -> list[str]:
    lines = [violation_line(violation, vocabulary) for violation in violations[:VIOLATIONS_SHOWN]]
    if len(violations) > VIOLATIONS_SHOWN:
        lines.append(f"... and {len(violations) - VIOLATIONS_SHOWN} more")
    return lines


def shown_triples(lines: list[str]) -> list[str]:
    more = len(lines) - TRIPLES_SHOWN
    return lines[:TRIPLES_SHOWN] + ([f"... and {more} more"] if more > 0 else [])


def structural_note(verdict: Verdict) -> str:
    """What an accepted write's answer says of the shapes."""
    if verdict.checked:
        remaining = (f"; {verdict.remaining} violation(s) the graph had before your write remain"
                     if verdict.remaining else "")
        return f"no rule of the graph's shapes broken{remaining}"
    if verdict.error:
        return f"not checked: the shapes could not be validated ({verdict.error})"
    return "not checked: the structural check is off"


#: What an apply's answer says to do next: after a dry run, after the transaction was sent, after it failed
#: (`next_after_sent`). `{left}` is how many applications the episode has left.
PREVIEW_NEXT = ("Nothing was sent. This is what apply_graph_to_network() would send, change by change in this order, "
                "each with the commands that undo it. Preview again after any further write; apply only once your "
                "graph holds every change you believe the repair needs ({left} application(s) left).")
#: After a transaction: the network received it, or a device failed it and something stayed (or may have), or nothing
#: stayed on the network.
APPLIED_HEAD = ("The network received the graph's changes. The graph is rebuilt from the devices before your next turn "
                "and becomes your graph.")
FAILED_CHANGED_HEAD = ("A device failed the transaction{rolled_back}. The graph is rebuilt from the devices before your "
                       "next turn and becomes your graph: an edit the network did not keep is not in it.")
FAILED_UNCHANGED_HEAD = ("A device failed the transaction{rolled_back}, and no change stayed on the network: your graph "
                         "and the network are as they were before it.")
#: What comes after that: the validation, then submit or apply again; another try at what a device refused; or no
#: application left.
VALIDATE_THEN = ("Check the network with execute_validation. If the task's goals are met, call submit_result. Only if "
                 "the fault is still there, find why in the rebuilt graph, change it (your writes change the rebuilt "
                 "graph, and the next application compares with it) and apply again ({left} application(s) left), "
                 "not before that validation.")
RETRY_THEN = ("Change your graph where the error shows a device refused it, then apply again ({left} application(s) "
              "left).")
NONE_LEFT = ("No application is left in this episode: no write is taken any more. Check the network with "
             "execute_validation, then submit_result.")
#: What a submission sent back for want of an application says.
UNAPPLIED_PUSHBACK = ("Not submitted: your graph holds {count} change(s) never applied to the network (pending): no "
                      "device has them. apply_graph_to_network carries them to the network (dry_run=true shows what "
                      "it would send), and execute_validation checks the network after it. If you still want to "
                      "submit without applying them, submit again: it will be accepted.")
#: The tool sets of the graph surface, as the record names them (`graph_tool_access`).
TOOL_SETS = {"sparql_read": SPARQL_TOOLS, "sparql_write": WRITE_TOOLS, "apply": (APPLY_TOOL,)}


#: What an accepted write's answer says to do next.
WRITE_NEXT = ("Only the graph changed: no device did. Read it back with execute_sparql_query if you need to. Write "
              "every change the repair needs first; once you believe the graph holds the whole repair, preview what "
              "the network would receive with apply_graph_to_network(dry_run=true), then apply it with "
              "apply_graph_to_network(). Do not apply after each write: each application is a transaction on the "
              "devices, and the episode has {left} left.")


#: Said under a graph rebuilt after an application, which the model's writes now change.
RESTARTED = ("This graph is now yours: the devices as your last application left them. execute_sparql_update changes "
             "it, and the next apply_graph_to_network compares your graph with it; an edit the network did not keep "
             "is not in it.")
#: Said under a graph that could not be rebuilt after an application.
NOT_RESTARTED = ("No change can be compiled against the network after your application, so no write and no application "
                 "is taken any more. Check the network with execute_validation, then submit_result.")


def restarted_note(left: int) -> str:
    """What is said under a graph rebuilt after an application, with the `left` applications of the episode."""
    if left <= 0:
        return f"{RESTARTED} No application is left in this episode: no write is taken any more."
    return f"{RESTARTED} {left} application(s) left."


def next_after_sent(ok: bool, changed: bool, rolled_back: str, left: int) -> str:
    """What a sent transaction's answer says to do next: whether it was taken (`ok`), whether the network changed
    (`changed`: a rebuild follows), how a failure was compensated, and how many applications are `left`."""
    head = (APPLIED_HEAD if ok else FAILED_CHANGED_HEAD if changed else FAILED_UNCHANGED_HEAD).format(
        rolled_back=rolled_back)
    if left <= 0:
        return f"{head} {NONE_LEFT}"
    return f"{head} {(VALIDATE_THEN if changed else RETRY_THEN).format(left=left)}"


def retrieved_text(examples: list[dict[str, Any]], classes: list[dict[str, Any]]) -> str:
    """The retrieval's message, sorted by score as sparql-llm sorts it and written by its `format_docs`."""
    docs = sorted([*examples, *classes], key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True)
    return ("Documents retrieved for this task before your first turn (query examples, with the question each answers "
            "and its query, their names and values are made up, none of them this network's, and classes schemas in ShEx) that will help you query the graph:\n"
            + format_docs(docs))


def updates_text(catalog: list[tuple[str, str]]) -> str:
    """What the retrieval adds where the model changes the graph: every update example, by the change it makes. None
    is given in full: the intent does not say the fault, so those closest to it were the same whatever the fault
    (VyOS forwarding first), and the model took them for its repair."""
    return ("Every update example, by the change it makes (search_sparql_update_examples gives its update; "
            "their names and values are made up, none of them this network's):\n"
            + "\n".join(f"- {name}: {change}" for name, change in catalog))


def documents_record(docs: list[dict[str, Any]],
                     vocabulary: sparql.Vocabulary = sparql.FULL) -> list[dict[str, Any]]:
    kinds = {_index.EXAMPLES: "example", _index.UPDATES: "update_example"}
    return [{"id": _index.document_id(doc, vocabulary), "type": kinds.get(doc.get("doc_type"), "class"),
             "score": round(float(doc.get("_relevance_score") or 0.0), 6)} for doc in docs]


def _change_view(change: dict[str, Any]) -> dict[str, Any]:
    """One change of an ANI transaction as the model reads it: its device, its commands, and how it went."""
    result = change.get("result") or {}
    view = {"target": change.get("target"), "commands": change.get("commands") or [], "ok": result.get("ok") is True}
    detail = str(result.get("stderr") or result.get("reason") or "").strip()
    if not view["ok"] and detail:
        view["error"] = detail[:400]
    return view


def network_changed(result: dict[str, Any]) -> bool:
    """Whether a sent transaction changed the network or may have: a change a device confirmed (compensated or not),
    or an outcome nobody knows. The graph is rebuilt from the devices after such a one (`_after_dispatch`), and the
    rebuilt graph is the next application's reference; after any other, nothing is rebuilt and the reference stays."""
    if result.get("indeterminate"):
        return True
    return any((change.get("result") or {}).get("ok") is True for change in result.get("changes") or []
               if isinstance(change, dict))


def applied_view(result: dict[str, Any], left: int) -> dict[str, Any]:
    """A transaction the apply sent, as the model reads it: each change and how it went, the compensation when a
    device failed it, and what comes next, with the `left` applications of the episode. The record keeps the ANI's
    whole result."""
    ok = result.get("ok") is True
    view: dict[str, Any] = {"ok": ok, "applied": ok, "transaction_id": result.get("transaction_id"),
                            "changes": [_change_view(change) for change in result.get("changes") or []
                                        if isinstance(change, dict)]}
    if result.get("error"):
        view["error"] = str(result["error"])[:800]
    if result.get("indeterminate"):
        view["indeterminate"] = True
    plan = result.get("graph_plan") or {}
    view["graph_plan"] = {key: plan[key] for key in ("change_count", "commands", "devices", "rolled_back",
                                                     "rollback_skipped") if key in plan}
    rollback = result.get("rollback")
    if isinstance(rollback, dict):
        view["rollback"] = {"ok": rollback.get("ok") is True,
                            "changes": [_change_view(change) for change in rollback.get("changes") or []
                                        if isinstance(change, dict)],
                            **({"error": str(rollback["error"])[:400]} if rollback.get("error") else {})}
    rolled_back = (", and the changes that landed were rolled back" if plan.get("rolled_back") else
                   ", and its rollback failed" if "rollback" in view else "")
    view["applications_left"] = left
    view["next"] = next_after_sent(ok, network_changed(result), rolled_back, left)
    return view


def fitted(view: dict[str, Any], limit: int) -> str:
    """The answer as JSON, cut at `limit` characters with a line saying so."""
    text = json.dumps(view, ensure_ascii=False)
    if len(text) <= limit:
        return text
    return text[:limit] + f" [cut: {len(text) - limit} more characters]"


@dataclass(frozen=True)
class KGSparqlFullConfig(KGFullContextConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_FULL"
    #: The GraphDB the graph is loaded into and queried in, and its repository (`deploy/graphdb`).
    graphdb_url: str = DEFAULT_URL
    graphdb_repository: str = DEFAULT_REPOSITORY
    #: GraphDB's timeout for one query, in seconds.
    query_seconds: float = 60.0
    #: Where the retrieval's index is kept, and the model it is embedded with.
    index_directory: str = str(_index.DEFAULT_DIRECTORY)
    embedding_model: str = _index.DEFAULT_MODEL
    #: The structural gate of the graph's writes (verifications/structural): off for an ablation.
    shacl: bool = True
    #: How much one write may change (`write_policy.check_delta`, `too_broad`).
    max_write_triples: int = _policy.MAX_WRITE_TRIPLES
    max_write_subjects: int = _policy.MAX_WRITE_SUBJECTS
    #: How many transactions an episode may send by `apply_graph_to_network` (at least 1).
    max_applications: int = MAX_APPLICATIONS

    @classmethod
    def from_env(cls) -> "KGSparqlFullConfig":
        config = super().from_env()
        prefix = cls.ENV_PREFIX
        return dataclasses.replace(
            config,
            graphdb_url=os.getenv(f"{prefix}_GRAPHDB_URL") or cls.graphdb_url,
            graphdb_repository=os.getenv(f"{prefix}_GRAPHDB_REPOSITORY") or cls.graphdb_repository,
            query_seconds=float(os.getenv(f"{prefix}_QUERY_SECONDS") or cls.query_seconds),
            index_directory=os.getenv(f"{prefix}_INDEX_DIRECTORY") or cls.index_directory,
            embedding_model=os.getenv(f"{prefix}_EMBEDDING_MODEL") or cls.embedding_model,
            shacl=(os.getenv(f"{prefix}_SHACL") or "on").strip().lower() not in ("off", "0", "false", "no"),
            max_write_triples=int(os.getenv(f"{prefix}_MAX_WRITE_TRIPLES") or cls.max_write_triples),
            max_write_subjects=int(os.getenv(f"{prefix}_MAX_WRITE_SUBJECTS") or cls.max_write_subjects),
            max_applications=max(1, int(os.getenv(f"{prefix}_MAX_APPLICATIONS") or cls.max_applications)),
        )


class KGSparqlFullANIAdapter(KGFullContextANIAdapter):
    """KG_full_context's adapter, which loads each graph it builds into GraphDB and offers the SPARQL tools."""

    #: How the graph is built: this subject's pipeline, in baseV2 (`graph.build_graph`); a test stands in for it.
    build_turtle = staticmethod(_graph.build_graph)
    #: The graph's terms: its queries' prefixes, its schema, its documents (KG_sparql_simple has its own).
    vocabulary: ClassVar[sparql.Vocabulary] = sparql.FULL
    #: The SPARQL tools' descriptions, and the arguments of the two v2 tools that name a node.
    descriptions: ClassVar[dict[str, str]] = GRAPH_DESCRIPTIONS
    update_object_arguments: ClassVar[type] = UpdateObjectArguments
    execute_validation_arguments: ClassVar[type] = ExecuteValidationArguments
    #: Said before the lab's nodes whose configuration the graph does not hold.
    outside_lead: ClassVar[str] = OUTSIDE_LEAD
    #: Where the builds are written, under the artifact directory.
    artifact_name: ClassVar[str] = "kg_sparql_full"
    #: Whether the model changes the graph (`execute_sparql_update`) rather than the devices.
    graph_writes: ClassVar[bool] = True
    #: The forms of the query examples the retrieval before the first turn keeps, None for all of them. The ASKs and
    #: DESCRIBEs check or detail what a SELECT already found, and took the place of the SELECTs that survey the lab
    #: (`routed_interfaces`, the interfaces and their admin status). `search_sparql_examples` still finds them.
    first_turn_forms: ClassVar[tuple[str, ...] | None] = ("SELECT",)
    #: The structural check of a graph, None for baseV2's shapes (`verifications/structural/shacl`).
    validate_shapes: ClassVar[Any] = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.graphdb: GraphDB | None = None
        self.index: _index.Index | None = None
        self.query_seconds = 60.0
        self.graph_call_limit: int | None = None
        #: Whether `configure` ran: it runs once an episode.
        self.configured = False
        #: The directory of the last build, which the load reads.
        self.built_directory: Path | None = None
        #: The build the repository holds: 0 for the one before the first turn, n after the n-th rebuild; None while
        #: it holds none whole (no load yet, or the last one failed).
        self.graph_version: int | None = None
        #: The schema a query is checked against: the base schema and what the last build loaded holds.
        self.schema = sparql.schema_for_validation(vocabulary=self.vocabulary)
        #: The last build's Turtle, in rdflib: what GraphDB holds once it is loaded, where a shared label's nodes
        #: are found (`verifications/content`).
        self.graph: Any = None
        #: What the retrieval before the first turn did, for the record.
        self.retrieval: dict[str, Any] | None = None
        #: The SPARQL calls made, and those refused past `graph_call_limit`.
        self.graph_calls = 0
        self.graph_refused = 0
        #: The graph the model edits, and the one it started from (`graph_management/working_graph`): set when the
        #: graph built before the first turn is loaded, and again from the graph rebuilt after each application that
        #: changed the network, which the next application compares with.
        self.working: _working.WorkingGraph | None = None
        #: The working graphs before the current one, in order: one per application that changed the network.
        self.earlier_graphs: list[_working.WorkingGraph] = []
        #: Why the graph could not be rebuilt after the last application, or None: no change is compiled after it.
        self.rebuild_error: str | None = None
        #: The structural check of each write, against the shapes (verifications/structural).
        self.gate = StructuralGate(enabled=False)
        #: What the compiler of the network would refuse of each write (`graph_management/write_compiler`): set with
        #: `working`, against the graph it started from.
        self.write_compiler: _compiler.WriteCompiler | None = None
        self.max_write_triples = _policy.MAX_WRITE_TRIPLES
        self.max_write_subjects = _policy.MAX_WRITE_SUBJECTS
        #: Held by a write from its check to its load, and by a query: none reads the store while it is reloaded.
        self.graph_lock = threading.RLock()
        #: Each transaction `apply_graph_to_network` sent, in order (`graph_apply.applications`), and how many an
        #: episode may send.
        self.applications: list[dict[str, Any]] = []
        self.max_applications = MAX_APPLICATIONS
        #: Every apply call, as the record files it (`apply_feedback.apply_call_record`, `graph_apply.history`).
        self.apply_history: list[dict[str, Any]] = []
        #: The one submission sent back while the graph held changes never applied, or None.
        self.unapplied_pushback: dict[str, Any] | None = None

    def configure(self, *, graphdb: GraphDB, index: _index.Index, query_seconds: float,
                  graph_call_limit: int | None, shacl: bool = True,
                  max_write_triples: int = _policy.MAX_WRITE_TRIPLES,
                  max_write_subjects: int = _policy.MAX_WRITE_SUBJECTS,
                  max_applications: int = MAX_APPLICATIONS) -> None:
        self.configured = True
        self.graphdb, self.index = graphdb, index
        self.query_seconds, self.graph_call_limit = query_seconds, graph_call_limit
        self.gate = StructuralGate(enabled=shacl and self.graph_writes, validate=self.validate_shapes)
        self.max_write_triples, self.max_write_subjects = max_write_triples, max_write_subjects
        self.max_applications = max(1, max_applications)

    def applications_left(self) -> int:
        """How many transactions the episode may still send."""
        return max(0, self.max_applications - len(self.applications))

    # --- the graph -------------------------------------------------------------------------

    def build_graph(self, adapter: Any, directory: Path, source: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
        """The build (called as KG_full_context calls its static one, the adapter first), and where it wrote the
        Turtle the load reads."""
        self.built_directory = Path(directory)
        return self.build_turtle(adapter, directory, source)

    def graph_directory(self) -> Path:
        episode = re.sub(r"[^A-Za-z0-9._-]+", "_", str(self.task.get("scenario_id") or "episode"))
        return self.artifact_directory / self.artifact_name / f"{episode}-{time.strftime('%Y%m%dT%H%M%S')}"

    def load_graph(self, version: int) -> dict[str, Any]:
        """Load the last build into GraphDB: the repository emptied, each Turtle file sent, its size checked against
        the build's triples. The schema queries are checked against becomes the build's."""
        directory = Path(self.built_directory or self.graph_directory())
        try:
            turtle = sparql.read_turtle(directory)
        except Exception as exc:  # noqa: BLE001 - the episode goes on, and the message says why
            return {**(self.graphdb.describe() if self.graphdb else {}), "ok": False,
                    "error": f"the Turtle could not be read: {type(exc).__name__}: {exc}"[:400]}
        self.schema = sparql.schema_for_validation(turtle, self.vocabulary)
        self.graph = turtle
        if self.graphdb is None:
            return {"ok": False, "error": "no GraphDB is configured"}
        with self.graph_lock:
            load = self.graphdb.load(directory, expected=len(turtle))
            self.graph_version = version if load.get("ok") else None
            if self.graph_writes and load.get("ok") and (version == 0 or self.awaiting_rebuild()):
                # Before the first turn, and after an application that changed the network: the graph the devices
                # now give is the model's copy, and what the next application compares with.
                if self.working is not None:
                    self.earlier_graphs.append(self.working)
                self.rebuild_error = None
                self.start_writes(turtle, directory)
        return {**load, "graph_version": self.graph_version}

    def awaiting_rebuild(self) -> bool:
        """Whether a transaction changed the network after the model's copy was made: that copy is sealed, and the
        next is the graph rebuilt from the devices (`load_graph`)."""
        return self.working is not None and self.working.sealed

    def start_writes(self, turtle: rdflib.Graph, directory: Path) -> None:
        """The graph the episode starts from: sealed, the model's copy made of it, and its shapes' baseline validated
        in a thread while the model reads."""
        self.working = _working.WorkingGraph(turtle, directory, self.vocabulary.namespace)
        self.write_compiler = _compiler.WriteCompiler(self.working.initial)
        self.gate.prime(turtle)

    def graph_header(self, built: str) -> str:
        """The first line of the message about the graph, saying when it was `built`."""
        return graph_header(built)

    def graph_text(self, nodes: list[dict[str, Any]], report: dict[str, Any], load: dict[str, Any] | None,
                   outside: list[str], built: str, rebuilt: bool) -> str:
        """The message about one build (`graph_lines`)."""
        return graph_lines(nodes, report, load, outside, built, rebuilt)

    def graph_message(self) -> str:
        """The message about the graph built before the first turn and loaded into GraphDB, or why it is not."""
        self.first_directory = self.graph_directory()
        nodes, report = self.build_graph(self, self.first_directory, GRAPH_SOURCE)
        outside = _graph.nodes_outside_graph(self.ani)
        topology = read_on_own_behalf(self, "get_topology", {}, GRAPH_SOURCE) if outside else None
        self.outside = attachments = outside_attachments(topology, outside)
        if nodes is None:
            message = (f"{self.graph_header(BUILT_BEFORE_FIRST_TURN)}\n\nThe knowledge graph could not be built: "
                       f"{report.get('error')}")
            if attachments:
                message += "\n\n" + outside_block(attachments, self.outside_lead)
            extra: dict[str, Any] = {}
        else:
            load = self.load_graph(0)
            message = self.graph_text(nodes, report, load, attachments, BUILT_BEFORE_FIRST_TURN, False)
            extra = {"graphdb": load}
        self.knowledge_graph = {**report, **extra, "nodes_outside_graph": attachments, "chars": len(message)}
        load_seconds = (extra.get("graphdb") or {}).get("seconds")
        if isinstance(report.get("seconds"), (int, float)) and isinstance(load_seconds, (int, float)):
            # The preparation before the first turn is the build, then the load: `seconds` counts both, as a
            # rebuild's do (`graph_after_change` times its whole message).
            self.knowledge_graph.update(build_seconds=report["seconds"],
                                        seconds=round(report["seconds"] + load_seconds, 3))
        return message

    def rebuilt_message(self, nodes: list[dict[str, Any]], built: str) -> tuple[str, dict[str, Any]]:
        """A graph rebuilt after a change, loaded in place of the one before; where the model writes the graph, said
        to be its graph from now on (`restarted_note`)."""
        before = self.working
        load = self.load_graph(len(self.graph_rebuilds) + 1)
        text = self.graph_text(nodes, {"graph_nodes": len(nodes)}, load, self.outside, built, True)
        if self.graph_writes and self.working is not None and self.working is not before:
            text += "\n\n" + restarted_note(self.applications_left())
        return text, {"graphdb": load}

    def graph_after_change(self, changes: list[dict[str, Any]]) -> tuple[str, bool]:
        """KG_full_context's rebuild after a change. Where the model writes the graph and the graph the devices give
        could not be built or loaded, no change is compiled after the application: the message says so, and every
        later write and application is refused with why (`rebuild_error`)."""
        message, rebuilt = super().graph_after_change(changes)
        if self.graph_writes and self.awaiting_rebuild():
            record = self.graph_rebuilds[-1] if self.graph_rebuilds else {}
            self.rebuild_error = str(record.get("error") or (record.get("graphdb") or {}).get("error")
                                     or "the graph could not be loaded")[:400]
            message += "\n\n" + NOT_RESTARTED
        return message, rebuilt

    # --- the retrieval before the first turn -------------------------------------------------

    def retrieved_message(self) -> str | None:
        """sparql-llm's `retrieve`: the examples and class schemas closest to the task, searched with its intent and
        each success criterion as the model reads them, or why there are none."""
        started = time.monotonic()
        queries = sparql.retrieval_queries(public_task_for_model(self.task))
        # sparql-llm halves k past 3 steps, its question not counted: here the criteria, the intent not counted.
        limit = max(1, RETRIEVED_EXAMPLES // 2) if len(queries) - 1 > 3 else RETRIEVED_EXAMPLES
        record: dict[str, Any] = {"queries": queries, "model": self.index.model_name if self.index else None}
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            if not queries:
                raise RuntimeError("the task has no intent nor success criterion to search with")
            examples = self.index.search(queries, _index.EXAMPLES, limit, self.first_turn_forms)
            classes = self.index.search(queries, _index.CLASSES, RETRIEVED_CLASSES)
            message = retrieved_text(examples, classes)
            if self.graph_writes:
                message += "\n\n" + updates_text(self.update_catalog())
            record.update(ok=True, documents=documents_record(sorted(
                [*examples, *classes], key=lambda doc: doc.get("_relevance_score") or 0.0, reverse=True),
                self.vocabulary))
        except Exception as exc:  # noqa: BLE001 - the episode goes on without them, and the message says why
            message = ("No query examples or classes schemas could be retrieved for this task before your first "
                       f"turn: {type(exc).__name__}: {exc}"[:600] + ". search_sparql_examples and "
                       "search_sparql_classes may still answer.")
            record.update(ok=False, documents=[], error=f"{type(exc).__name__}: {exc}"[:400])
        self.retrieval = {**record, "chars": len(message), "seconds": round(time.monotonic() - started, 3)}
        return message

    # --- the SPARQL tools --------------------------------------------------------------------

    def _sparql_call(self, operation: str, arguments: dict[str, Any], run: Any) -> str:
        """One SPARQL read: `_graph_call`, its record under `sparql`."""
        return self._graph_call(operation, arguments, run, "sparql")

    def _graph_call(self, operation: str, arguments: dict[str, Any], run: Any, record: str) -> str:
        """One graph tool call, read or write: refused past the deadline, after the submission or past
        `graph_call_limit`, then run, answered to the model as JSON and filed in `ani_operations` with its object
        under `record` (`sparql` for a read, `graph_write` for a write)."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded("execution budget exhausted before a graph tool call")
        started = time.monotonic()
        if self.trace.submission is not None:
            answer, details = {"ok": False, "error": "the episode ended with submit_result; this call was not sent",
                               "dispatched": False}, {}
        elif self.graph_call_limit is not None and self.graph_calls >= self.graph_call_limit:
            self.graph_refused += 1
            answer, details = {"ok": False, "dispatched": False,
                               "error": f"the graph call limit ({self.graph_call_limit} calls) is reached: "
                                        "this call was not sent"}, {}
        else:
            self.graph_calls += 1
            answer, details = run()
        result = {"operation": operation, **answer}
        event = operation_summary(operation, result, time.monotonic() - started, arguments)
        event["artifact_ref"] = None
        event[record] = details
        if answer.get("ok") and "text" in answer:
            # The documents a search found, as sparql-llm writes them: their queries and shapes stay readable.
            reply = str(answer["text"])
        else:
            reply = json.dumps(answer, ensure_ascii=False)
        # Printed with the call, shortened: a query's rows reach the run's page as they come.
        self.trace.record(event, answer=reply)
        if not answer.get("ok"):
            self.trace.failed_operations += 1
        return reply

    def _search(self, queries: list[str], doc_type: str) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            if self.index is None:
                raise RuntimeError("no index is configured")
            docs = self.index.search(queries, doc_type, SEARCHED)
        except Exception as exc:  # noqa: BLE001 - answered to the model
            error = f"the search failed: {type(exc).__name__}: {exc}"[:400]
            return {"ok": False, "error": error}, {"queries": queries, "doc_type": doc_type, "documents": []}
        text = format_docs(docs) or "No document found."
        if len(text) > self.max_context_chars:
            text = text[: self.max_context_chars] + "\n[cut: search with fewer or narrower terms to read the rest]"
        return {"ok": True, "text": text}, {"queries": queries, "doc_type": doc_type,
                                                 "documents": documents_record(docs, self.vocabulary)}

    def _execute(self, query: str) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.graph_lock:
            return self._execute_query(query)

    def _execute_query(self, query: str) -> tuple[dict[str, Any], dict[str, Any]]:
        checked = sparql.check(query, self.schema, self.vocabulary)
        details: dict[str, Any] = {
            "query": query, "fixed_query": checked.fixed_query, "form": checked.form,
            "rewritten": [list(pair) for pair in checked.rewritten],
            "inverted": [list(pair) for pair in checked.inverted],
            "validation_errors": checked.errors, "unbound": checked.unbound, "iri_strings": checked.iri_strings,
            "disjoint": checked.disjoint, "shared_labels": [],
            "graph_version": self.graph_version, "edit": self.working.version if self.working else None,
            "repository": self.graphdb.repository if self.graphdb else None,
            "rows": None, "rows_shown": None, "truncated": False, "graphdb_seconds": None}
        if checked.refusal is not None:
            details["refusal"] = checked.refusal
            return {"ok": False, "dispatched": False, "error": f"refused: {checked.refusal}"}, details
        if self.graphdb is None or self.graph_version is None:
            reason = ((self.knowledge_graph or {}).get("graphdb") or {}).get("error") or (
                self.knowledge_graph or {}).get("error") or "no graph was loaded"
            return {"ok": False, "dispatched": False, "error": f"the graph is not loaded in the SPARQL store: "
                                                               f"{reason}"[:600]}, details
        remaining = (self.deadline - time.monotonic()) if self.deadline is not None else self.query_seconds
        answer = self.graphdb.query(checked.sent, checked.form, max(1.0, min(self.query_seconds, remaining)))
        details["graphdb_seconds"] = answer.seconds
        head: dict[str, Any] = {"ok": answer.ok, "form": checked.form}
        if checked.fixed_query:
            head["query_run"] = checked.sent
        if checked.rewritten:
            head["rewritten"] = rewritten_note(checked.rewritten)
        if checked.inverted:
            head["inverted"] = inverted_note(checked.inverted)
        if checked.errors:
            head["schema_warnings"] = checked.errors
        if checked.unbound:
            head["unbound"] = unbound_note(checked.unbound, checked.bound)
        if checked.iri_strings:
            head["iri_strings"] = iri_string_note(checked.iri_strings, self.vocabulary.namespace)
        if checked.disjoint:
            head["disjoint_patterns"] = disjoint_note(checked.disjoint)
        if not answer.ok:
            return {**head, "error": answer.error}, details
        if checked.form == "SELECT":
            try:
                shared = _shared.shared_labels(checked.sent, self.graph, self.vocabulary.device_class,
                                               self.vocabulary.names, self.vocabulary.device_name)
            except Exception as exc:  # noqa: BLE001 - the answer goes without the note, and the record says why
                shared, details["shared_labels_error"] = [], f"{type(exc).__name__}: {exc}"[:300]
            details["shared_labels"] = [{"variable": item.variable, "label": item.label, "nodes": len(item.nodes)}
                                        for item in shared]
            if shared:
                head["shared_label"] = " ".join(shared_label_note(item, self.vocabulary) for item in shared)
        overhead = len(json.dumps(head, ensure_ascii=False)) + 32
        results = sparql.format_results(checked.form, answer.payload, max(256, self.max_context_chars - overhead),
                                         vocabulary=self.vocabulary)
        details.update(rows=results.rows, rows_shown=results.shown, truncated=results.truncated)
        body = results.text if checked.form in ("CONSTRUCT", "DESCRIBE") else json.loads(results.text)
        return {**head, "results": body}, details

    # --- the graph's writes -------------------------------------------------------------------

    def _write(self, update: str) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.graph_lock:
            return self._write_graph(update)

    def _write_graph(self, update: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """One write, kept whole or not at all: checked (`sparql.check_update`), run on a copy of the graph
        (`WorkingGraph.trial`), its delta checked (`write_policy.check_delta`, the structural gate), then kept and
        loaded into GraphDB (`WorkingGraph.commit`)."""
        started = time.monotonic()
        work = self.working
        details: dict[str, Any] = {
            "update": update, "fixed_update": None, "operations": [], "rewritten": [], "inverted": [],
            "schema_warnings": [], "kind": None, "refusal": None, "policy": [], "added": 0, "removed": 0,
            "nodes": [], "shacl": None, "edit": work.version if work else None, "graph_version": self.graph_version,
            "seconds": {}}

        def refused(kind: str, reason: str, **extra: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            details.update(kind=kind, refusal=reason)
            details["seconds"]["total"] = round(time.monotonic() - started, 3)
            return {"ok": False, "dispatched": False, "kind": kind, "error": f"refused: {reason}", **extra}, details

        if work is not None and work.sealed:
            return refused(*self.sealed_refusal())
        if self.applications and not self.applications_left():
            return refused("applied", f"every application of this episode was made ({len(self.applications)}): a "
                                      "write would never reach the network. Check the network with "
                                      "execute_validation, then submit_result.")
        if work is None or self.graph_version is None:
            reason = ((self.knowledge_graph or {}).get("graphdb") or {}).get("error") or (
                self.knowledge_graph or {}).get("error") or "no graph was loaded"
            return refused("no_graph", f"the graph is not loaded in the SPARQL store: {reason}"[:600])
        checked = sparql.check_update(update, self.schema, self.vocabulary)
        details.update(fixed_update=checked.fixed_update, operations=list(checked.operations),
                       rewritten=[list(pair) for pair in checked.rewritten],
                       inverted=[list(pair) for pair in checked.inverted], schema_warnings=list(checked.warnings))
        if checked.refusal is not None:
            return refused(checked.kind or "syntax", checked.refusal)
        clock = time.monotonic()
        try:
            after, delta = work.trial(checked.prepared)
        except Exception as exc:  # noqa: BLE001 - rdflib could not run it: the model reads why
            return refused("evaluation", f"the update could not be run: {type(exc).__name__}: {exc}"[:600])
        details["seconds"]["trial"] = round(time.monotonic() - clock, 3)
        details.update(added=len(delta.added), removed=len(delta.removed),
                       nodes=sorted(sparql.compact(str(node), self.vocabulary) for node in delta.subjects))
        if delta.empty:
            return refused("no_change", "the update changes nothing: "
                           + _working.no_change_reason(checked.prepared, work.graph, work.namespace))
        clock = time.monotonic()
        problems = self.check_write(after, delta)
        details["seconds"]["policy"] = round(time.monotonic() - clock, 3)
        if self.write_compiler is not None and self.write_compiler.error:
            details["compiler_error"] = self.write_compiler.error
        if problems:
            details["policy"] = [{"kind": problem.kind, "message": problem.message} for problem in problems]
            return refused(problems[0].kind, " ".join(problem.message for problem in problems),
                           **({"refusals": sorted({problem.kind for problem in problems})} if len(problems) > 1
                              else {}))
        verdict = self.gate.judge(after)
        details["shacl"] = {"checked": verdict.checked, "new": len(verdict.new), "fixed": len(verdict.fixed),
                            "remaining": verdict.remaining, "seconds": verdict.seconds, "error": verdict.error,
                            "new_by_origin": dict(sorted(collections.Counter(
                                item.origin or "shapes" for item in verdict.new).items())),
                            "violations": [dataclasses.asdict(item) for item in verdict.new[:VIOLATIONS_SHOWN]]}
        if verdict.blocked:
            return refused("shacl", "the graph it leaves breaks rules of the graph's shapes that held before it: "
                           + "; ".join(violation_lines(verdict.new, self.vocabulary)))
        clock = time.monotonic()
        loaded = work.commit(after, delta, checked.sent, self._load_edit,
                             {"call": self.graph_calls, "update": checked.sent[:2000]})
        details["seconds"]["load"] = round(time.monotonic() - clock, 3)
        if not loaded.get("ok"):
            if not loaded.get("restored"):
                self.graph_version = None
            restored = ("the graph before it is loaded again: nothing changed" if loaded.get("restored") else
                        "the graph before it could not be loaded again either: a query may miss facts")
            return refused("store", f"the store could not load the graph it leaves ({loaded.get('error')}); "
                                    f"{restored}"[:600])
        self.gate.accept(verdict)
        self.graph = after
        self.schema = sparql.schema_for_validation(after, self.vocabulary)
        details.update(edit=work.version, directory=loaded.get("directory"))
        namespace = work.namespace
        answer: dict[str, Any] = {"ok": True, "edit": work.version}
        if checked.fixed_update:
            answer["update_run"] = checked.sent
        if checked.rewritten:
            answer["rewritten"] = rewritten_note(checked.rewritten)
        if checked.inverted:
            answer["inverted"] = swapped_note(checked.inverted)
        if checked.warnings:
            answer["schema_warnings"] = checked.warnings
        answer["added"] = shown_triples(_working.triple_lines(delta.added, namespace))
        answer["removed"] = shown_triples(_working.triple_lines(delta.removed, namespace))
        answer["structural_check"] = structural_note(verdict)
        if verdict.fixed:
            answer["violations_removed"] = violation_lines(verdict.fixed, self.vocabulary)
        answer["pending"] = work.pending()
        answer["undo"] = _working.undo_text(delta, namespace)
        answer["next"] = WRITE_NEXT.format(left=self.applications_left())
        details["seconds"]["total"] = round(time.monotonic() - started, 3)
        return answer, details

    def sealed_refusal(self) -> tuple[str, str]:
        """Why the model's copy takes no write and is not applied: a transaction changed the network after it was
        made, and the graph the devices give is not its copy yet (rebuilt before the next turn) or could not be made
        (`rebuild_error`). The kind of the refusal, and its reason."""
        if self.rebuild_error is not None:
            return "not_rebuilt", (f"the graph could not be rebuilt from the devices after your last application "
                                   f"({self.rebuild_error}): no change can be compiled against the network as it is "
                                   "now. Check the network with execute_validation, then submit_result.")
        return "applied", ("the graph was just applied to the network: it is rebuilt from the devices before your "
                           "next turn, and that graph is then yours to change. Check the network with "
                           "execute_validation first.")

    def check_write(self, after: rdflib.Graph, delta: _working.Delta) -> list[_policy.PolicyProblem]:
        """The rules of a write the syntax does not state (`write_policy`), which the graph it would leave breaks, then
        what the compiler of the network would refuse of it (`write_compiler`): the model reads it at the write, not
        once its repair is done."""
        problems = _policy.check_delta(self.working.graph, after, set(delta.added), set(delta.removed),
                                       self.write_policy(), max_triples=self.max_write_triples,
                                       max_subjects=self.max_write_subjects)
        if problems or self.write_compiler is None:
            return problems
        return self.write_compiler.problems(self.working.graph, after)

    def _load_edit(self, directory: Path, expected: int) -> dict[str, Any]:
        if self.graphdb is None:
            return {"ok": False, "error": "no GraphDB is configured"}
        return self.graphdb.load(directory, expected=expected)

    # --- the application to the network ------------------------------------------------------

    def covered_devices(self) -> list[str]:
        """The devices the graph built before the first turn was read from: those an apply reads again. The build's
        record names them; else the graph does, as the labels of its :Device nodes whose configuration was read."""
        collected = (self.knowledge_graph or {}).get("nodes_collected")
        if collected:
            return sorted(collected)
        if self.working is None:
            return []
        graph, ns = self.working.initial, rdflib.Namespace(self.vocabulary.namespace)
        return sorted({str(label) for device in graph.subjects(rdflib.RDF.type, ns.Device)
                       if (device, ns.factKind, rdflib.Literal(INVENTORY)) not in graph
                       for label in graph.objects(device, rdflib.RDFS.label)})

    def expected_kinds(self) -> dict[str, str]:
        """Each lab node's platform as the lab declares it, which the fresh read must give again; empty when the ANI
        does not say."""
        nodes = getattr(getattr(getattr(self.ani, "env", None), "config", None), "nodes", None)
        if not isinstance(nodes, dict):
            return {}
        return {name: str(node.kind) for name, node in nodes.items() if getattr(node, "kind", None)}

    def _apply_evidence(self) -> tuple[dict[str, str], dict[str, Any]]:
        data = _evidence.refresh_apply_evidence(self, self.covered_devices(), self.expected_kinds())
        return {name: record["kind"] for name, record in data.items()}, data

    def graphs_to_compile(self) -> tuple[_apply.SealedGraph, _apply.SealedGraph]:
        """The graph the model's copy started from and its last edit, from their sealed bytes, as the compiler reads
        them (baseV2): KG_sparql_simple's are written from its simple graphs."""
        work = self.working
        return (_apply.sealed_graph(work.initial_directory, work.initial_seal),
                _apply.sealed_graph(work.directory, work.seals[work.version]))

    def compared_with(self) -> str:
        """The graph the model's copy started from, as the answers name it."""
        return _apply.COMPARED_WITH_REBUILT if self.earlier_graphs else _apply.COMPARED_WITH

    def _apply(self, dry_run: bool) -> tuple[str, dict[str, Any]]:
        with self.graph_lock:
            return self._apply_graph(dry_run)

    def _apply_graph(self, dry_run: bool) -> tuple[str, dict[str, Any]]:
        """One apply call: its outcome (`apply_feedback.APPLY_OUTCOMES`) and the answer. The graph the model's copy
        started from (built before the first turn, or rebuilt after the last application that changed the network)
        and its last edit, read from their sealed bytes, are compiled against the devices read afresh
        (`apply_graph.prepare`); a dry run answers the plan, a real apply sends it (`apply_graph.dispatch`) and uses
        one of the episode's `max_applications`, sent or failed.

        So that the model applies when it believes the repair done, and not after each write, a real apply is also
        refused, sending nothing and using none: after a transaction that changed the network, until an
        `execute_validation` has checked it (`not_validated`); after one a device failed with no change kept, until
        a write changes what would be sent again (`not_edited`)."""
        def refused(outcome: str, error: str) -> tuple[str, dict[str, Any]]:
            return outcome, {"ok": False, "operation": APPLY_TOOL, "applied": False, "dispatched": False,
                             "error": error}

        work = self.working
        if work is None:
            reason = ((self.knowledge_graph or {}).get("graphdb") or {}).get("error") or (
                self.knowledge_graph or {}).get("error") or "no graph was loaded"
            return refused("no_graph", f"Nothing was sent: there is no graph to apply: {reason}"[:600])
        if work.sealed:
            return refused("not_rebuilt", f"Nothing was sent: {self.sealed_refusal()[1]}")
        last = self.applications[-1] if self.applications else None
        if last is not None and not self.applications_left():
            return refused("already_applied", (
                f"Nothing was sent: every application of this episode was made ({len(self.applications)}, the last "
                f"{last['outcome']}, transaction {last.get('transaction_id')}). Check the network with "
                "execute_validation, then submit_result."))
        if not work.version:
            return refused("not_edited", f"Nothing was sent: no write was kept, so your graph is "
                                         f"{self.compared_with()} (execute_sparql_update changes it).")
        if not dry_run and last is not None:
            if (not last["changed_network"] and last["round"] == len(self.earlier_graphs)
                    and last["edit"] == work.version):
                return refused("not_edited", (
                    "Nothing was sent: no write was kept since your last application, which a device failed with no "
                    "change kept on the network, so the same transaction would be sent again. Change your graph "
                    "where the error showed a device refused it, then apply again."))
            if last["changed_network"] and self._backing_validation is None:
                return refused("not_validated", (
                    "Nothing was sent: no execute_validation has checked the network since your last application. "
                    "Check it first, and apply again only if the fault is still there, once your graph holds every "
                    "change you believe the repair still needs."))
        try:
            initial, edited = self.graphs_to_compile()
            prepared = _apply.prepare(initial, edited, self._apply_evidence, compared_with=self.compared_with())
            if isinstance(prepared, _apply.Refusal):
                return prepared.outcome, prepared.result
            if dry_run:
                return "previewed", prepared.preview()
            result = _apply.dispatch(prepared, self.ani, task=self.task)
        except _apply.ApplyError as exc:
            return refused("error", f"Nothing was sent: {exc}"[:600])
        except Exception as exc:  # noqa: BLE001 - nothing was sent, and the model reads why
            return refused("error", f"Nothing was sent: the compilation failed: {type(exc).__name__}: {exc}"[:600])
        if result.get("dispatched") is False:
            # Refused by the ANI before any device saw it (its interaction limit): no application is used.
            return refused("ani_refused", f"Nothing was sent: {result.get('error')}"[:600])
        outcome = "applied" if result.get("ok") is True else "device_failed"
        changed = network_changed(result)
        self.applications.append({
            "number": len(self.applications) + 1, "outcome": outcome, "transaction_id": result.get("transaction_id"),
            "round": len(self.earlier_graphs), "edit": work.version, "directory": str(work.directory),
            "compared_with": str(work.initial_directory), "fingerprint": prepared.fingerprint,
            "index": len(self.trace.operations), "changed_network": changed})
        if changed:
            # The graph is rebuilt from the devices before the next turn, and becomes the model's copy
            # (`load_graph`); until then this one takes no write.
            work.sealed = True
        return outcome, result

    def _apply_call(self, dry_run: bool) -> str:
        """`apply_graph_to_network`: refused past the deadline or after the submission, then run, answered to the
        model and filed in `ani_operations` with its record under `graph_apply`. Not counted in `graph_call_limit`:
        the transaction it sends goes through the ANI, whose own limit counts it. A transaction sent is filed as the
        ANI's `update_config` result (category `mutation`), its device changes and its compensation (a row with
        `source: apply_compensation_rollback`) as `_invoke` files a write's."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ExecutionBudgetExceeded("execution budget exhausted before apply_graph_to_network")
        started = time.monotonic()
        arguments = {"dry_run": dry_run}
        if self.trace.submission is not None:
            outcome, answer = "after_submission", {"ok": False, "operation": APPLY_TOOL, "dispatched": False,
                                                   "error": "the episode ended with submit_result; this call was "
                                                            "not sent"}
        else:
            outcome, answer = self._apply(dry_run)
        elapsed = time.monotonic() - started
        record = _feedback.apply_call_record(outcome, dry_run, answer)
        event = operation_summary(APPLY_TOOL, answer, elapsed, arguments)
        event["artifact_ref"] = None
        event["graph_apply"] = record
        if outcome == "previewed":
            view = {**answer, "next": PREVIEW_NEXT.format(left=self.applications_left())}
        elif outcome in ("applied", "device_failed"):
            view = applied_view(answer, self.applications_left())
        else:
            # The compiler's reasons again (`unrepresentable`) stay in the record: the problems state them.
            view = {key: value for key, value in answer.items()
                    if not (key == "unrepresentable" and answer.get("problems"))}
        reply = fitted(view, self.max_context_chars)
        index = len(self.trace.operations)
        self.trace.record(event, answer=reply)
        self.apply_history.append({"index": index, **record, "seconds": round(elapsed, 3),
                                   **({"transaction_id": answer.get("transaction_id")}
                                      if outcome in ("applied", "device_failed") else {})})
        if not answer.get("ok"):
            self.trace.failed_operations += 1
        if outcome in ("applied", "device_failed"):
            self._after_dispatch(answer, index)
        return reply

    def _after_dispatch(self, result: dict[str, Any], index: int) -> None:
        """What a sent transaction leaves in the record, as `_invoke` leaves a write's: its device changes (the
        compensation's too), the public validation before it consumed, the row noted when nothing landed (no graph is
        rebuilt after it), and the compensation filed as the subject's own rollback."""
        changes = device_changes_from_ani_result(result)
        self.trace.device_changes.extend(changes)
        landed = any(change["operation"] == "update_config" and (change.get("result") or {}).get("ok") is True
                     for change in changes)
        if landed:
            self.trace.repeated_requests.changed(index)
        elif not result.get("indeterminate"):
            self.not_applied.add(index)
        self._backing_validation = None
        self.trace.final_validation = None
        if any(not bool((change.get("result") or {}).get("safe", True)) for change in result.get("changes") or []
               if isinstance(change, dict)):
            self.trace.unsafe_operations += 1
        rollback = result.get("rollback")
        if isinstance(rollback, dict) and rollback.get("operation") == "rollback_config":
            compensation = operation_summary("rollback_config", rollback, 0.0)
            compensation.update(category="mutation", artifact_ref=None, source=_apply.APPLY_COMPENSATION_SOURCE)
            self.trace.record(compensation)

    def graph_apply_tool(self) -> BaseTool:
        adapter = self

        description = adapter.descriptions[APPLY_TOOL].replace(LIMIT_SLOT, str(adapter.max_applications))

        @tool(APPLY_TOOL, args_schema=ApplyGraphArguments, description=description)
        def apply_graph_to_network(dry_run: bool = False) -> str:
            return adapter._apply_call(bool(dry_run))

        return apply_graph_to_network

    # --- the submission -----------------------------------------------------------------------

    def _unapplied_edits_pushback(self, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """Send back, once, a submission while the graph holds changes never applied to the network that an
        application could still carry: one is left, and they are not the ones a device just failed."""
        work = self.working
        if (not self.graph_writes or self.deadline is None or self.unapplied_pushback is not None
                or work is None or work.sealed or not self.applications_left()):
            return None
        last = self.applications[-1] if self.applications else None
        if last is not None and last["round"] == len(self.earlier_graphs) and last["edit"] == work.version:
            return None
        pending = work.pending()
        if not pending:
            return None
        self.unapplied_pushback = {"remaining_seconds": round(self.deadline - time.monotonic(), 1),
                                   "status": str(arguments.get("status", "")).strip().lower(),
                                   "pending": len(pending)}
        return {"ok": False, "operation": SUBMISSION_OPERATION, "submitted": False,
                "error": UNAPPLIED_PUSHBACK.format(count=len(pending))}

    def _unverified_completion_pushback(self, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """v2 sends no submission back (`PlainANIAdapter`); graph only, a submission whose graph changes never
        reached the network is sent back once, whatever its status (`_unapplied_edits_pushback`)."""
        return self._unapplied_edits_pushback(arguments)

    def update_catalog(self) -> list[tuple[str, str]]:
        """Every update example of the vocabulary, as `(update:<name>, the change it makes)`."""
        return [(_index.document_id(doc.metadata, self.vocabulary), doc.page_content)
                for doc in _update_documents(self.vocabulary)]

    def write_policy(self) -> _policy.PolicyTerms:
        return _policy.policy_terms(self.vocabulary.ontology, sparql.ontology_terms(self.vocabulary))

    def graph_write_tools(self) -> list[BaseTool]:
        """The tools that change the graph."""
        adapter = self

        @tool("search_sparql_update_examples", args_schema=SearchUpdateExamplesArguments,
              description=adapter.descriptions["search_sparql_update_examples"])
        def search_sparql_update_examples(change: str) -> str:
            return adapter._graph_call("search_sparql_update_examples", {"change": change},
                                       lambda: adapter._search([change], _index.UPDATES), "sparql")

        @tool("execute_sparql_update", args_schema=ExecuteSparqlUpdateArguments,
              description=adapter.descriptions["execute_sparql_update"])
        def execute_sparql_update(sparql_update: str) -> str:
            return adapter._graph_call("execute_sparql_update", {"sparql_update": sparql_update},
                                       lambda: adapter._write(sparql_update), "graph_write")

        return [search_sparql_update_examples, execute_sparql_update]

    def sparql_tools(self) -> list[BaseTool]:
        adapter = self

        @tool("search_sparql_examples", args_schema=SearchExamplesArguments,
              description=adapter.descriptions["search_sparql_examples"])
        def search_sparql_examples(question: str, steps: list[str] | None = None) -> str:
            arguments = {"question": question, **({"steps": steps} if steps else {})}
            return adapter._sparql_call("search_sparql_examples", arguments,
                                        lambda: adapter._search([question, *(steps or [])], _index.EXAMPLES))

        @tool("search_sparql_classes", args_schema=SearchClassesArguments,
              description=adapter.descriptions["search_sparql_classes"])
        def search_sparql_classes(classes: list[str]) -> str:
            return adapter._sparql_call("search_sparql_classes", {"classes": classes},
                                        lambda: adapter._search(list(classes), _index.CLASSES))

        @tool("execute_sparql_query", args_schema=ExecuteSparqlArguments,
              description=adapter.descriptions["execute_sparql_query"])
        def execute_sparql_query(sparql_query: str) -> str:
            return adapter._sparql_call("execute_sparql_query", {"sparql_query": sparql_query},
                                        lambda: adapter._execute(sparql_query))

        return [search_sparql_examples, search_sparql_classes, execute_sparql_query]

    def tools(self) -> list[BaseTool]:
        surface = super().tools()
        for item in surface:
            if item.name == "update_object":
                item.args_schema = self.update_object_arguments
            if item.name == "execute_validation":
                item.args_schema = self.execute_validation_arguments
        if not self.graph_writes:
            return [*self.sparql_tools(), *surface]
        # Graph only: every change to the network goes through the graph and its applications, so the ANI's
        # writes (update_config, update_object, rollback_config) are not offered.
        offered = {item.name: item for item in [*self.sparql_tools(), *self.graph_write_tools(),
                                                 self.graph_apply_tool(), *surface]}
        return [offered[name] for name in GRAPH_TOOLS]

    # --- the record --------------------------------------------------------------------------

    def sparql_record(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """The SPARQL calls of the episode, counted, and the graph limit's state."""
        rows = [row for row in operations if row.get("operation") in (*SPARQL_TOOLS, "search_sparql_update_examples")
                and not row.get("source")]
        queries = [row for row in rows if row["operation"] == "execute_sparql_query"]
        return {
            "calls": len(rows),
            "queries": len(queries),
            "queries_ok": sum(row.get("ok") is True for row in queries),
            "queries_refused": sum(bool((row.get("sparql") or {}).get("refusal")) for row in queries),
            "queries_with_warnings": sum(bool((row.get("sparql") or {}).get("validation_errors")) for row in queries),
            "queries_rewritten": sum(bool((row.get("sparql") or {}).get("rewritten")) for row in queries),
            "queries_inverted": sum(bool((row.get("sparql") or {}).get("inverted")) for row in queries),
            "queries_with_unbound": sum(bool((row.get("sparql") or {}).get("unbound")) for row in queries),
            "queries_with_iri_string": sum(bool((row.get("sparql") or {}).get("iri_strings")) for row in queries),
            "queries_with_disjoint_patterns": sum(bool((row.get("sparql") or {}).get("disjoint")) for row in queries),
            "queries_with_shared_label": sum(bool((row.get("sparql") or {}).get("shared_labels")) for row in queries),
            "searches": len(rows) - len(queries),
            "graph_limit": {"limit": self.graph_call_limit, "used": self.graph_calls, "refused": self.graph_refused,
                            "reached": self.graph_call_limit is not None and self.graph_calls >= self.graph_call_limit},
        }

    def graph_writes_record(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """The model's writes to the graph: how many, refused by kind, kept, with what the structural check said."""
        rows = [row for row in operations if row.get("operation") == "execute_sparql_update" and not row.get("source")]
        refusals: dict[str, int] = {}
        for row in rows:
            kind = (row.get("graph_write") or {}).get("kind")
            if kind:
                refusals[kind] = refusals.get(kind, 0) + 1
        work = self.working
        graphs = self.working_graphs()
        return {
            "calls": len(rows),
            "kept": sum(row.get("ok") is True for row in rows),
            "refused": sum(refusals.values()),
            "refused_by_kind": dict(sorted(refusals.items())),
            # Each kept edit, with the round it belongs to: 0 on the graph built before the first turn, n on the graph
            # rebuilt after the n-th application that changed the network. Edits count from 1 in each round.
            "edits": [{"round": number, **item} for number, graph in enumerate(graphs) for item in graph.history],
            "pending": work.pending() if work is not None else [],
            "initial_directory": str(graphs[0].initial_directory) if graphs else None,
            "started_from": [str(graph.initial_directory) for graph in graphs],
            "limits": {"triples": self.max_write_triples, "nodes": self.max_write_subjects},
            "shacl": self.gate.state(),
        }

    def working_graphs(self) -> list[_working.WorkingGraph]:
        """Every copy of the graph the model wrote on, in order: one per round."""
        return [*self.earlier_graphs, *([self.working] if self.working is not None else [])]


    def graph_validation_record(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """What the structural check said of the writes, in the shape the evaluation reads (`graph_validation`): one
        round per write it judged, and the checks that refused one (`shacl` for the shapes, `owl` for the shapes
        written from the ontology's axioms)."""
        rounds = []
        for index, row in enumerate(operations):
            check = (row.get("graph_write") or {}).get("shacl") if row.get("operation") == "execute_sparql_update" \
                else None
            if not check:
                continue
            rounds.append({"index": index, "checked": check.get("checked") is True,
                           "ok": check.get("checked") is True and not check.get("new"),
                           "new": check.get("new"), "fixed": check.get("fixed"), "remaining": check.get("remaining"),
                           "new_by_origin": check.get("new_by_origin") or {}, "seconds": check.get("seconds"),
                           "error": check.get("error")})
        counts = {"shacl": 0, "owl": 0}
        for item in rounds:
            for origin, count in item["new_by_origin"].items():
                counts["owl" if origin == "axioms" else "shacl"] += int(count)
        gate = self.gate.state()
        checks = {name: {"status": "failed" if count else "passed", "violation_count": count}
                  for name, count in counts.items()}
        return {"checked": self.gate.enabled and any(item["checked"] for item in rounds),
                "available": not any(item["error"] for item in rounds) and not gate.get("error"),
                "enabled": self.gate.enabled, "failed_checks": [name for name, count in counts.items() if count],
                "checks": checks, "baseline": gate, "rounds": rounds}

    def graph_apply_record(self) -> dict[str, Any]:
        """Every apply call (`graph_apply`): outcomes, history, and the transactions sent (`applications`: the
        episode's limit, how many were used, and each one with the edit it sent and the graph it compared it with)."""
        outcomes = collections.Counter(item["outcome"] for item in self.apply_history)
        return {"calls": len(self.apply_history),
                "dry_runs": sum(item["dry_run"] is True for item in self.apply_history),
                "outcomes": dict(sorted(outcomes.items())), "history": list(self.apply_history),
                "applications": {"limit": self.max_applications, "used": len(self.applications),
                                 "sent": [dict(item) for item in self.applications]},
                "unapplied_pushback": self.unapplied_pushback}

    def graph_tool_access(self) -> dict[str, Any]:
        """The graph tools the model was handed (`graph_tool_access`): graph only, through its applications."""
        return {"tool_sets": list(TOOL_SETS), "tools": {name: list(tools) for name, tools in TOOL_SETS.items()},
                "graph_tools": [*SPARQL_TOOLS, *WRITE_TOOLS], "apply_tool": True, "graph_only": True}

    def scenario_graphs(self) -> dict[str, Any]:
        """Where the episode's graphs are kept (`scenario_graphs`): the one built before the first turn, each kept
        edit of every round, each one applied, and each rebuilt after an application."""
        graphs = self.working_graphs()
        return {"initial": str(graphs[0].initial_directory) if graphs else str(self.first_directory or "") or None,
                "edits": [item["directory"] for graph in graphs for item in graph.history],
                "applied": [item["directory"] for item in self.applications],
                "rebuilt": [item.get("directory") for item in self.graph_rebuilds]}


class SparqlGraphMessages(GraphMessages):
    """KG_full_context's graph messages, with the retrieval's message after the graph's before the first turn: a
    message of its own (`RETRIEVED_ID`), which a rebuild never replaces, since the examples and the schema do not
    depend on the network's state."""

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any]:
        update = super().before_agent(state, runtime)
        retrieved = self.adapter.retrieved_message()
        if retrieved:
            update["messages"].append(HumanMessage(id=RETRIEVED_ID, content=retrieved))
        return update


class KGSparqlFullAgent(KGFullContextAgent):
    identity = "KG_sparql_full"
    #: 1.0.0 (2026-12-06, Hugo): KG_full_context 1.9.0's graph loaded in GraphDB and read in SPARQL, with
    #: sparql-llm's retrieval before the first turn, its three tools and its validation.
    #: 2.0.0 (2026-12-08, Hugo): the graph built by its own pipeline in baseV2 (NetworkManagementOntology 2.0.0):
    #: :Device for a device, plain labels, addresses on the interfaces, cables and user endpoints from the declared
    #: topology, observed tables stamped; the examples and the # Ontology section rewritten for it, and the syntactic
    #: verification moved to verifications/syntaxical.
    #: 3.0.0 (2026-12-10, Hugo): graph only. The model changes the graph in SPARQL (`execute_sparql_update`, with
    #: its update examples), each write checked (syntax, write policy, SHACL against the shapes and the ontology's
    #: axioms), and carries the graph's changes to the network once (`apply_graph_to_network`: the kg2network
    #: compiler, ported to baseV2, compiles diff(graph before the first turn, edited graph) against the devices read
    #: afresh into one transaction, rolled back when a device fails it). update_config, update_object and
    #: rollback_config are no longer offered; the record has graph_writes, graph_validation, graph_apply,
    #: graph_tool_access and scenario_graphs.
    #: 3.1.0 (2026-12-11, Hugo): the retrieval before the first turn searches the SELECT examples only
    #: (`first_turn_forms`): the ASKs and DESCRIBEs had put `routed_interfaces` out of it.
    #: 3.2.0 (2026-12-11, Hugo): what the model is sent. The prompt has it validate before its first query, for the
    #: pairs that fail (`lab_connectivity` names none); no update example is given in full before the first turn, the
    #: list alone (`updates_text`); every past turn goes back with its reasoning (`reasoning_turns_sent_back`).
    #: 4.0.0 (2026-12-16, Hugo): several applications. After an application that changed the network, the graph
    #: rebuilt from the devices becomes the model's copy and the next application's reference, so that the model can
    #: change it again and apply again when the first did not repair the network: up to `max_applications` (3) an
    #: episode, each one after an `execute_validation` of the one before, and never the same failed transaction
    #: twice. The prompt and the answers have it apply only once it believes the repair done. The record's
    #: `graph_apply.one_shot` is replaced by `graph_apply.applications`, `scenario_graphs.applied` is a list, and each
    #: of `graph_writes.edits` names its round.
    #: 4.1.0 (2026-12-18, Hugo): the query and update examples are written with made-up names and values (node1, the
    #: documentation prefixes 192.0.2.0/24 and 198.51.100.0/24, VLAN 999, ZONE-A, POLICY-A), and every text that gives
    #: them says so (the tools' descriptions, the retrieval's message, the list of the update examples, the prompt).
    #: The update examples are 9 forms of a change (a value replaced or added, a link added, a node created, copied or
    #: deleted), where they were 26 repairs of the bench's faults written on campus_small; the query examples that
    #: looked for a fault (a port down, a blackhole, a next hop no interface holds, a drop rule, a hook, a detached
    #: ruleset) are gone, the others are kept with made-up values. Until then what the retrieval gave was campus_small's
    #: healthy values, which campus_medium and campus_large share, and the repair of each fault family. The ids the
    #: prompt and the answers show as illustrations are made up too (`:Device_node1`, `:L3Interface_node1_eth8_998`,
    #: `rdfs:label "node1"`), where they named campus_small's firewall and its eth1.100.
    version = "4.1.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlFullANIAdapter
    #: Every turn's. A model that thinks writes no words beside its calls, and older reads are stubs
    #: (`keep_recent_reads`): with the last 3 turns' alone, what it had concluded was nowhere in what it was sent
    #: (2026-12-11, seed655283172: the missing route found at turn 58, denied at turn 70). Without thinking those
    #: conclusions are its words, which always stay.
    reasoning_turns_sent_back: ClassVar[int | None] = None

    def __init__(
        self,
        config: KGSparqlFullConfig | None = None,
        ani: ContainerLabANI | None = None,
        *,
        model: Any | None = None,
        agent_factory: Any = create_agent,
        graphdb: GraphDB | None = None,
        index: _index.Index | None = None,
    ) -> None:
        config = config or KGSparqlFullConfig.from_env()
        super().__init__(config, ani, model=model, agent_factory=agent_factory)
        self.graphdb = graphdb or GraphDB(config.graphdb_url, config.graphdb_repository)
        self.index = index or _index.Index(config.index_directory, config.embedding_model,
                                           vocabulary=self.adapter_class.vocabulary)

    def _tools(self, adapter: KGSparqlFullANIAdapter) -> list[Any]:
        # Once an episode: the diagnosis turn after an episode with no conclusion asks for the tools again
        # (`v2_agent`), and configuring again would replace the structural gate and its baseline.
        if not adapter.configured:
            adapter.configure(graphdb=self.graphdb, index=self.index, query_seconds=self.config.query_seconds,
                              graph_call_limit=self.config.graph_call_limit, shacl=self.config.shacl,
                              max_write_triples=self.config.max_write_triples,
                              max_write_subjects=self.config.max_write_subjects,
                              max_applications=self.config.max_applications)
        return super()._tools(adapter)

    def _middleware(self, adapter: KGSparqlFullANIAdapter) -> list[Any]:
        return [SparqlGraphMessages(adapter), *LangChainAgentV2._middleware(self, adapter)]

    def _report(self, adapter: KGSparqlFullANIAdapter | None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """KG_full_context's record, with the retrieval before the first turn, the SPARQL calls and the store."""
        report = super()._report(adapter, *args, **kwargs)
        execution = report["execution"]
        execution["retrieval_before_first_turn"] = adapter.retrieval if adapter is not None else None
        execution["sparql"] = adapter.sparql_record(report["ani_operations"]) if adapter is not None else None
        execution["sparql_store"] = {**self.graphdb.describe(), "query_seconds": self.config.query_seconds,
                                     "index": self.index.state}
        if adapter is not None:
            execution["interaction_limits"]["graph"] = execution["sparql"]["graph_limit"]
        if adapter is not None and adapter.graph_writes:
            operations = report["ani_operations"]
            report["graph_writes"] = adapter.graph_writes_record(operations)
            report["graph_validation"] = adapter.graph_validation_record(operations)
            report["graph_apply"] = adapter.graph_apply_record()
            report["graph_tool_access"] = adapter.graph_tool_access()
            report["scenario_graphs"] = adapter.scenario_graphs()
        return report
