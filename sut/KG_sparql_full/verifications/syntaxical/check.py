"""The syntactic verification of a SPARQL query before it runs on the graph.

What `execute_sparql_query` checks before it sends a query to GraphDB (`check`), in order:

1. an empty query is refused;
2. an update (INSERT, DELETE, LOAD, CLEAR...) is refused: the tool reads the graph and never changes it;
3. a name of another prefix written after `:` (`:rdfs:label`) is read as that prefix's (`rdfs:label`)
   (`rewrite_prefixed_names`), and the answer says so;
4. each prefix of the graph's vocabulary the query uses and does not declare is declared (`declare_prefixes`);
5. a query rdflib cannot parse is refused, with the parser's message, the line where it really stops and the rule
   of SPARQL the text breaks (`parse_errors.explain`);
6. a named inverse the graph never stores, used as a step (`?t :macTableOf ?d`), is read as the relation it is the
   inverse of walked backwards (`?t ^:hasMACTable ?d`) (`rewrite_inverses`), and the answer says so;
7. a federated query (SERVICE) is refused: the graph is the only source;
8. sparql-llm's validation (`validate_sparql.validate_sparql`) is run against the graph's schema: a class the graph
   does not have, a predicate a class does not carry, come back as warnings. The query still runs;
9. a variable a SELECT projects and no pattern of its WHERE binds (`unbound_selected`) comes back as a warning: its
   column is empty in every row;
10. a string written as a prefixed name (`":L3Interface"`, `iri_strings`), which STR() of a node never gives, and the
    groups of variables of a SELECT that nothing links (`disjoint_groups`), whose rows are paired with each other's,
    come back as warnings. The query still runs.

Moved here from `sparql.py` (2026-12-08), which re-exports it with the subject's vocabulary as default
(`sparql.check`, `sparql.declare_prefixes`): the module holds no vocabulary of its own, so it takes the prefixes and
the endpoint's name it checks against.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from rdflib import RDF, URIRef, Variable
from rdflib.plugins.sparql import prepareQuery

from ...sparql_llm.utils import SchemaDict
from . import parse_errors
from .validate_sparql import validate_sparql

#: An update's first keyword, after the prologue (SPARQL 1.1 Update).
UPDATE_KEYWORDS = ("INSERT", "DELETE", "LOAD", "CLEAR", "CREATE", "DROP", "COPY", "MOVE", "ADD", "WITH")
_PROLOGUE = re.compile(r"\s*(?:(?:PREFIX\s+[^\s:]*:\s*<[^>]*>|BASE\s*<[^>]*>)\s*)*", re.IGNORECASE)
_DECLARED = re.compile(r"\bPREFIX\s+([^\s:]*):", re.IGNORECASE)
#: The algebra's name for each form of query, as the record and the results name it.
FORMS = {"SelectQuery": "SELECT", "AskQuery": "ASK", "ConstructQuery": "CONSTRUCT", "DescribeQuery": "DESCRIBE"}
#: A string (long or short, either quote) or a comment: what a query keeps as written, whatever it holds.
_TEXT = "|".join((
    r'"""(?:[^"\\]|\\.|"(?!""))*"""',
    r"'''(?:[^'\\]|\\.|'(?!''))*'''",
    r'"(?:[^"\\\n]|\\.)*"',
    r"'(?:[^'\\\n]|\\.)*'",
    r"#[^\n]*",
))
#: An IRI written in full.
_IRI = r'<[^<>"{}|^`\\\s]*>'
#: What a query keeps as written, whatever it holds: a string, an IRI, a comment. Tried before a name, so that
#: `:rdfs:label` in a string, in `<urn:x:rdfs:y>` or in a comment stays as it is.
_KEPT = f"{_TEXT}|{_IRI}"
#: A prefixed name, `prefix:local` or `:local`, not within another name.
_NAME = r"(?<![\w.:\-?$])(?P<prefix>[A-Za-z](?:[\w.\-]*[\w\-])?)?:(?P<local>[A-Za-z_](?:[\w.\-]*[\w\-])?)"
_DECLARATION = re.compile(r"\bPREFIX\s+([^\s:]*):\s*<([^>]*)>", re.IGNORECASE)


def _without_comments(query: str) -> str:
    """The query without its comment lines. A `#` within a line may be an IRI's (`<...#>`): those lines stay."""
    return "\n".join(line for line in query.splitlines() if not line.lstrip().startswith("#"))


def declare_prefixes(query: str, prefixes: Mapping[str, str]) -> str:
    """The query with a declaration of each prefix of `prefixes` it uses and does not declare, before it. A prefix
    the query only seems to use (in a string) gets a declaration it does not need, which changes nothing."""
    declared = {match.group(1) for match in _DECLARED.finditer(query)}
    missing = [f"PREFIX {prefix}: <{namespace}>" for prefix, namespace in prefixes.items()
               if prefix not in declared and re.search(rf"(?<![\w<?$:/.#-]){re.escape(prefix)}:[A-Za-z_]", query)]
    return "\n".join([*missing, query]) if missing else query


def rewrite_prefixed_names(query: str, prefixes: Mapping[str, str]) -> tuple[str, list[tuple[str, str]]]:
    """The query with each name of a prefix of `prefixes` written after the empty prefix (`:rdfs:label`, `:rdf:type`)
    written with its own prefix (`rdfs:label`), and the names rewritten, as written and as read, each once.

    `:rdfs:label` is valid SPARQL: a local name may hold a `:`, so it names `<namespace of :>rdfs:label`, a predicate
    no graph holds, and the query finds nothing without a word (ontology_correction.md of ibn-agentic-ai-eval, point
    4). No inference could make it `rdfs:label` (the store infers nothing), and an ontology does not declare typos.
    The rewrite is safe as long as no term of the empty prefix's namespace holds a `:`, which is so of baseV2 and of
    KG_sparql_simple's ontology (its `d:` objects hold some, under their own prefix). A name in a string, an IRI or a
    comment stays as written."""
    names = sorted((prefix for prefix in prefixes if prefix), key=len, reverse=True)
    if not names or ":" not in query:
        return query, []
    pattern = re.compile(rf"(?P<kept>{_KEPT})|(?<![\w.:\-]):(?P<prefix>{'|'.join(map(re.escape, names))})"
                         r":(?P<local>[A-Za-z_](?:[\w.\-]*[\w\-])?)")
    rewritten: list[tuple[str, str]] = []

    def name(match: re.Match) -> str:
        if match.group("kept") is not None:
            return match.group(0)
        read = f"{match.group('prefix')}:{match.group('local')}"
        if (match.group(0), read) not in rewritten:
            rewritten.append((match.group(0), read))
        return read

    return pattern.sub(name, query), rewritten


def _in_negated_set(query: str, start: int) -> bool:
    """Whether the name at `start` stands in a negated property set (`!:p`, `!^:p`, `!(:p|:q)`), where `^` would
    say another thing: `!:p` is every forward step but `:p`, `!^:q` every backward step but `:q`."""
    before = query[:start].rstrip()
    if before.endswith("^"):
        before = before[:-1].rstrip()
    if before.endswith("!"):
        return True
    depth = 0
    for index in range(len(before) - 1, -1, -1):
        char = before[index]
        if char in "{}":
            return False
        if char == ")":
            depth += 1
        elif char == "(":
            if depth == 0:
                return before[:index].rstrip().endswith("!")
            depth -= 1
    return False


def rewrite_inverses(query: str, prefixes: Mapping[str, str],
                     inverses: Mapping[str, str]) -> tuple[str, list[tuple[str, str]]]:
    """The query with each named inverse of `inverses` (its IRI: the IRI of the relation it is the inverse of) that
    stands as a step of a path read as that relation walked backwards: `?t :macTableOf ?d` as `?t ^:hasMACTable ?d`,
    `^:hosts` as `:hostedOn`, `:belongsTo/:hosts` as `:belongsTo/^:hostedOn`. And the names rewritten, as written
    and as read, each once.

    baseV2 names an inverse of each composition relation and never stores it (ontology_correction.md of
    ibn-agentic-ai-eval, point 6: the tools take either name and write the stored one); the store infers nothing, so a
    query naming one found nothing, with a warning (`:macTableOf` 3 times in
    reports/manual/connectivity-remove_ip-m1-seed446564138, 2026-12-08). The query must parse as it is:
    each name is rewritten only if the query still parses, which leaves it as written where `^` cannot stand (a
    term of VALUES or FILTER, a subject, a CONSTRUCT template), and never in a negated property set, where `^`
    would change what the set leaves out. A name in a string or a comment stays as written; one in an IRI written in
    full is read too, and written in full."""
    if not inverses:
        return query, []
    known = {**prefixes, **dict(_DECLARATION.findall(query))}
    candidates: list[tuple[int, int, str, str]] = []
    for match in re.finditer(rf"(?P<text>{_TEXT})|(?P<iri>{_IRI})|{_NAME}", query):
        if match.group("text") is not None:
            continue
        if match.group("iri") is not None:
            stored = inverses.get(match.group("iri")[1:-1])
            name = f"<{stored}>"
        else:
            prefix = match.group("prefix") or ""
            namespace = known.get(prefix)
            stored = inverses.get(namespace + match.group("local")) if namespace is not None else None
            local = stored[len(namespace):] if stored and stored.startswith(namespace) else ""
            name = f"{prefix}:{local}" if re.fullmatch(r"[A-Za-z_][\w\-]*", local) else f"<{stored}>"
        if stored is None or _in_negated_set(query, match.start()):
            continue
        before = query[:match.start()].rstrip()
        if before.endswith("^^"):  # a literal's datatype
            continue
        if before.endswith("^"):
            candidates.append((len(before) - 1, match.end(), f"^{match.group(0)}", name))
        else:
            candidates.append((match.start(), match.end(), match.group(0), f"^{name}"))
    text, shift, rewritten = query, 0, []
    for start, end, written, read in candidates:
        attempt = text[:start + shift] + read + text[end + shift:]
        try:
            prepareQuery(attempt)
        except Exception:  # noqa: BLE001 - a name where `^` cannot stand stays as written
            continue
        text, shift = attempt, shift + len(read) - (end - start)
        if (written, read) not in rewritten:
            rewritten.append((written, read))
    return text, rewritten


def _bind(node: Any, top: bool, bound: set[Variable]) -> None:
    """The variables a pattern of the algebra binds, into `bound`: those of its triples, of a BIND, a VALUES, a GRAPH,
    and what a subquery projects. Not a FILTER's (an EXISTS binds nothing), nor what MINUS removes."""
    name = getattr(node, "name", None)
    if name is None:
        return
    if name == "Project" and not top:
        bound.update(node.PV)
        return
    if name == "BGP":
        bound.update(term for triple in node.triples for term in triple if isinstance(term, Variable))
    elif name == "Extend":
        bound.add(node.var)
    elif name == "values":
        bound.update(var for row in node.res for var in row)
    elif name == "Graph" and isinstance(node.term, Variable):
        bound.add(node.term)
    for key in ("p1",) if name == "Minus" else ("p", "p1", "p2"):
        child = node.get(key)
        if child is not None:
            _bind(child, top and name != "Project", bound)


def unbound_selected(algebra: Any) -> tuple[list[str], list[str]]:
    """The variables a SELECT projects that no pattern of its WHERE binds, in the projection's order, and the
    variables it binds (without rdflib's own, `__agg_1__`), sorted. A projected variable nothing binds is valid SPARQL
    and comes back empty in every row: in reports/manual/connectivity-remove_ip-m1-seed446564138 (2026-12-08) the
    model selected `?interface` where its pattern bound `?iface`, about 19 times, and read the empty column as labels
    the graph lacked."""
    if getattr(algebra, "name", None) != "SelectQuery":
        return [], []
    bound: set[Variable] = set()
    _bind(algebra.p, True, bound)
    unbound = [str(var) for var in algebra.get("PV") or [] if var not in bound]
    return unbound, sorted(str(var) for var in bound if not str(var).startswith("__"))


#: A string that reads as a prefixed name: `":L3Interface"`, `"rdfs:label"`.
_PREFIXED_STRING = re.compile(r"(?P<prefix>[A-Za-z][\w.\-]*)?:(?P<local>[A-Za-z_][\w.\-]*)")


def iri_strings(query: str, prefixes: Mapping[str, str]) -> list[str]:
    """The strings of a query written as the prefixed name of a node or a term (`":L3Interface"`, `":Device"`), each
    once. STR() of a node is its whole IRI, never that name, so a test that compares them never holds: in the
    campaign test_full_sparql_kg-20261211T133209Z, 33 valid queries compared `STR(?iri)` with `":..."` (31 returned
    no row, without a word), and the model read "No L3Interface nodes at all" from them."""
    known = {prefix for prefix in prefixes} | {match.group(1) for match in _DECLARATION.finditer(query)}
    found: list[str] = []
    for match in re.finditer(_TEXT, query):
        written = match.group(0)
        if written.startswith("#"):
            continue
        quote = 3 if written[:3] in ('"""', "'''") else 1
        content = written[quote:-quote]
        name = _PREFIXED_STRING.fullmatch(content)
        if name and (name.group("prefix") or "") in known and written not in found:
            found.append(written)
    return found


def _variables(node: Any) -> set[str]:
    """Every variable an expression or a pattern of the algebra names, rdflib's own (`__agg_1__`) left out."""
    found: set[str] = set()
    todo = [node]
    while todo:
        item = todo.pop()
        if isinstance(item, Variable):
            if not str(item).startswith("__"):
                found.add(str(item))
        elif isinstance(item, Mapping):
            todo.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            todo.extend(item)
    return found


def _anchors(triple: Any) -> set[str]:
    """The nodes of the graph a triple names by their IRI, as `<iri>`: two patterns about the same node are linked by
    it (`:host-access-1 rdfs:label ?name . :host-access-1 :factKind ?kind`). A class after `a` links nothing: two kinds
    of nodes are not one node."""
    subject, predicate, value = triple
    found = {f"<{subject}>"} if isinstance(subject, URIRef) else set()
    if isinstance(value, URIRef) and predicate != RDF.type:
        found.add(f"<{value}>")
    return found


def _linked(node: Any) -> set[str]:
    """The variables a pattern names and the nodes its triples name by their IRI (`_anchors`)."""
    found = _variables(node)
    todo = [node]
    while todo:
        item = todo.pop()
        if getattr(item, "name", None) == "BGP":
            for triple in item.triples:
                found |= _anchors(triple)
        elif isinstance(item, Mapping):
            todo.extend(item.values())
        elif isinstance(item, (list, tuple)):
            todo.extend(item)
    return found


def _one_row(node: Any) -> bool:
    """Whether a subquery gives one row: an aggregate with no GROUP BY (a total), which pairs with every row of the
    query on purpose."""
    while getattr(node, "name", None) in ("Project", "Extend", "Filter", "OrderBy", "Slice", "Distinct", "Reduced",
                                          "ToMultiSet"):
        node = node.p
    if getattr(node, "name", None) != "AggregateJoin":
        return False
    group = node.p
    return getattr(group, "name", None) == "Group" and group.get("expr") is None


def _units(node: Any, units: list[set[str]], tests: list[set[str]]) -> None:
    """The units of a WHERE that bind variables together (a triple, an OPTIONAL, a VALUES, a BIND, a UNION, a
    subquery), into `units`, and the variables each test names (a FILTER, an OPTIONAL's condition), into `tests`."""
    name = getattr(node, "name", None)
    if name is None:
        return
    if name == "BGP":
        units.extend(unit for unit in (_variables(triple) | _anchors(triple) for triple in node.triples) if unit)
    elif name in ("Join",):
        _units(node.p1, units, tests)
        _units(node.p2, units, tests)
    elif name == "LeftJoin":
        _units(node.p1, units, tests)
        optional = _linked(node.p2)
        if optional:
            units.append(optional)
        if node.get("expr") is not None:
            tests.append(_variables(node.expr))
    elif name == "Filter":
        tests.append(_variables(node.expr))
        _units(node.p, units, tests)
    elif name == "Extend":
        _units(node.p, units, tests)
        # A BIND of a constant, or of an aggregate (rdflib's `__agg_1__`), gives each row one value: no pairing.
        used = _variables(node.expr)
        if used:
            units.append(used | ({str(node.var)} if not str(node.var).startswith("__") else set()))
    elif name == "values":
        if len(node.get("res") or []) > 1:
            units.append(_variables(node.res))
    elif name in ("Union", "Project"):
        variables = _variables(node.get("PV")) if name == "Project" else _linked(node)
        if variables and not (name == "Project" and _one_row(node)):
            units.append(variables)
    elif name == "Minus":
        _units(node.p1, units, tests)
    elif node.get("p") is not None:  # Group, AggregateJoin, ToMultiSet, OrderBy, Distinct, Slice, Graph...
        _units(node.p, units, tests)


def disjoint_groups(algebra: Any) -> list[list[str]]:
    """The groups of variables of a SELECT's WHERE that no triple, OPTIONAL, BIND, VALUES or FILTER links, each sorted,
    when there are two or more: the rows of each group are paired with every row of the others. One OPTIONAL left
    unlinked in the campaign above paired the 10 interfaces of the firewall with the status of 28 ports, and the model
    read the one port down as every interface of the firewall down."""
    if getattr(algebra, "name", None) != "SelectQuery":
        return []
    units: list[set[str]] = []
    tests: list[set[str]] = []
    where = algebra.p
    while getattr(where, "name", None) in ("Project", "Distinct", "Reduced", "Slice", "OrderBy"):
        where = where.p  # the query's own projection and modifiers, above its WHERE
    _units(where, units, tests)
    parent: dict[str, str] = {}

    def root(variable: str) -> str:
        while parent.setdefault(variable, variable) != variable:
            parent[variable] = parent[parent[variable]]
            variable = parent[variable]
        return variable

    def join(variables: Iterable[str]) -> None:
        listed = sorted(variables)
        if listed:
            first = root(listed[0])  # a unit of one variable is a group of its own
            for other in listed[1:]:
                parent[root(other)] = root(first)

    for unit in units:
        join(unit)
    bound = set(parent)
    for test in tests:
        join(test & bound)
    groups: dict[str, list[str]] = {}
    for variable in sorted(bound):
        groups.setdefault(root(variable), [])
        if not variable.startswith("<"):  # a node named by its IRI links, it is not shown
            groups[root(variable)].append(variable)
    shown = [group for group in groups.values() if group]
    return sorted(shown) if len(shown) > 1 else []


def schema_names(schema: SchemaDict, namespace: str) -> set[str]:
    """The local names of `namespace` the schema holds: its classes and the predicates they carry, which a name the
    model wrote without its prefix is compared with (`parse_errors.explain`)."""
    if not namespace:
        return set()
    iris = set(schema) | {predicate for predicates in schema.values() for predicate in predicates}
    return {iri[len(namespace):] for iri in iris if iri.startswith(namespace) and len(iri) > len(namespace)}


def is_update(query: str) -> bool:
    text = _without_comments(query)
    rest = text[_PROLOGUE.match(text).end():]
    return bool(re.match(rf"({'|'.join(UPDATE_KEYWORDS)})\b", rest, re.IGNORECASE))


def _has_service(node: Any) -> bool:
    """Whether a parsed query's algebra holds a SERVICE pattern (a federated query)."""
    if getattr(node, "name", None) == "ServiceGraphPattern":
        return True
    if isinstance(node, Mapping):
        return any(_has_service(value) for value in node.values())
    if isinstance(node, (list, tuple)):
        return any(_has_service(value) for value in node)
    return False


@dataclass
class Checked:
    """What `check` made of a query: the text that runs, its form, the validation's warnings, the names it rewrote
    (`rewrite_prefixed_names` and `rewrite_inverses`: as written, as read), the variables it selects and nothing
    binds (`unbound_selected`) with those it binds, or why it is refused."""
    query: str
    sent: str
    form: str | None = None
    errors: list[str] = field(default_factory=list)
    refusal: str | None = None
    rewritten: list[tuple[str, str]] = field(default_factory=list)
    inverted: list[tuple[str, str]] = field(default_factory=list)
    unbound: list[str] = field(default_factory=list)
    bound: list[str] = field(default_factory=list)
    #: The strings written as a prefixed name (`iri_strings`), and the groups of variables nothing links
    #: (`disjoint_groups`).
    iri_strings: list[str] = field(default_factory=list)
    disjoint: list[list[str]] = field(default_factory=list)

    @property
    def fixed_query(self) -> str | None:
        """The query that runs when it differs from the model's: with the prefixes it did not declare, each name
        of a prefix it wrote after `:` written with that prefix, and each named inverse read backwards."""
        return self.sent if self.sent != self.query else None


def check(query: str, schema: SchemaDict, prefixes: Mapping[str, str], endpoint: str,
          inverses: Mapping[str, str] | None = None) -> Checked:
    """The query declared, parsed and validated against `schema` (the schema of `endpoint`), or refused: an update,
    a federated query, a query rdflib cannot parse. sparql-llm's validation warns of a class the schema has not or a
    predicate a class does not carry; it does not refuse. `inverses` are the graph's named inverses it never stores,
    each IRI with the IRI of the relation it is the inverse of (`rewrite_inverses`)."""
    query = (query or "").strip()
    if not query:
        return Checked(query, query, refusal="the query is empty")
    if is_update(query):
        return Checked(query, query, refusal="an update is refused: execute_sparql_query reads the graph and never "
                                             "changes it. The network is changed with the device tools.")
    written, rewritten = rewrite_prefixed_names(query, prefixes)
    sent = declare_prefixes(written, prefixes)
    try:
        parsed = prepareQuery(sent)
    except Exception as exc:  # noqa: BLE001 - pyparsing's and rdflib's errors, answered to the model
        reason = parse_errors.explain(sent, exc, update=False, shift=len(sent) - len(written),
                                      names=schema_names(schema, prefixes.get("", "")))
        return Checked(query, sent, refusal=f"the query does not parse: {reason}", rewritten=rewritten)
    sent, inverted = rewrite_inverses(sent, prefixes, inverses or {})
    if inverted:
        parsed = prepareQuery(sent)
    if _has_service(parsed.algebra):
        return Checked(query, sent, refusal="a federated query (SERVICE) is refused: the graph is the only source",
                       rewritten=rewritten, inverted=inverted)
    output = validate_sparql(sent, endpoint, dict(prefixes), {endpoint: schema})
    if output.get("fixed_query"):
        sent = output["fixed_query"]
    unbound, bound = unbound_selected(parsed.algebra)
    return Checked(query, sent, form=FORMS.get(parsed.algebra.name), errors=sorted(output.get("errors") or []),
                   rewritten=rewritten, inverted=inverted, unbound=unbound, bound=bound if unbound else [],
                   iri_strings=iri_strings(written, prefixes), disjoint=disjoint_groups(parsed.algebra))
