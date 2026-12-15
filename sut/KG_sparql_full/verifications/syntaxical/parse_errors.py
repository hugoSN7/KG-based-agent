"""What a SPARQL text rdflib cannot parse is told: where the parser stops, and the rule of SPARQL it breaks.

rdflib answers a query or an update it cannot read with pyparsing's message, which names where the element it
could not read STARTS, not where the text goes wrong:

- in a query, the start of the block of the WHERE (`Expected SelectQuery, found 'OPTIONAL'`) when the error is a
  path inside that OPTIONAL;
- in an update, the start of the operation (`Expected end of text, found 'INSERT'`) whatever is wrong in it.

In the campaign test_full_sparql_kg-20261211T133209Z (qwen3.5-9b, KG_sparql_full) 321 queries of 714 and 95 updates
of 158 were refused so, and the model read the position as the rule: "NO OPTIONAL IN SELECT QUERIES!", "The parser
doesn't allow any FILTER statements", "The INSERT statement is too long". `explain` reads the text again, the block
rdflib named alone (`_locate`, with rdflib's own grammar), so that the answer names the line where the parser really
stops; and it names the rule a form of the text breaks, for the forms the campaign repeated (`_hints`): a second
WHERE, a path written from a variable (`?d/ipForwarding`), a name without its prefix, two operations without `;`,
a DATA block or a DELETE WHERE followed by a WHERE, square brackets for an IRI, a missing `.`, a function SPARQL does
not have, `<>` for "different from".

It says what is wrong with the text as SPARQL; it never guesses what the query meant to find. Nothing here may break
a check: `explain` answers rdflib's message alone when it cannot read the text again.
"""
from __future__ import annotations

import re
from typing import Iterable

import pyparsing as pp
from rdflib.plugins.sparql import parser as grammar
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.processor import prepareUpdate

#: A string (long or short, either quote) or a comment, and an IRI written in full: masked before the text is read.
_STRINGS = (
    r'"""(?:[^"\\]|\\.|"(?!""))*"""',
    r"'''(?:[^'\\]|\\.|'(?!''))*'''",
    r'"(?:[^"\\\n]|\\.)*"',
    r"'(?:[^'\\\n]|\\.)*'",
    r"#[^\n]*",
)
_MASKED = re.compile("|".join((*_STRINGS, r'<[^<>"{}|^`\\\s]*>')))
_MASKED_STRINGS = re.compile("|".join(_STRINGS))
#: A prefixed name (`:name`, `rdfs:label`, `nman:Route_x`, a prefix declared `PREFIX nman:`), a variable, a language
#: tag, a number: what is not a bare word.
_NOT_A_WORD = re.compile(r"(?:[A-Za-z][\w.\-]*)?:[\w.\-]*|[?$]\w+|@[A-Za-z][\w\-]*|\b\d[\w.]*")
_WORD = re.compile(r"[A-Za-z_][\w\-]*")
#: One term of a triple, a path counting as one (`:routePartOfTable/:routingConfiguredOn`, `^:hosts`).
_NAME_OR_VARIABLE = r"(?:\^?(?:[A-Za-z][\w.\-]*)?:[\w.\-]+|[?$]\w+)"
_TERMS = re.compile(rf"{_NAME_OR_VARIABLE}(?:\s*[/|]\s*\^?[?$]?[\w.\-:]+)*|\S+")
#: SPARQL 1.1's keywords, and the word `a`: not a name without its prefix.
KEYWORDS = frozenset("""
    BASE PREFIX SELECT CONSTRUCT DESCRIBE ASK DISTINCT REDUCED AS FROM NAMED WHERE ORDER BY ASC DESC LIMIT OFFSET
    GROUP HAVING VALUES UNDEF OPTIONAL FILTER BIND UNION MINUS GRAPH SERVICE SILENT EXISTS NOT IN SEPARATOR
    INSERT DELETE DATA WITH USING DEFAULT ALL LOAD CLEAR DROP CREATE ADD MOVE COPY TO INTO A TRUE FALSE
""".split())
#: SPARQL 1.1's functions and aggregates (and those keywords a parenthesis may follow).
FUNCTIONS = frozenset("""
    STR LANG LANGMATCHES DATATYPE BOUND IRI URI BNODE RAND ABS CEIL FLOOR ROUND CONCAT STRLEN UCASE LCASE
    ENCODE_FOR_URI CONTAINS STRSTARTS STRENDS STRBEFORE STRAFTER YEAR MONTH DAY HOURS MINUTES SECONDS TIMEZONE TZ NOW
    UUID STRUUID MD5 SHA1 SHA256 SHA384 SHA512 COALESCE IF STRLANG STRDT SAMETERM ISIRI ISURI ISBLANK ISLITERAL
    ISNUMERIC REGEX SUBSTR REPLACE COUNT SUM MIN MAX AVG SAMPLE GROUP_CONCAT EXISTS NOT IN FILTER BIND VALUES ASC
    DESC GROUP ORDER HAVING
""".split())
#: The functions the model reached for under another name.
_CLOSE_FUNCTIONS = {"STREND": "STRENDS", "STRSTART": "STRSTARTS", "STARTSWITH": "STRSTARTS", "ENDSWITH": "STRENDS",
                    "CONTAIN": "CONTAINS", "LOWER": "LCASE", "UPPER": "UCASE", "LENGTH": "STRLEN",
                    "SUBSTRING": "SUBSTR", "ISNULL": "!BOUND", "LIKE": "REGEX or CONTAINS"}
#: The update operations, the words they start with, and their grammar.
_OPERATIONS = (("INSERT DATA", grammar.InsertData), ("DELETE DATA", grammar.DeleteData),
               ("DELETE WHERE", grammar.DeleteWhere))
_OPERATION_START = re.compile(r"(?:INSERT|DELETE|WITH)\b", re.IGNORECASE)
#: The blocks a WHERE holds, by the word they start with; triples otherwise.
_BLOCKS = (("OPTIONAL", grammar.OptionalGraphPattern), ("FILTER", grammar.Filter), ("BIND", grammar.Bind),
           ("VALUES", grammar.InlineData), ("MINUS", grammar.MinusGraphPattern), ("GRAPH", grammar.GraphGraphPattern),
           ("SERVICE", grammar.ServiceGraphPattern))
_POSITION = re.compile(r"\s*\(at char (\d+)\),\s*\(line:\d+, col:\d+\)")
#: How many times a block is read again inside the block before it.
_DEPTH = 6


def mask(text: str, *, iris: bool = True) -> str:
    """The text with its strings, its comments and (`iris`) its IRIs written in full blanked, every other character
    kept in place: what a form of SPARQL is looked for in, without the words of a label or of an IRI. A string and an
    IRI leave `~` where they start, a term of their triple."""
    pattern = _MASKED if iris else _MASKED_STRINGS

    def blank(match: re.Match) -> str:
        written = match.group(0)
        kept = "" if written.startswith("#") else "~"
        return kept + re.sub(r"[^\n]", " ", written[len(kept):])

    return pattern.sub(blank, text)


def _skip(text: str, position: int) -> int:
    while position < len(text) and text[position].isspace():
        position += 1
    return position


def _element(text: str, position: int, update: bool) -> pp.ParserElement | None:
    """The grammar of what starts at `position`: an update's operation, a block of a WHERE, or triples."""
    rest = text[position:position + 40]
    head = " ".join(rest.split()[:2]).upper()
    if update and _OPERATION_START.match(rest):
        for words, element in _OPERATIONS:
            if head.startswith(words):
                return element
        return grammar.Modify
    if rest.startswith("{"):
        return grammar.GroupOrUnionGraphPattern
    word = re.match(r"[A-Za-z]+", rest)
    for name, element in _BLOCKS:
        if word and word.group(0).upper() == name:
            return element
    if rest[:1] in "?$:<_[(\"'" or re.match(r"[A-Za-z][\w.\-]*:", rest):
        return grammar.TriplesBlock
    return None


def _locate(text: str, position: int, update: bool) -> int:
    """Where the parser really stops: the block that starts at `position` read alone, again inside it while it fails
    further in, or just past it when it reads whole (what follows it is what rdflib could not read)."""
    for depth in range(_DEPTH):
        start = _skip(text, position)
        element = _element(text, start, update)
        if element is None:
            return start
        try:
            read = pp.Located(element).parse_string(text[start:])
        except pp.ParseBaseException as exc:
            if exc.loc <= 0:
                return start
            position = start + exc.loc
            called = re.search(r"(?<![\w:?$.\-])[A-Za-z_]\w*$", text[start:position])
            if called and text[position:position + 1] == "(":
                # Stopped at the call of a name the grammar does not have (`STREND(`): the name is where it stops.
                return start + called.start()
            if element is grammar.TriplesBlock:
                # Triples are the innermost block. A triple that fails at its end (`}`, `.`) holds a term too many
                # or too few: the triple is what is wrong, not the brace.
                stop = _skip(text, position)
                if stop >= len(text) or text[stop] in "}.":
                    return start
                # pyparsing stops past a word it could not read (`?d ipForwarding ?f`): the word is where it stops.
                word = re.search(r"(?<![\w:?$.\-\"'<])[A-Za-z_][\w\-]*\s*$", text[start:position])
                if word and word.group(0).strip().lower() not in ("a", "true", "false"):
                    return start + word.start()
                return position
            continue
        except Exception:  # noqa: BLE001 - a grammar's own failure: the block stays where rdflib put it
            return start
        if depth:
            # Reached where the block around it failed, and readable alone: what precedes it is what is wrong
            # (a `.` left out), and the parser stops here.
            return start
        previous = text[:start].rstrip()
        if element is grammar.TriplesBlock and previous and previous[-1] not in ".;,{}[(":
            # Triples readable alone right after a term: the `.` before them is what is missing, here.
            return start
        return _skip(text, start + int(read.get("locn_end", 0)))
    return _skip(text, position)


def _line(text: str, position: int, shift: int) -> tuple[int, str]:
    """The line of `position` in the model's own text (`shift` characters were declared before it), and what the
    parser could not read from there, to the end of that line."""
    own = _skip(text, max(0, position - shift) + shift) - shift
    body = text[shift:]
    line = body[:own].count("\n") + 1
    rest = body[own:].split("\n", 1)[0].strip()
    return line, (rest[:60] + ("..." if len(rest) > 60 else ""))


def _parses(text: str, update: bool) -> bool:
    try:
        (prepareUpdate if update else prepareQuery)(text)
    except Exception:  # noqa: BLE001 - whatever rdflib says, it does not parse
        return False
    return True


def _bare_words(masked: str, names: frozenset[str]) -> tuple[list[str], list[str]]:
    """The words written without a prefix that SPARQL does not know (`managesSubnet`, `table` in `:x/table`), and the
    functions it does not have (`STREND(`), each once, in the text's order."""
    words: list[str] = []
    functions: list[str] = []
    text = _NOT_A_WORD.sub(lambda match: " " * len(match.group(0)), masked)
    for match in _WORD.finditer(text):
        word = match.group(0)
        upper = word.upper()
        called = text[match.end():].lstrip().startswith("(")
        if called:
            if upper not in FUNCTIONS and upper not in KEYWORDS and word not in functions:
                functions.append(word)
            continue
        if upper in KEYWORDS or upper in FUNCTIONS or word in words:
            continue
        words.append(word)
    return words, functions


def _hints(sent: str, found: str, position: int, located: int, update: bool, names: frozenset[str]) -> list[str]:
    """The rules of SPARQL the text breaks, for the forms the model repeated."""
    masked = mask(sent)
    hints: list[str] = []
    before = masked[:position]
    found_upper = found.upper()
    if found_upper == "WHERE":
        if update and re.search(r"\bDELETE\s+WHERE\s*\{[^{}]*\}\s*$", before, re.IGNORECASE):
            hints.append("DELETE WHERE { ... } is itself the WHERE of the deletion: it takes no second WHERE. To "
                         "delete the triples a pattern finds, write DELETE { ... } WHERE { ... }.")
        elif update and re.search(r"\bDATA\s*\{[^{}]*\}\s*$", before, re.IGNORECASE):
            hints.append("INSERT DATA and DELETE DATA take constants and no WHERE. To use the variables a pattern "
                         "binds, write INSERT { ... } WHERE { ... } (or DELETE { ... } INSERT { ... } WHERE { ... }).")
        elif not update:
            hints.append("A query has one WHERE: every triple, OPTIONAL, FILTER and BIND goes within the braces of the "
                         "first, and ORDER BY, LIMIT and OFFSET come after its closing brace.")
        elif re.search(r"\bWHERE\s*\{.*\}\s*$", before, re.IGNORECASE | re.DOTALL):
            hints.append("An operation has one WHERE: every pattern and FILTER goes within the braces of the first.")
    if update and found_upper in ("INSERT", "DELETE") and before.strip() and _parses(sent[:position], True):
        hints.append("Two operations follow each other with no `;` between them: end the first with `;`, or write "
                     "one DELETE { ... } INSERT { ... } WHERE { ... }.")
    if update and re.search(r"\b(?:LIMIT|OFFSET|ORDER\s+BY)\b", masked, re.IGNORECASE):
        hints.append("An update takes no LIMIT, OFFSET or ORDER BY: they belong to a query.")
    for match in re.finditer(r"([?$]\w+)\s*/\s*\^?\s*((?:[A-Za-z][\w.\-]*)?:?[A-Za-z_][\w.\-]*)", masked):
        step = match.group(2) if ":" in match.group(2) else f":{match.group(2)}"
        hints.append(f"`{match.group(0).strip()}`: a path is made of predicates, never of a node and a predicate. "
                     f"Write the node, the predicate, then the value: `{match.group(1)} {step} ?value`.")
        break
    for match in re.finditer(r"((?:[A-Za-z][\w.\-]*)?:[\w.\-]+)\s*/\s*([?$]\w+)", masked):
        hints.append(f"`{match.group(0).strip()}`: a variable is no step of a path, whose steps are predicates. To "
                     f"name the node between two relations, write two triples: `?x {match.group(1)} "
                     f"{match.group(2)} . {match.group(2)} :... ?value`.")
        break
    bracket = re.search(r"\[\s*((?:[A-Za-z][\w.\-]*)?:?[A-Za-z_][\w.\-]*)\s*\]", masked)
    if bracket:
        hints.append(f"`{bracket.group(0)}` is no IRI: square brackets make a blank node. A node is written by its "
                     f"IRI as it is: `{bracket.group(1) if ':' in bracket.group(1) else ':' + bracket.group(1)}`.")
    elif update and "[" in masked:
        hints.append("`[ ... ]` is a blank node, a node with no IRI, which a write refuses: name each node by its IRI.")
    words, functions = _bare_words(masked, names)
    words = [word for word in words if not (bracket and word == bracket.group(1))]
    if words:
        known = [word for word in words if word in names]
        unknown = [word for word in words if word not in names]
        parts = []
        if known:
            parts.append(", ".join(f"`{word}`" for word in known[:4]) + " " + ("is" if len(known) == 1 else "are")
                         + " written without a prefix: write " + ", ".join(f"`:{word}`" for word in known[:4]))
        if unknown:
            parts.append(", ".join(f"`{word}`" for word in unknown[:4]) + " " + ("is" if len(unknown) == 1 else "are")
                         + " no name of SPARQL nor of the graph")
        hints.append("; ".join(parts) + ". A name of the graph (a node, a class, a predicate, each step of a path "
                     "such as `:routePartOfTable/:routingConfiguredOn`) is a prefixed name or an IRI.")
    for function in functions[:2]:
        close = _CLOSE_FUNCTIONS.get(function.upper())
        hints.append(f"`{function}(` is no function of SPARQL" + (f": it has {close}" if close else "")
                     + ". Its string functions are STR, STRSTARTS, STRENDS, CONTAINS, REGEX, LCASE, STRBEFORE.")
    if found_upper in FUNCTIONS - KEYWORDS and not re.search(r"\b(?:FILTER|BIND)\s*\(\s*$", before, re.IGNORECASE):
        hints.append(f"`{found}(...)` cannot stand as a pattern: a test goes in FILTER(...), a computed value in "
                     f"BIND(... AS ?name).")
    if found == "|" and "||" in masked:
        hints.append("`||` joins tests within FILTER(...). To match one pattern or another, write "
                     "{ ... } UNION { ... }.")
    for match in re.finditer(r"\bVALUES\s+", masked, re.IGNORECASE):
        names_end = re.match(r"(?:[?$]\w+\s*)+", masked[match.end():])
        after = masked[match.end() + (names_end.end() if names_end else 0):].lstrip()
        if names_end and after and after[0] not in "{(":
            hints.append(f"VALUES lists its values within braces: `VALUES {names_end.group(0).strip()} {{ ... }}`.")
            break
    for match in re.finditer(r"\bFILTER\s*\(\s*((?:[?$]\w+|(?:[A-Za-z][\w.\-]*)?:[\w.\-]+)\s+(?:a|(?:[A-Za-z][\w.\-]*)?"
                             r":[\w.\-/:]+)\s+(?:[?$]\w+|(?:[A-Za-z][\w.\-]*)?:[\w.\-]+|~\s*))\s*\)", masked):
        hints.append(f"FILTER takes a test, not a triple: `{sent[match.start(1):match.end(1)].strip()}` is a pattern. "
                     "Write it as a triple within the WHERE, or test it with FILTER EXISTS { ... }.")
        break
    if update and re.search(r"(INSERT|DELETE)\s*(?:DATA\s*)?\{[^}]*(\^:|\^<|/:)", sent, re.IGNORECASE | re.DOTALL):
        hints.append("A template (the braces after INSERT or DELETE) takes plain triples, not paths: write each "
                     "relation in its own direction.")
    if re.search(r"[?$]\w+\s*<>|<>\s*[?$~\d]", mask(sent, iris=False)):
        hints.append("`<>` is an empty IRI, not \"different from\": write `!=`.")
    if located < len(masked):
        # A `.` within a name (`:L3Interface_firewall_eth1.100`) ends no triple.
        masked = re.sub(r"(?<=[\w\-])\.(?=[\w\-])", "_", masked)
        term = re.match(r"[?$]\w|(?:[A-Za-z][\w.\-]*)?:[A-Za-z_]", masked[located:])
        previous = masked[:located].rstrip()
        gap = masked[len(previous):located]
        dot_missing = bool(term and previous and previous[-1] not in ".;,{}[(" and "\n" in gap and not re.search(
            r"\b(?:WHERE|DATA|INSERT|DELETE|OPTIONAL|MINUS|UNION|GRAPH)\s*$", previous, re.IGNORECASE))
        if dot_missing:
            hints.append("The line before it ends without `.`: a triple ends with `.` before the next subject, or "
                         "with `;` to give the same subject another predicate.")
        # The statement the parser stopped in: from the `.`, `;` or `{` before it to the next `.` or brace.
        cut = max(masked.rfind(char, 0, located) for char in ".;{")
        statement = masked[cut + 1:] if cut >= 0 else ""
        statement = re.match(r"[^.;{}]*", statement).group(0) if statement else ""
        # Triples only: a FILTER, a BIND or an object list (`a :A, :B`) is no statement of terms to count.
        triple_like = not re.search(r"[(),\[\]]|\b(?:FILTER|BIND|VALUES|OPTIONAL|MINUS|UNION|GRAPH|SERVICE|SELECT"
                                    r"|WHERE|INSERT|DELETE|DATA)\b", statement, re.IGNORECASE)
        # A literal's datatype or language is part of the literal.
        counted = re.sub(r"\^\^(?:[A-Za-z][\w.\-]*)?:[\w.\-]+|@[A-Za-z][\w\-]*", "", statement)
        terms_found = _TERMS.findall(counted) if triple_like and not dot_missing else []
        count = len(terms_found)
        shown = re.sub(r"\s+", " ", sent[cut + 1:cut + 1 + len(statement)].strip())
        if cut >= 0 and masked[cut] == "." and count == 2 and not statement.strip().startswith(("?", "$")):
            hints.append(f"`{shown}` has no subject: the `.` before it ended the triples of the subject above. To "
                         "give that subject another predicate, end the line before with `;`.")
        elif cut >= 0 and masked[cut] == ";" and count == 3 and re.match(_NAME_OR_VARIABLE, terms_found[0]):
            hints.append(f"`; {shown}`: after `;` come a predicate and its value, for the same subject. To start a "
                         f"triple of another subject, end the one before with `.`.")
        elif cut >= 0 and masked[cut] in ".{" and count == 4:
            hints.append(f"`{shown}` holds {count} terms: a triple is a subject, a predicate and a value. To walk two "
                         "relations, join them in one path (`:hasARPTable/:hasARPEntry`).")
    unique: list[str] = []
    for hint in hints:
        if hint not in unique:
            unique.append(hint)
    return unique


def explain(sent: str, error: BaseException, *, update: bool, shift: int = 0, names: Iterable[str] = ()) -> str:
    """rdflib's message without its character count, then where the parser stops in the model's own lines and the
    rules the text breaks. `sent` is the text parsed: the model's, after `shift` characters of PREFIX lines declared
    before it. `names` are the local names of the graph's namespace, which a word without its prefix is told."""
    message = str(error).strip()
    try:
        position_match = _POSITION.search(message)
        found = re.search(r"found '([^']*)'", message)
        if position_match is None or found is None:
            # No place named (`Unknown namespace prefix`): only what the whole text shows.
            hints = _hints(sent, "", len(sent), len(sent), update, frozenset(names))
            return " ".join([message.rstrip(".") + ".", *hints])
        position = int(position_match.group(1))
        head = _POSITION.sub("", message).strip()
        located = position
        starts_operation = update and _OPERATION_START.match(sent[position:position + 10]) is not None
        if not (starts_operation and _parses(sent[:position], True)):
            if "Expected SelectQuery" in head or "Expected {SelectQuery" in head or starts_operation:
                located = _locate(sent, position, update)
        rdflib_line, _ = _line(sent, position, shift)
        line, rest = _line(sent, located, shift)
        parts = [head + f" (line {rdflib_line})." if located == position else head + "."]
        if located != position:
            parts.append(f"That is where the {'operation' if update else 'block'} it could not read starts; the "
                         f"parser stops further in, at line {line}: `{rest}`.")
        hints = _hints(sent, found.group(1), position, located, update, frozenset(names))
        if not update and "Expected end of text" in head and found.group(1).upper() in (
                "FILTER", "OPTIONAL", "BIND", "VALUES", "MINUS"):
            hints.insert(0, f"{found.group(1).upper()} goes within the braces of WHERE: here the WHERE block closes "
                            "before it.")
        return " ".join(parts + hints)
    except Exception:  # noqa: BLE001 - the explanation may fail; rdflib's message stays
        return message
