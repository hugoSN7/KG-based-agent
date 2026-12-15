"""The syntactic verification of a SPARQL update before it runs on the working copy of the graph.

What `execute_sparql_update` checks before it runs an update (`check_update`), in order:

1. an empty or oversized text is refused, and so is a query (it reads: `execute_sparql_query`);
2. a name of another prefix written after `:` (`:rdfs:label`) is read as that prefix's (`rewrite_prefixed_names`),
   each prefix of the graph the update uses and does not declare is declared (`declare_prefixes`): as for a query;
3. an update rdflib cannot parse is refused, with the parser's message, the line where it really stops in the model's
   own text and the rule of SPARQL the text breaks (`parse_errors.explain`);
4. only the four forms that change nodes are accepted: INSERT DATA, DELETE DATA, DELETE WHERE and
   DELETE/INSERT ... WHERE. The operations on whole graphs (LOAD, CLEAR, DROP, CREATE, COPY, MOVE, ADD) are refused:
   the graph is one default graph, which `DROP DEFAULT` or `CLEAR` would empty and `COPY` or `MOVE` overwrite. A node
   is created, recreated, copied from a sibling or deleted with the four forms, since a node is nothing but its
   triples. GRAPH, WITH and USING are refused for the same reason, and SERVICE as for a query;
5. a template or a DATA block takes named nodes only: a blank node is refused (the compiler of the network reads
   named nodes only), and so is a variable in a DATA block. A variable an INSERT or DELETE template uses and the
   WHERE does not bind is refused: nothing would be written for it;
6. a named inverse the graph never stores (`:hasL3Interface`) is written as the relation it is the inverse of, in
   its own direction (`?i :l3ManagedBy ?d`), in the templates as in the WHERE (`rewrite_update_inverses`), and the
   answer says so;
7. the vocabulary of what is written: a predicate of the graph's namespace the ontology does not declare, a class it
   does not have, a predicate of another namespace than `rdf:type` and `rdfs:label`, a node outside the graph's
   namespace and a term of the ontology itself (its classes and properties are not edited) are refused, with the
   closest names;
8. a constant value whose kind differs from its predicate's range (`:interfaceMtu "1500"` for an integer) and a
   language-tagged label are refused, with the value to write;
9. sparql-llm's validation (`validate_sparql`) is run on the update's patterns against the graph's schema: a class
   the graph does not have, a predicate a class does not carry, come back as warnings, as for a query.

The module holds no vocabulary of its own: `sparql.check_update` passes the subject's (`Terms`).
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from rdflib import BNode, Literal, URIRef, Variable
from rdflib.namespace import OWL, RDF, RDFS, XSD
from rdflib.paths import AlternativePath, InvPath, MulPath, NegatedPath, Path, SequencePath
from rdflib.plugins.sparql import prepareUpdate

from ...sparql_llm.utils import SchemaDict, get_prefix_converter
from . import parse_errors
from .check import _bind, _has_service, declare_prefixes, is_update, rewrite_prefixed_names
from .validate_sparql import algebra_to_dict, validate_sparql_with_void

#: The longest update accepted, in characters.
MAX_CHARS = 20_000
#: The forms of update that change nodes: what the tool runs.
NODE_OPERATIONS = ("InsertData", "DeleteData", "DeleteWhere", "Modify")
#: The operations on whole graphs, as the algebra and SPARQL name them: refused.
GRAPH_OPERATIONS = {"Load": "LOAD", "Clear": "CLEAR", "Drop": "DROP", "Create": "CREATE", "Copy": "COPY",
                    "Move": "MOVE", "Add": "ADD"}
#: The predicates of other namespaces a node of the graph carries.
OTHER_PREDICATES = (str(RDF.type), str(RDFS.label))
#: The classes of other namespaces a node of the graph is typed with.
OTHER_CLASSES = (str(OWL.NamedIndividual),)
#: The kind of value of each XML Schema datatype a range of the ontology names.
_FAMILIES = {
    **{str(XSD[name]): "string" for name in ("string", "normalizedString", "token", "anyURI")},
    **{str(XSD[name]): "integer" for name in ("integer", "int", "long", "short", "byte", "nonNegativeInteger",
                                               "positiveInteger", "nonPositiveInteger", "negativeInteger",
                                               "unsignedInt", "unsignedLong", "unsignedShort", "unsignedByte")},
    **{str(XSD[name]): "decimal" for name in ("decimal", "double", "float")},
    str(XSD.boolean): "boolean",
    str(XSD.dateTime): "dateTime",
}
#: How a value of each kind is written in an update.
_WRITTEN = {"string": 'a string in quotes ("up")', "integer": "a number without quotes (1500)",
            "decimal": "a number without quotes (1.5)", "boolean": "true or false, without quotes",
            "dateTime": 'a "2026-12-09T10:00:00Z"^^xsd:dateTime'}
#: What a value of each kind is, in a refusal.
_KIND = {"string": "a string", "integer": "an integer", "decimal": "a decimal number", "boolean": "a boolean",
         "dateTime": "a date and time"}


@dataclass(frozen=True, eq=False)
class Terms:
    """The ontology's terms an update is checked against: its namespace, classes, properties, the XML Schema range of
    each datatype property that has one, and the named inverses it never stores (each with the relation it is the
    inverse of). Compared and hashed by identity: `sparql.ontology_terms` builds one per vocabulary, and caches keyed
    on it (`write_policy.policy_terms`) need it hashable while its ranges are mappings."""

    namespace: str
    classes: frozenset[str]
    properties: frozenset[str]
    datatype_ranges: Mapping[str, str]
    inverses: Mapping[str, str]
    #: The namespace the graph's nodes are in, by its prefix and IRI: the ontology's own (`:`) when None.
    nodes: tuple[str, str] | None = None
    #: The form of a node's name, said where a blank node is refused.
    naming: str = ":<Class>_<device>_<name>"

    @property
    def node_prefix(self) -> str:
        return self.nodes[0] if self.nodes else ""

    @property
    def node_namespace(self) -> str:
        return self.nodes[1] if self.nodes else self.namespace

    def local(self, iri: str) -> str:
        return iri[len(self.namespace):] if iri.startswith(self.namespace) else iri

    def closest(self, iri: str, among: Iterable[str]) -> list[str]:
        names = {self.local(term): term for term in among}
        return [f":{name}" for name in difflib.get_close_matches(self.local(iri), list(names), n=3, cutoff=0.6)]


@dataclass
class CheckedUpdate:
    """What `check_update` made of an update: the text parsed, the parsed update to run (its named inverses already
    swapped), its operations, the validation's warnings, the names it rewrote (as written, as read), or why it is
    refused and what kind of refusal it is."""

    update: str
    sent: str
    prepared: Any = None
    operations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rewritten: list[tuple[str, str]] = field(default_factory=list)
    inverted: list[tuple[str, str]] = field(default_factory=list)
    refusal: str | None = None
    kind: str | None = None

    @property
    def fixed_update(self) -> str | None:
        """The text parsed when it differs from the model's: with the prefixes it did not declare, and each name of
        a prefix it wrote after `:` written with that prefix."""
        return self.sent if self.sent != self.update else None


def _part(node: Any, key: str) -> Any:
    """A part of rdflib's algebra, or None: its `CompValue.get` answers a missing key with the key's own name."""
    return node[key] if isinstance(node, Mapping) and key in node else None


def _refused(checked: CheckedUpdate, kind: str, reason: str) -> CheckedUpdate:
    checked.kind, checked.refusal, checked.prepared = kind, reason, None
    return checked


def _family(literal: Literal) -> str:
    if literal.language:
        return "string"
    if literal.datatype is None:
        return "string"
    return _FAMILIES.get(str(literal.datatype), str(literal.datatype))


def _show(term: Any, terms: Terms) -> str:
    if isinstance(term, Variable):
        return f"?{term}"
    if isinstance(term, URIRef):
        text = str(term)
        if text.startswith(terms.namespace):
            return ":" + text[len(terms.namespace):]
        if text.startswith(terms.node_namespace):
            return f"{terms.node_prefix}:{text[len(terms.node_namespace):]}"
        for prefix, namespace in (("rdf", str(RDF)), ("rdfs", str(RDFS)), ("owl", str(OWL)), ("xsd", str(XSD))):
            if text.startswith(namespace):
                return f"{prefix}:{text[len(namespace):]}"
        return f"<{text}>"
    if isinstance(term, Literal) and term.datatype is not None and str(term.datatype) in _BARE:
        # As the model writes it: 1500, true; rdflib writes "1500"^^<...#integer>.
        return str(term)
    if isinstance(term, Literal) and term.datatype is not None and str(term.datatype).startswith(str(XSD)):
        return f"{Literal(str(term)).n3()}^^xsd:{str(term.datatype)[len(str(XSD)):]}"
    return term.n3() if hasattr(term, "n3") else str(term)


#: The datatypes whose literals SPARQL writes bare.
_BARE = {str(XSD.integer), str(XSD.decimal), str(XSD.double), str(XSD.boolean)}


def _swap_path(path: Any, inverses: Mapping[str, str], swapped: list[tuple[str, str]], terms: Terms) -> Any:
    """A property path with each named inverse read as its relation walked backwards; a negated set is left as is."""
    if isinstance(path, URIRef):
        stored = inverses.get(str(path))
        if stored is None:
            return path
        swapped.append((_show(path, terms), "^" + _show(URIRef(stored), terms)))
        return InvPath(URIRef(stored))
    if isinstance(path, InvPath):
        inner = path.arg
        if isinstance(inner, URIRef) and str(inner) in inverses:
            stored = URIRef(inverses[str(inner)])
            swapped.append(("^" + _show(inner, terms), _show(stored, terms)))
            return stored
        return InvPath(_swap_path(inner, inverses, swapped, terms))
    if isinstance(path, SequencePath):
        return SequencePath(*(_swap_path(step, inverses, swapped, terms) for step in path.args))
    if isinstance(path, AlternativePath):
        return AlternativePath(*(_swap_path(step, inverses, swapped, terms) for step in path.args))
    if isinstance(path, MulPath):
        return MulPath(_swap_path(path.path, inverses, swapped, terms), path.mod)
    return path  # NegatedPath: `!:p` names what the step is not


def _swap_triples(triples: list, inverses: Mapping[str, str], swapped: list[tuple[str, str]], terms: Terms) -> None:
    """Each triple of a list (a template, a DATA block, a BGP) with a named inverse as predicate written in the
    stored direction, in place; a path's named inverses walked backwards."""
    for index, (subject, predicate, obj) in enumerate(triples):
        if isinstance(predicate, URIRef) and str(predicate) in inverses:
            stored = URIRef(inverses[str(predicate)])
            swapped.append((f"{_show(subject, terms)} {_show(predicate, terms)} {_show(obj, terms)}",
                            f"{_show(obj, terms)} {_show(stored, terms)} {_show(subject, terms)}"))
            triples[index] = (obj, stored, subject)
        elif isinstance(predicate, Path):
            triples[index] = (subject, _swap_path(predicate, inverses, swapped, terms), obj)


def _patterns(node: Any) -> Iterable[list]:
    """The triple lists of a WHERE's algebra (its BGPs, and those of an EXISTS in a FILTER)."""
    if isinstance(node, Mapping):
        if getattr(node, "name", None) == "BGP" and isinstance(_part(node, "triples"), list):
            yield node["triples"]
        for value in node.values():
            yield from _patterns(value)
    elif isinstance(node, (list, tuple)) and not (len(node) == 3 and not isinstance(node[0], (list, tuple, Mapping))):
        for value in node:
            yield from _patterns(value)


def rewrite_update_inverses(operation: Any, terms: Terms) -> list[tuple[str, str]]:
    """The named inverses of one operation written in the stored direction, in place: its templates and DATA, and its
    WHERE. The pairs rewritten, as written and as read, each once."""
    swapped: list[tuple[str, str]] = []
    inverses = terms.inverses
    if not inverses:
        return []
    if operation.name in ("InsertData", "DeleteData", "DeleteWhere"):
        _swap_triples(operation.triples, inverses, swapped, terms)
    if operation.name == "Modify":
        for template in (_part(operation, "delete"), _part(operation, "insert")):
            if template is not None:
                _swap_triples(template.triples, inverses, swapped, terms)
        for triples in _patterns(operation.where):
            _swap_triples(triples, inverses, swapped, terms)
    unique: list[tuple[str, str]] = []
    for pair in swapped:
        if pair not in unique:
            unique.append(pair)
    return unique


def _written(operation: Any) -> list[tuple[str, tuple]]:
    """The triples an operation writes or deletes, each with the block it stands in."""
    if operation.name == "Modify":
        return [(block, triple) for block in ("DELETE", "INSERT") if _part(operation, block.lower()) is not None
                for triple in _part(operation, block.lower()).triples]
    block = {"InsertData": "INSERT DATA", "DeleteData": "DELETE DATA", "DeleteWhere": "DELETE WHERE"}[operation.name]
    return [(block, triple) for triple in operation.triples]


def _vocabulary_problem(block: str, triple: tuple, terms: Terms) -> tuple[str, str] | None:
    """Why a written triple's terms are not the graph's, as the kind of refusal and its reason, or None."""
    subject, predicate, obj = triple
    shown = f"{_show(subject, terms)} {_show(predicate, terms)} {_show(obj, terms)}"
    namespace = terms.namespace
    ontology_terms = terms.classes | terms.properties
    for node in (subject, obj if predicate != RDF.type else None):
        if isinstance(node, URIRef):
            text = str(node)
            if not text.startswith(terms.node_namespace):
                return "vocabulary", (f"{block} {shown}: {_show(node, terms)} is no node of the graph, whose nodes "
                                      f"are all in the namespace of `{terms.node_prefix}:` <{terms.node_namespace}>")
            if text in ontology_terms:
                return "vocabulary", (f"{block} {shown}: {_show(node, terms)} is a term of the ontology, which is "
                                      "not edited: an update changes the network's nodes")
    if isinstance(predicate, URIRef):
        text = str(predicate)
        if text.startswith(namespace):
            if text not in terms.properties:
                close = terms.closest(text, terms.properties)
                return "vocabulary", (f"{block} {shown}: the ontology declares no predicate {_show(predicate, terms)}"
                        + (f" (closest: {', '.join(close)})" if close else ""))
        elif text not in OTHER_PREDICATES:
            return "vocabulary", (f"{block} {shown}: a node of the graph carries the predicates of `:`, rdf:type and rdfs:label "
                    f"only, not {_show(predicate, terms)}")
    if predicate == RDF.type and isinstance(obj, URIRef):
        text = str(obj)
        if text not in terms.classes and text not in OTHER_CLASSES:
            close = terms.closest(text, terms.classes)
            return "vocabulary", (f"{block} {shown}: the ontology has no class {_show(obj, terms)}"
                    + (f" (closest: {', '.join(close)})" if close else ""))
    if isinstance(obj, Literal) and isinstance(predicate, URIRef):
        if predicate == RDFS.label and obj.language:
            return "datatype", (f'{block} {shown}: a label is a plain string, with no language tag: write "{obj}"')
        expected = terms.datatype_ranges.get(str(predicate))
        if expected is not None:
            want, have = _FAMILIES.get(expected, expected), _family(obj)
            if want != have:
                return "datatype", (f"{block} {shown}: {_show(predicate, terms)} takes {_WRITTEN.get(want, want)}, "
                                    f"not {_KIND.get(have, have)}")
    return None


def _bound_by(where: Any) -> set[Variable]:
    bound: set[Variable] = set()
    _bind(where, True, bound)
    return bound


def _typed_by_the_ontology(query_dict: Any) -> Any:
    """The patterns to validate, without the type `owl:NamedIndividual`: every node of the graph carries it beside its
    class, and the schema, which lists the ontology's classes, would call it unknown on every node created."""
    for subjects in query_dict.values():
        for predicates in subjects.values():
            types = predicates.get(str(RDF.type))
            if types:
                kept = [item for item in types if str(item) != str(OWL.NamedIndividual)]
                if kept:
                    predicates[str(RDF.type)] = kept
                else:
                    del predicates[str(RDF.type)]
    return query_dict


def check_update(update: str, schema: SchemaDict, prefixes: Mapping[str, str], endpoint: str,
                 terms: Terms) -> CheckedUpdate:
    """The update declared, parsed and checked, its named inverses written in the stored direction, or refused."""
    update = (update or "").strip()
    checked = CheckedUpdate(update, update)
    if not update:
        return _refused(checked, "syntax", "the update is empty")
    if len(update) > MAX_CHARS:
        return _refused(checked, "syntax", f"the update is {len(update)} characters long, more than {MAX_CHARS}: "
                                           "write several smaller updates")
    if not is_update(update):
        return _refused(checked, "not_an_update", (
            "this is a query, not an update: read the graph with execute_sparql_query. execute_sparql_update takes "
            "INSERT DATA, DELETE DATA, DELETE WHERE or DELETE/INSERT ... WHERE"))
    written, checked.rewritten = rewrite_prefixed_names(update, prefixes)
    sent = checked.sent = declare_prefixes(written, prefixes)
    try:
        prepared = prepareUpdate(sent)
    except Exception as exc:  # noqa: BLE001 - pyparsing's and rdflib's errors, answered to the model
        names = {terms.local(term) for term in terms.properties | terms.classes if term.startswith(terms.namespace)}
        reason = parse_errors.explain(sent, exc, update=True, shift=len(sent) - len(written), names=names)
        return _refused(checked, "syntax", f"the update does not parse: {reason}")
    checked.operations = [operation.name for operation in prepared.algebra]
    for operation in prepared.algebra:
        name = operation.name
        if name in GRAPH_OPERATIONS:
            return _refused(checked, "graph_operation", (
                f"{GRAPH_OPERATIONS[name]} acts on whole graphs, and the knowledge graph is one default graph: it is "
                "refused. A node is created, recreated, copied or deleted with INSERT DATA, DELETE DATA, DELETE "
                "WHERE or DELETE/INSERT ... WHERE, a node being nothing but its triples"))
        if name not in NODE_OPERATIONS:
            return _refused(checked, "graph_operation", f"the operation {name} is not run")
        blocks = [operation] if name != "Modify" else [b for b in (_part(operation, "delete"), _part(operation, "insert"))
                                                       if b is not None]
        if any(_part(block, "quads") for block in blocks) or _part(operation, "withClause") or _part(operation, "using"):
            return _refused(checked, "named_graph", (
                "GRAPH, WITH and USING name another graph than the knowledge graph, the one default graph: write "
                "the triples without them"))
        if name == "Modify" and _has_service(operation.where):
            return _refused(checked, "named_graph", "a federated pattern (SERVICE) is refused: the graph is the "
                                                    "only source")
    for operation in prepared.algebra:
        checked.inverted += [pair for pair in rewrite_update_inverses(operation, terms) if pair not in checked.inverted]
    for operation in prepared.algebra:
        written = _written(operation)
        for block, triple in written:
            shown = " ".join(_show(term, terms) for term in triple)
            if any(isinstance(term, BNode) for term in triple):
                return _refused(checked, "blank_node", (
                    f"{block} {shown}: a blank node ([] or _:x) is refused: give each node its IRI, "
                    f"{terms.naming} like its siblings"))
            if operation.name in ("InsertData", "DeleteData") and any(isinstance(t, Variable) for t in triple):
                return _refused(checked, "syntax", (
                    f"{block} {shown}: a DATA block takes constants only; to use a variable, write "
                    "DELETE/INSERT ... WHERE with a WHERE that binds it"))
        if operation.name == "Modify":
            bound = _bound_by(operation.where)
            used = {term for _, triple in written for term in triple if isinstance(term, Variable)}
            unbound = sorted(str(var) for var in used - bound)
            if unbound:
                names = ", ".join(f"?{var}" for var in unbound)
                binds = ", ".join(f"?{var}" for var in sorted(map(str, bound))
                                  if not var.startswith("__")) or "no variable"
                return _refused(checked, "unbound_variable", (
                    f"{names} {'is' if len(unbound) == 1 else 'are'} used in the DELETE or INSERT template but the "
                    f"WHERE never binds {'it' if len(unbound) == 1 else 'them'}: nothing would be written for "
                    f"{'it' if len(unbound) == 1 else 'them'}. The WHERE binds {binds}"))
        for block, triple in written:
            problem = _vocabulary_problem(block, triple, terms)
            if problem is not None:
                return _refused(checked, *problem)
    converter = get_prefix_converter(dict(prefixes))
    warnings: set[str] = set()
    for operation in prepared.algebra:
        try:
            warnings |= validate_sparql_with_void("", endpoint, converter, {endpoint: schema},
                                                  query_dict=_typed_by_the_ontology(algebra_to_dict(operation,
                                                                                                    endpoint)))
        except Exception as exc:  # noqa: BLE001 - a warning the validation could not give is no refusal
            warnings.add(f"the patterns could not be checked against the schema: {exc}")
    checked.warnings = sorted(warnings)
    checked.prepared = prepared
    return checked
