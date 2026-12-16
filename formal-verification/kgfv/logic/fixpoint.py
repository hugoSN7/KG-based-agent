"""Flow rules decided on the forwarding graph, as least fixpoints (constrained
Horn clauses, Z3's Spacer engine), instead of along K-step unrolled paths
(``Network.path``). The translations of the rules are in ``graph_rules.py``;
this module is the engine they share. Both encodings use the same definitions
and must give the same verdicts: ``python -m kgfv.logic.graph_rules KG_DIR``
compares them.

**The graph.** A node is a chassis c with the interface i a packet enters it
by. An edge leaving (c, i) is one way ``Step`` treats a packet there: forwarded
to (c', i'), delivered, sent out of the network, or dropped. It is labelled by
two formulas over the packet -- source s, destination d, protocol p, port q --
and the source s' after the hop (source NAT rewrites it; nothing else
changes):

* ``Step(c, ⊤, i, s, d, p, q, e, out, hout, o, c', ⊤, i', s')``, for every FIB
  entry e of c (longest-prefix match is part of Step), and
* ``HopAccepts(c, ⊤, i, o, s, d, p, q)`` when the hop has an egress o and c can
  refuse a packet (``Network.filtering_devices``), as in ``accepted_all``.

A packet class may fix d, p or q (DHCP_DNS_UNREACHABLE: one DNS server, udp/53):
the labels then hold the constants, and longest-prefix match is decided while
the graph is built.

**The fixpoint.** For a set of start nodes with their packets, reachability is
the least relation closed under

    R_{c,i}(h, f̄)     ← Init_{c,i}(h) ∧ f̄ = start flags
    R_{c',i'}(h', f̄') ← R_{c,i}(h, f̄) ∧ label(h, h') ∧ f̄' = f̄ ∨ obs(h)

(h' is h with the translated source; f̄ are the flags of the clause's monitors,
``Monitor``: path properties such as "has crossed the DMZ firewall" become
state). A goal ``Ok ← R_{c,i}(h, f̄) ∧ label ∧ goal(edge, f̄')`` asks whether
some packet ends as the rule says -- delivered to a subnet, refused, dropped.
There is no bound K: the least fixpoint is the transitive closure first-order
logic cannot define (SEMANTICS.md). A forwarding loop, which the paths detect
as K steps without an end, is a node met twice: forwarding depends on the
device and the destination only, so from there the packet goes round for
ever. ``Horn(loops=True)`` tracks pairs L_{m,n} (left m, now at n) inside the
graph's cycles and derives Ok from L_{m,m}.

Spacer answers with a derivation when Ok is derivable -- the path, with a
concrete packet at each node (``Answer.trace``) -- and otherwise with an
inductive invariant: an interpretation of every R_{c,i}, closed under the
edges, that excludes Ok. ``Horn.cut`` reads from it where the flow stops
(dropped, refused, ended elsewhere, or a cycle), each confirmed by a packet
Spacer derives.

**Labels over the packet only.** Every individual argument of Step and
HopAccepts is a constant, so the ground unfolding (``dsl.Definition``) decides
almost every atom. What it leaves is closed under Δ (``_Closure``): an atom
with a symbolic argument becomes its extension, which is Δ's axiom for it;
``rank`` of a name becomes its number; a closed quantified subformula (prefix
lengths compared in ``Better``) is decided by Z3. The labels are then
bit-vector and integer formulas over the packet, which is what Spacer takes.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Iterable, Sequence

import z3

from .datatypes import ip_text
from .dsl import _SYMBOLIC, _concrete, mk_and, mk_eq, mk_or
from .network import DELIVER, DROP, EXITS, FWD, Network
from .prove import Prover
from .theory import BV32

OUTCOME_TEXT = {FWD: "forwards it", DELIVER: "delivers it", EXITS: "sends it out of the network", DROP: "drops it"}
PROTO_TEXT = {1: "icmp", 6: "tcp", 17: "udp"}
# Spacer's rule transformations inline and slice the relations; turned off,
# its derivations and invariants name every node of the graph.
SPACER_OPTIONS = ("xform.inline_linear", False, "xform.inline_eager", False, "xform.slice", False,
                  "xform.tail_simplifier_pve", False, "xform.coalesce_rules", False, "xform.compress_unbound", False)

Node = tuple[str, str]  # (chassis, interface the packet enters it by)


def _has_var(term: z3.ExprRef) -> bool:
    if z3.is_var(term):
        return True
    return z3.is_app(term) and any(_has_var(a) for a in term.children())


def _walk(g: z3.ExprRef, into_quantifiers: bool = True):
    seen, stack = set(), [g]
    while stack:
        e = stack.pop()
        if e.get_id() in seen:
            continue
        seen.add(e.get_id())
        yield e
        if z3.is_quantifier(e):
            if into_quantifiers:
                stack.append(e.body())
        elif z3.is_app(e):
            stack.extend(e.children())


def _sat(formula: z3.BoolRef) -> bool:
    solver = z3.Solver()
    solver.add(formula)
    return solver.check() == z3.sat


class _Closure:
    """Formulas over the packet only: what the ground unfolding leaves of Σ is
    eliminated by Δ."""

    def __init__(self, network: Network, prover: Prover, packet: Iterable[z3.ExprRef]) -> None:
        self.T, self.P = network.T, prover
        self.sigma = {decl.get_id(): name for name, decl in self.T.decls.items()}
        self.rank = self.T.rank.get_id()
        self.packet = {v.get_id() for v in packet}
        self._decided: dict[int, tuple[z3.ExprRef, z3.BoolRef]] = {}

    def __call__(self, formula: z3.BoolRef) -> z3.BoolRef:
        g = z3.simplify(formula)
        g = self._replace(g, self._atoms(g))
        g = self._replace(g, self._quantifiers(g))
        self._check(g)
        return g

    def holds(self, formula: z3.BoolRef) -> bool:
        """The truth value of a closed formula (no packet variable)."""
        g = self(formula)
        if z3.is_true(g) or z3.is_false(g):
            return z3.is_true(g)
        return _sat(g)

    @staticmethod
    def _replace(g: z3.BoolRef, pairs: list) -> z3.BoolRef:
        return z3.simplify(z3.substitute(g, *pairs)) if pairs else g

    def _atoms(self, g: z3.ExprRef) -> list[tuple[z3.ExprRef, z3.ExprRef]]:
        """rank(name) by its number; an atom of Σ (no bound variable in its
        arguments) by its extension."""
        pairs = []
        for e in _walk(g):
            if not z3.is_app(e) or z3.is_quantifier(e):
                continue
            did = e.decl().get_id()
            if did == self.rank:
                name = _concrete(e.arg(0))
                if name is not _SYMBOLIC:
                    pairs.append((e, z3.IntVal(self.T.rank_of[name])))
            elif did in self.sigma and not any(_has_var(a) for a in e.children()):
                pairs.append((e, self._extension(self.sigma[did], e.children())))
        return pairs

    def _extension(self, symbol: str, args: list[z3.ExprRef]) -> z3.BoolRef:
        """symbol(args) ↔ ⋁_{t ∈ ext(symbol)} args = t: Δ's axiom for the symbol."""
        sorts = self.T.arg_sorts[symbol]
        known = [_concrete(a) for a in args]
        fixed = {pos: k for pos, k in enumerate(known) if k is not _SYMBOLIC}
        free = [pos for pos in range(len(args)) if pos not in fixed]
        return mk_or([mk_and([mk_eq(args[pos], self.T.value(sorts[pos], row[pos])) for pos in free])
                      for row in self.T.lookup(symbol, fixed)])

    def _quantifiers(self, g: z3.ExprRef) -> list[tuple[z3.ExprRef, z3.BoolRef]]:
        return [(e, self._decide(e)) for e in _walk(g, into_quantifiers=False) if z3.is_quantifier(e)]

    def _decide(self, q: z3.QuantifierRef) -> z3.BoolRef:
        hit = self._decided.get(q.get_id())
        if hit is None:
            symbols = [e for e in _walk(q) if z3.is_app(e) and not z3.is_quantifier(e)
                       and e.decl().kind() == z3.Z3_OP_UNINTERPRETED]
            if any(e.get_id() in self.packet for e in symbols):
                raise ValueError(f"a quantified subformula depends on the packet: {q}")
            # Arithmetic alone (prefix lengths): a solver of its own; Σ left: against Δ.
            value = self.P.satisfiable(q) if symbols else _sat(q)
            hit = (q, z3.BoolVal(value))
            self._decided[q.get_id()] = hit
        return hit[1]

    def _check(self, g: z3.ExprRef) -> None:
        for e in _walk(g):
            if z3.is_quantifier(e):
                raise ValueError(f"a quantifier is left in a label: {e}")
            if e.decl().kind() == z3.Z3_OP_UNINTERPRETED and not (e.num_args() == 0 and e.get_id() in self.packet):
                raise ValueError(f"a symbol of Σ is left in a label: {e}")


# ---------------------------------------------------------------------- #
# The forwarding graph
# ---------------------------------------------------------------------- #
@dataclass
class Edge:
    source: Node
    target: Node | None  # None: the packet's path ends here (delivered, sent out, dropped)
    outcome: int
    entry: str | None
    egress: str | None
    step: z3.BoolRef  # Step at the hop, over the packet and s'
    accept: z3.BoolRef  # HopAccepts at the hop (true where nothing filters)

    @property
    def device(self) -> str:
        return self.source[0]


class FlowGraph:
    """The forwarding graph of a packet class: all packets, or those with a
    given destination, protocol or port."""

    def __init__(self, network: Network, prover: Prover, dst: int | None = None, proto: int | None = None,
                 port: int | None = None) -> None:
        self.N, self.T, self.P = network, network.T, prover
        self.s, self.d, self.s2 = z3.BitVec("src", 32), z3.BitVec("dst", 32), z3.BitVec("src'", 32)
        self.p, self.q = z3.Int("proto"), z3.Int("port")
        # The terms the labels use: the variable, or the class's constant.
        self.dt = z3.BitVecVal(dst, 32) if dst is not None else self.d
        self.pt = z3.IntVal(proto) if proto is not None else self.p
        self.qt = z3.IntVal(port) if port is not None else self.q
        self.packet_class = mk_and([*([self.d == dst] if dst is not None else []),
                                    *([self.p == proto] if proto is not None else []),
                                    *([self.q == port] if port is not None else []),
                                    self.p >= 0, self.p <= 255, self.q >= 0, self.q <= 65535])
        self.close = _Closure(network, prover, [self.s, self.d, self.p, self.q, self.s2])
        self.chassis = self.T.members("PhysicalChassis")
        self.filtering = set(network.filtering_devices())
        self._device: dict[str, list[Edge]] = {}
        self._edges: dict[Node, list[Edge]] = {}
        self._accept: dict[tuple, z3.BoolRef] = {}

    def k(self, name: str) -> z3.ExprRef:
        return self.T.const[name]

    def holds(self, formula: z3.BoolRef) -> bool:
        return self.close.holds(formula)

    @property
    def header(self) -> tuple[z3.ExprRef, ...]:
        return self.s, self.dt, self.pt, self.qt

    # -- edges ------------------------------------------------------------
    def edges(self, node: Node) -> list[Edge]:
        found = self._edges.get(node)
        if found is None:
            c, i = node
            found = [replace(e, source=node, accept=self.accept(c, i, e.egress) if e.outcome != DROP else z3.BoolVal(True))
                     for e in self.device_edges(c)]
            self._edges[node] = found
        return found

    def accept(self, c: str, i: str, o: str | None) -> z3.BoolRef:
        """HopAccepts on c from i to o, true where c refuses nothing or the hop has no egress."""
        if o is None or c not in self.filtering:
            return z3.BoolVal(True)
        key = (c, i, o)
        if key not in self._accept:
            k = self.k
            self._accept[key] = self.close(self.N.HopAccepts(k(c), z3.BoolVal(True), k(i), k(o), self.s, self.dt, self.pt, self.qt))
        return self._accept[key]

    def device_edges(self, c: str) -> list[Edge]:
        """What c does with a packet, whatever interface it came in by (Step
        does not read the ingress; HopAccepts does, in ``edges``)."""
        found = self._device.get(c)
        if found is not None:
            return found
        N, k, true = self.N, self.k, z3.BoolVal(True)
        C = k(c)
        entries = N.entries_of(c)
        out = []
        drops = [self.close(N.Step(C, true, C, *self.header, k(e), z3.IntVal(DROP), z3.BoolVal(False), C, C, true, C, self.s2))
                 for e in entries] or [self.close(z3.Not(N.Routed(C, self.dt)))]
        drop = z3.simplify(mk_or(drops))
        if not z3.is_false(drop):
            out.append(Edge((c, ""), None, DROP, None, None, drop, true))
        for e in entries:
            E = k(e)
            cases = [(FWD, t) for t in self.next_hops(e)] + [(DELIVER, None), (EXITS, None)]
            for o in self.egress_options(c, e):
                hout, O = z3.BoolVal(o is not None), (k(o) if o is not None else C)
                for outcome, target in cases:
                    C2, I2 = (k(target[0]), k(target[1])) if target else (C, C)
                    step = self.close(N.Step(C, true, C, *self.header, E, z3.IntVal(outcome), hout, O, C2, true, I2, self.s2))
                    if not z3.is_false(step):
                        out.append(Edge((c, ""), target, outcome, e, o, step, true))
        self._device[c] = out
        return out

    def egress_options(self, c: str, e: str) -> list[str | None]:
        """The egresses Step can give entry e of c (Egress, or the interface of
        a connected entry), and none."""
        N, k = self.N, self.k
        found = [o for o in N.egresses_of(c) if self.holds(z3.Or(N.Egress(k(e), k(c), k(o)), N.ConnEntry(k(c), k(e), k(o))))]
        return [*found, None]

    def next_hops(self, e: str) -> list[Node]:
        """(c', i') with NHDev(e, c') and NHIngress(e, i'): the interfaces owning
        the next hop are among those its address is attached to."""
        N, k, T = self.N, self.k, self.T
        devices = [c2 for c2 in self.chassis if self.holds(N.NHDev(k(e), k(c2)))]
        attached = {i2 for _, a in T.lookup("routeNextHop", {0: e}) for _, i2 in T.lookup("ipAttachedTo", {0: a})}
        ingresses = [i2 for i2 in sorted(attached, key=T.rank_of.__getitem__) if self.holds(N.NHIngress(k(e), k(i2)))]
        return [(c2, i2) for c2 in devices for i2 in ingresses]

    def interfaces(self, c: str, predicate: Callable[[z3.ExprRef], z3.BoolRef]) -> list[str]:
        """The L3 interfaces i of c with predicate(i)."""
        k = self.k
        return [i for i in self.T.members("L3Interface")
                if self.holds(self.N.DevL3(k(i), k(c))) and self.holds(predicate(k(i)))]

    def reachable(self, starts: Iterable[Node]) -> list[Node]:
        """The nodes the edges lead to from the starts."""
        nodes = list(dict.fromkeys(starts))
        queue = list(nodes)
        while queue:
            for edge in self.edges(queue.pop(0)):
                if edge.target is not None and edge.target not in nodes:
                    nodes.append(edge.target)
                    queue.append(edge.target)
        return nodes

    def entry_reason(self, c: str, dst: int | None = None) -> str:
        """Why c drops packets to ``dst`` (by default the class's destination)."""
        if dst is None and _concrete(self.dt) is _SYMBOLIC:
            return "no route, or a discard route"
        x = z3.BitVecVal(dst, 32) if dst is not None else self.dt
        found = [e for e in self.N.entries_of(c) if self.holds(self.N.LPM(self.k(c), x, self.k(e)))]
        if not found:
            return f"no FIB entry of {c} covers {ip_text(_concrete(x))}"
        return f"its route {found[0]} to {ip_text(_concrete(x))} is a discard route"


# ---------------------------------------------------------------------- #
# One fixpoint query
# ---------------------------------------------------------------------- #
@dataclass
class Monitor:
    """A path property as a flag: its value at the start node, raised by a hop
    (a formula over the packet before the hop)."""

    name: str
    start: Callable[[Node], z3.BoolRef]
    hop: Callable[[Edge], z3.BoolRef]


@dataclass
class Fact:
    """R_{c,i}(packet, flags), or L_{m,n} (a loop being followed) when ``origin`` is set."""

    node: Node
    src: int
    dst: int
    proto: int
    port: int
    flags: tuple[bool, ...] = ()
    origin: Node | None = None

    def text(self) -> str:
        c, i = self.node
        return f"{c}[{i}] {PROTO_TEXT.get(self.proto, self.proto)} {ip_text(self.src)}->{ip_text(self.dst)}:{self.port}"


@dataclass
class Cut:
    """Where the flow stops, with a packet that gets there (Spacer's derivation)."""

    kind: str  # refuse | drop | elsewhere | loop
    node: Node
    trace: list[Fact]
    edge: Edge | None = None
    reason: str = ""

    def text(self) -> str:
        c, i = self.node
        witness = " -> ".join(f.text() for f in self.trace)
        e = self.edge
        if self.kind == "refuse":
            return f"{c} refuses it ({i} -> {e.egress}, where it {OUTCOME_TEXT[e.outcome]} by {e.entry}); witness: {witness}"
        if self.kind == "drop":
            return f"{c} drops it ({self.reason}); witness: {witness}"
        if self.kind == "elsewhere":
            return f"{c} {OUTCOME_TEXT[e.outcome]} elsewhere (by {e.entry}); witness: {witness}"
        return f"no hop ends it: it goes round the cycle {self.reason} for ever; witness: {witness}"


@dataclass
class Answer:
    status: str  # derivable | underivable | unknown
    trace: list[Fact] = field(default_factory=list)
    invariant: dict[Node, z3.BoolRef] = field(default_factory=dict)
    reason: str = ""
    chc: str = ""


Goal = Callable[[Edge, Sequence[z3.BoolRef]], "z3.BoolRef | None"]


class Horn:
    """The Horn clauses of a flow graph from given start nodes; ``ask`` adds a
    goal and asks Spacer whether Ok is derivable."""

    def __init__(self, graph: FlowGraph, starts: Sequence[tuple[Node, z3.BoolRef]], monitors: Sequence[Monitor] = (),
                 accepting: bool = True, loops: bool = False, timeout_ms: int = 300_000) -> None:
        self.g = graph
        self.starts = list(starts)
        self.monitors = list(monitors)
        self.accepting = accepting
        self.loops = loops
        self.timeout_ms = timeout_ms
        self.nodes = graph.reachable(n for n, _ in self.starts)
        self.f = [z3.Bool(f"flag:{m.name}") for m in self.monitors]
        self.f2 = [z3.Bool(f"flag:{m.name}'") for m in self.monitors]
        self.state = [graph.s, graph.d, graph.p, graph.q, *self.f]
        self.next = [graph.s2, graph.d, graph.p, graph.q, *self.f2]
        self.sorts = [BV32, BV32, z3.IntSort(), z3.IntSort(), *[z3.BoolSort()] * len(self.monitors)]
        self.cycles = self._components()
        self.scc = self.cycles if loops else {}

    def edges(self, n: Node) -> list[Edge]:
        return self.g.edges(n)

    def label(self, e: Edge, accepted: bool = True) -> list[z3.BoolRef]:
        """The hop's constraints: Step, HopAccepts (when the rule asks for it
        and ``accepted``), the monitors' flags after the hop."""
        parts = [e.step]
        if self.accepting and accepted:
            parts.append(e.accept)
        parts += [g2 == z3.Or(f, m.hop(e)) for f, g2, m in zip(self.f, self.f2, self.monitors)]
        return parts

    def _components(self) -> dict[Node, set[Node]]:
        """The nodes on a cycle of the graph, each with its strongly connected component."""
        succ = {n: {e.target for e in self.edges(n) if e.target is not None} for n in self.nodes}

        def reach(n: Node) -> set[Node]:
            seen, queue = set(), [n]
            while queue:
                for m in succ.get(queue.pop(), ()):
                    if m not in seen:
                        seen.add(m)
                        queue.append(m)
            return seen

        forward = {n: reach(n) for n in self.nodes}
        return {n: {m for m in forward[n] if n in forward[m]} for n in self.nodes if n in forward[n]}

    # ------------------------------------------------------------------ #
    def _program(self):
        fp = z3.Fixedpoint()
        fp.set(engine="spacer")
        fp.set(*SPACER_OPTIONS)
        fp.set("timeout", self.timeout_ms)
        rel = {n: z3.Function(f"R[{n[0]},{n[1]}]", *self.sorts, z3.BoolSort()) for n in self.nodes}
        lrel = {(m, n): z3.Function(f"L[{m[0]},{m[1]}][{n[0]},{n[1]}]", *self.sorts, z3.BoolSort())
                for m, comp in self.scc.items() for n in comp}
        ok = z3.Function("Ok", z3.BoolSort())
        for r in [*rel.values(), *lrel.values(), ok]:
            fp.register_relation(r)
        fp.declare_var(*self.state, self.g.s2, *self.f2)
        for n, init in self.starts:
            fp.rule(rel[n](*self.state), [init, self.g.packet_class, *[f == m.start(n) for f, m in zip(self.f, self.monitors)]])
        for n in self.nodes:
            for e in self.edges(n):
                if e.target is None:
                    continue
                body = self.label(e)
                fp.rule(rel[e.target](*self.next), [rel[n](*self.state), *body])
                if n in self.scc and e.target in self.scc[n]:
                    fp.rule(lrel[n, e.target](*self.next), [rel[n](*self.state), *body])
                for m, comp in self.scc.items():
                    if n in comp and e.target in comp:
                        fp.rule(lrel[m, e.target](*self.next), [lrel[m, n](*self.state), *body])
        return fp, rel, lrel, ok

    def ask(self, bodies: Callable[[dict, dict], list[list[z3.BoolRef]]]) -> Answer:
        """Is Ok derivable, Ok ← each body (over the relations R and L)?"""
        fp, rel, lrel, ok = self._program()
        for body in bodies(rel, lrel):
            fp.rule(ok(), body)
        result = fp.query(ok())
        answer = Answer("unknown", chc=fp.to_string([ok()]))
        if result == z3.sat:
            answer.status = "derivable"
            answer.trace = self._trace(fp.get_answer(), rel, lrel)
        elif result == z3.unsat:
            answer.status = "underivable"
            answer.invariant = self._invariant(fp.get_answer(), rel)
        else:
            answer.reason = fp.reason_unknown()
        return answer

    def goal(self, goal: Goal) -> Answer:
        """Ok ← a packet some edge ends as ``goal`` says (over the packet and
        the flags after the hop); with ``loops``, also ← a packet going round a
        cycle."""
        return self.ask(lambda rel, lrel: self._goal_bodies(goal, rel, lrel))

    def _goal_bodies(self, goal: Goal, rel, lrel) -> list[list[z3.BoolRef]]:
        out = []
        for n in self.nodes:
            for e in self.edges(n):
                g = goal(e, self.f2)
                if g is not None and not z3.is_false(z3.simplify(g)):
                    out.append([rel[n](*self.state), *self.label(e), g])
        out += [[lrel[m, m](*self.state)] for m in self.scc]
        return out

    def end(self, trace: list[Fact], goal: Goal) -> tuple[Edge | None, str]:
        """The edge by which the last packet of a derivation reaches the goal."""
        if not trace:
            return None, ""
        last = trace[-1]
        if last.origin is not None:
            return None, f"it is back at {last.node[0]}[{last.node[1]}] and goes round for ever"
        values = [z3.BitVecVal(last.src, 32), z3.BitVecVal(last.dst, 32), z3.IntVal(last.proto), z3.IntVal(last.port),
                  *[z3.BoolVal(b) for b in last.flags]]
        for e in self.edges(last.node):
            g = goal(e, self.f2)
            if g is None:
                continue
            formula = z3.substitute(mk_and([*self.label(e), g]), *zip(self.state, values))
            if _sat(formula):
                return e, f"{e.device} {OUTCOME_TEXT[e.outcome]}" + (f" by {e.entry}" if e.entry else "")
        return None, ""

    # ------------------------------------------------------------------ #
    def _trace(self, proof: z3.ExprRef, rel: dict, lrel: dict) -> list[Fact]:
        """The facts R and L of Spacer's derivation of Ok, in order."""
        by_name = {r.name(): (n, None) for n, r in rel.items()}
        by_name.update({r.name(): (n, m) for (m, n), r in lrel.items()})
        out: list[Fact] = []
        seen: set[int] = set()

        def walk(p: z3.ExprRef) -> None:
            if p.get_id() in seen or not z3.is_app(p):
                return
            seen.add(p.get_id())
            kids = p.children()
            if p.decl().kind() == z3.Z3_OP_PR_HYPER_RESOLVE:
                for kid in kids[:-1]:
                    walk(kid)
                fact = kids[-1]
                hit = by_name.get(fact.decl().name()) if z3.is_app(fact) else None
                if hit is not None:
                    args = fact.children()
                    if all(z3.is_bv_value(a) or z3.is_int_value(a) or z3.is_true(a) or z3.is_false(a) for a in args):
                        out.append(Fact(hit[0], args[0].as_long(), args[1].as_long(), args[2].as_long(), args[3].as_long(),
                                        tuple(z3.is_true(a) for a in args[4:]), hit[1]))
            else:
                for kid in kids:
                    walk(kid)

        walk(proof)
        return out

    def _invariant(self, answer: z3.ExprRef, rel: dict) -> dict[Node, z3.BoolRef]:
        """Spacer's inductive invariant, one formula over the state per node (a
        node it does not mention is unconstrained)."""
        by_name = {r.name(): n for n, r in rel.items()}
        inv = {n: z3.BoolVal(True) for n in rel}
        for part in (answer.children() if z3.is_and(answer) else [answer]):
            body = part.body() if z3.is_quantifier(part) else part
            if z3.is_eq(body):
                lhs, rhs = body.arg(0), body.arg(1)
            elif z3.is_not(body):
                lhs, rhs = body.arg(0), z3.BoolVal(False)
            else:
                lhs, rhs = body, z3.BoolVal(True)
            node = by_name.get(lhs.decl().name()) if z3.is_app(lhs) else None
            if node is None:
                continue
            if z3.is_quantifier(part):
                slots = [self.state[0]] * part.num_vars()
                for pos, arg in enumerate(lhs.children()):
                    if z3.is_var(arg):
                        slots[z3.get_var_index(arg)] = self.state[pos]
                rhs = z3.substitute_vars(rhs, *slots)
            inv[node] = rhs
        return inv

    # ------------------------------------------------------------------ #
    def cut(self, answer: Answer, goal: Goal, focus: z3.BoolRef | None = None) -> list[Cut]:
        """Where the flow stops when Ok is underivable. The invariant proposes
        the hops by which a packet would leave it -- dropped, refused (a hop
        may refuse some packets and pass others), or ended elsewhere than the
        goal -- and Spacer confirms each with a packet that gets there (the
        invariant may hold more than the reachable packets).
        When none stops anywhere, every packet goes round a cycle.

        ``focus`` (over d, p, q, which no hop changes) keeps the packets the
        goal is about, e.g. those to the subnet a rule wants them delivered to:
        the others stop elsewhere without saying why the goal fails."""
        inv = answer.invariant
        focus = z3.BoolVal(True) if focus is None else focus
        candidates: list[tuple[str, Node, Edge, Callable]] = []
        for n in self.nodes:
            if not _sat(z3.And(inv[n], focus)):
                continue
            for e in self.edges(n):
                here = z3.And(inv[n], e.step, focus)
                if not _sat(here):
                    continue
                if e.outcome == DROP:
                    candidates.append(("drop", n, e, lambda e=e: [e.step]))
                    continue
                # A hop can refuse some packets and pass the others on.
                if self.accepting and _sat(z3.And(here, z3.Not(e.accept))):
                    candidates.append(("refuse", n, e, lambda e=e: [e.step, z3.Not(e.accept)]))
                if e.target is None and (not self.accepting or _sat(z3.And(here, e.accept))):
                    g = goal(e, self.f2)
                    candidates.append(("elsewhere", n, e,
                                       lambda e=e, g=g: [*self.label(e), z3.Not(g) if g is not None else z3.BoolVal(True)]))
        out = []
        for kind, n, e, body in candidates:
            found = self.ask(lambda rel, lrel, n=n, body=body: [[rel[n](*self.state), focus, *body()]])
            if found.status == "derivable":
                reason = self.g.entry_reason(n[0], found.trace[-1].dst if found.trace else None) if kind == "drop" else ""
                out.append(Cut(kind, n, found.trace, e, reason))
        if out:
            return out
        on_cycle = [n for n in self.nodes if n in self.cycles and _sat(z3.And(inv[n], focus))]
        if on_cycle:
            found = self.ask(lambda rel, lrel: [[rel[on_cycle[0]](*self.state), focus]])
            cycle = ", ".join(f"{c}[{i}]" for c, i in on_cycle)
            out.append(Cut("loop", on_cycle[0], found.trace, None, cycle))
        return out
