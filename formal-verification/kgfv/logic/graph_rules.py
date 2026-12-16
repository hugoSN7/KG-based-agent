"""The rules whose formulas follow forwarding paths, translated to the forwarding
graph (``fixpoint.py``): each clause becomes least-fixpoint queries, without
the unrolling bound K, deciding the same formula as the path encoding of
``kgfv/rules``.

| Rule | Path encoding | Graph translation |
|---|---|---|
| DHCP_DNS_UNREACHABLE | ∃ path, K steps | reachability: Ok derivable for each (pool, subnet, DNS) |
| HLD_P1_DMZ_ISOLATED_FROM_USERS | ¬∃ accepted path | isolation: Ok underivable for each (DMZ, population) |
| HLD_USF_INTERNET_GATEWAY | ¬∃ path not leaving by an external next hop (a loop is K steps without end) | ¬∃ packet dropped, delivered, sent out elsewhere, or going round a cycle (``Horn(loops=True)``) |
| HLD_DZF_USER_TO_DMZ_BOTH_FW | ∃ / ¬∃ paths with a property of their steps (crossed devices, hops without policy, a refusing hop) | the property as a monitor flag carried along the graph |
| DP_FORWARDING_LOOP | ¬∃ chain of K forwarding steps (pigeonhole) | ¬∃ cycle: P_{c₀,c}(x) ← P_{c₀,c'}(x) ∧ Fwd(c', x, c), Ok ← P_{c₀,c₀}(x) |

The topology rules (DP_SINGLE_FAILURE, DP_VLAN_DISCONTINUITY) already decide
connectivity on the cable graph -- iterated squaring for reachability, a cut
(a closed set of devices) for its negation -- with no packet: they are not
translated. The other rules have no path in them.

    python -m kgfv.logic.graph_rules KG_DIR [KG_DIR ...] [--only RULE,...]

decides each translated rule both ways and compares the verdicts.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import z3

from ..catalog import FOL_RULE_IDS, HLD_RULE_IDS
from .datatypes import ip_text, prefix_text
from .dsl import RULES
from .fixpoint import DELIVER, DROP, EXITS, SPACER_OPTIONS, Cut, Edge, Fact, FlowGraph, Horn, Monitor, _sat
from .network import Network
from .theory import BV32

UDP, DNS_PORT = 17, 53
TRUE = z3.BoolVal(True)


# ---------------------------------------------------------------------- #
# Results
# ---------------------------------------------------------------------- #
@dataclass
class GraphWitness:
    values: dict[str, Any]
    message: str
    trace: list[Fact] = field(default_factory=list)
    cut: list[Cut] = field(default_factory=list)
    end: str = ""


@dataclass
class GraphOutcome:
    clause: str
    over: tuple[str, ...]
    status: str = "pass"  # pass | violated | error
    witnesses: list[GraphWitness] = field(default_factory=list)
    evidence: list[GraphWitness] = field(default_factory=list)  # tuples an ∃ clause holds for, with their path
    error: str = ""

    @property
    def keys(self) -> set[tuple]:
        """The violating tuples (for a cycle: the devices on it)."""
        return {key for w in self.witnesses
                for key in ([(c,) for c in w.values["cycle"]] if "cycle" in w.values else [tuple(w.values[n] for n in self.over)])}

    def violate(self, values: dict[str, Any], message: str, **kw) -> None:
        self.status = "violated" if self.status != "error" else "error"
        self.witnesses.append(GraphWitness(values, message, **kw))

    def fail(self, reason: str) -> None:
        self.status = "error"
        self.error = reason


@dataclass
class GraphRecord:
    rule_id: str
    status: str
    applicable: bool = True
    reason: str = ""
    outcomes: list[GraphOutcome] = field(default_factory=list)
    seconds: float = 0.0


class Context:
    """What the translations share on one KG: the network, the prover, the
    graphs of the packet classes."""

    def __init__(self, run, timeout_ms: int = 300_000, explain: bool = True) -> None:
        self.run, self.N, self.P, self.T = run, run.network, run.prover, run.theory
        self.timeout_ms, self.explain = timeout_ms, explain
        self._graphs: dict[tuple, FlowGraph] = {}

    def graph(self, dst: int | None = None, proto: int | None = None, port: int | None = None) -> FlowGraph:
        key = (dst, proto, port)
        if key not in self._graphs:
            self._graphs[key] = FlowGraph(self.N, self.P, dst, proto, port)
        return self._graphs[key]

    def k(self, name: str) -> z3.ExprRef:
        return self.T.const[name]

    def role(self, name: str) -> str:
        return self.N.bound_roles[name]

    def horn(self, graph: FlowGraph, starts, monitors=(), **kw) -> Horn:
        return Horn(graph, starts, monitors, timeout_ms=self.timeout_ms, **kw)

    def tuples(self, specs: list[tuple[str, str]], condition: Callable[..., z3.BoolRef]) -> list[tuple]:
        """The tuples of the given classes (or values) satisfying ``condition``, decided by Z3 against Δ."""
        N, P = self.N, self.P
        xs = [N.fresh(name, kind) for name, kind in specs]
        query = z3.And(*N._guard(specs, xs), condition(*xs))
        found, blocks = [], []
        while True:
            result = P.check(query, *blocks)
            if result == z3.unknown:
                raise TimeoutError(P.reason)
            if result == z3.unsat:
                return sorted(found, key=repr)
            values = [P.model.eval(x, model_completion=True) for x in xs]
            found.append(tuple(v.as_long() if z3.is_bv_value(v) or z3.is_int_value(v) else str(v) for v in values))
            blocks.append(z3.Or(*[x != v for x, v in zip(xs, values)]))

    def net(self, subnet: str) -> str:
        return next((prefix_text(a[1], a[2]) for a in self.T.lookup("subnetPrefix", {0: subnet})), subnet)


GRAPH_RULES: dict[str, Callable[[Context], list[GraphOutcome]]] = {}


def graph_rule(rule_id: str) -> Callable:
    def register(fn: Callable) -> Callable:
        GRAPH_RULES[rule_id] = fn
        return fn

    return register


def _path(trace: list[Fact]) -> str:
    return " -> ".join(f.text() for f in trace)


def _decide(out: GraphOutcome, horn: Horn, goal, values: dict, *, explain: bool, violated_if: str, message: Callable[..., str],
            focus: z3.BoolRef | None = None) -> None:
    """Ask the goal; ``violated_if`` is the answer that violates the clause
    (derivable for a ¬∃ clause, underivable for an ∃ clause). When Ok is
    underivable and ``explain`` is set, the cut is of the packets ``focus``
    keeps (``Horn.cut``): more Spacer queries, as the path encoding's unsat
    cores are."""
    answer = horn.goal(goal)
    if answer.status == "unknown":
        out.fail(f"Spacer gave up: {answer.reason}")
        return
    if answer.status == "derivable":
        _, end = horn.end(answer.trace, goal)
        witness = GraphWitness(values, "", answer.trace, end=end)
    else:
        witness = GraphWitness(values, "", cut=horn.cut(answer, goal, focus) if explain else [])
    witness.message = message(witness)
    if answer.status == violated_if:
        out.violate(values, witness.message, trace=witness.trace, cut=witness.cut, end=witness.end)
    else:
        out.evidence.append(witness)


def _cut_text(w: GraphWitness, nothing: str) -> str:
    return " | ".join(c.text() for c in w.cut) or nothing


# ---------------------------------------------------------------------- #
# The translations
# ---------------------------------------------------------------------- #
@graph_rule("DHCP_DNS_UNREACHABLE")
def dhcp_dns(ctx: Context) -> list[GraphOutcome]:
    """∀ pool, s, x. guard → Ok derivable, from the pool's gateway in s with a
    host of s as source, Ok ← delivered or sent out, every hop accepting."""
    N, T, k = ctx.N, ctx.T, ctx.k
    out = GraphOutcome("dns-reached", ("pool", "s", "x"))
    tuples = ctx.tuples([("pool", "DHCPPool"), ("s", "Subnet"), ("x", ":bv")], lambda pool, s, x: z3.And(
        N.sym("managesSubnet")(pool, s), N.sym("dhcp_dns_server_ipv4")(pool, x), N.HasPrefix(s), z3.Not(N.InSubnet(x, s))))
    for pool, s, x in tuples:
        g = ctx.graph(x, UDP, DNS_PORT)
        hosts = g.close(N.HostIn(g.s, k(s)))
        starts = []
        for _, gw in T.lookup("assignsDefaultGateway", {0: pool}):
            if not g.holds(N.some("hasIpValue_ipv4", (k(gw), None), lambda y: N.InSubnet(y, k(s)))):
                continue
            for _, i in T.lookup("ipAttachedTo", {0: gw}):
                starts += [((c, i), hosts) for c in g.chassis if g.holds(z3.And(N.Owner(k(gw), k(i)), N.DevL3(k(i), k(c))))]
        head = f"DNS {ip_text(x)}, handed out by DHCP pool {pool} to {ctx.net(s)}"

        def message(w: GraphWitness, head=head, starts=starts) -> str:
            if w.trace:
                return f"{head}, is reached on udp/53: {_path(w.trace)}, and {w.end}."
            if not starts:
                return (f"{head}, is not reached on udp/53: no default gateway of the pool is located in the subnet "
                        "(assignsDefaultGateway names no L3Address with an IPv4 value in it, attached to an L3 interface of a chassis).")
            return f"{head}, is not reached on udp/53: " + _cut_text(w, "no packet leaves the gateway") + "."

        goal = lambda e, f: TRUE if e.outcome in (DELIVER, EXITS) else None  # noqa: E731
        _decide(out, ctx.horn(g, starts), goal, {"pool": pool, "s": s, "x": x}, explain=ctx.explain, violated_if="underivable", message=message)
    return [out]


@graph_rule("HLD_P1_DMZ_ISOLATED_FROM_USERS")
def dmz_isolated(ctx: Context) -> list[GraphOutcome]:
    """¬∃ d, u. Dmz(d) ∧ Pop(u) ∧ Ok derivable, from the DMZ firewall's
    interface in d with a host of d as source, Ok ← delivered to a host of u,
    every hop accepting."""
    N, k = ctx.N, ctx.k
    dzf = ctx.role("dzf")
    g = ctx.graph()
    out = GraphOutcome("no-accepted-dmz-to-user", ("d", "u"))
    for d, u in ctx.tuples([("d", "Subnet"), ("u", "Subnet")], lambda d, u: z3.And(N.Dmz(d), N.Pop(u))):
        hosts = g.close(N.HostIn(g.s, k(d)))
        starts = [((dzf, i), hosts) for i in g.interfaces(dzf, lambda i: N.Svi(i, k(dzf), k(d)))]
        to_u = g.close(N.HostIn(g.d, k(u)))
        goal = lambda e, f, to_u=to_u: to_u if e.outcome == DELIVER else None  # noqa: E731
        flow = f"{ctx.net(d)}->{ctx.net(u)}"

        def message(w: GraphWitness, flow=flow) -> str:
            if w.trace:
                return f"A new connection {flow} is accepted end to end: {_path(w.trace)}, and {w.end}."
            return f"{flow} is isolated: " + _cut_text(w, "no packet leaves the DMZ") + "."

        _decide(out, ctx.horn(g, starts), goal, {"d": d, "u": u}, explain=ctx.explain, violated_if="derivable", message=message, focus=to_u)
    return [out]


@graph_rule("HLD_USF_INTERNET_GATEWAY")
def internet_gateway(ctx: Context) -> list[GraphOutcome]:
    """¬∃ s. Pop(s) ∧ Ok derivable, from the User Services firewall's
    interface in s with a host of s as source and an internet destination,
    Ok ← dropped, delivered, sent out by a next hop that is not external, or
    going round a cycle (no firewall verdict: routing only)."""
    N, k = ctx.N, ctx.k
    usf = ctx.role("usf")
    g = ctx.graph()
    external: dict[str, bool] = {}

    def exits_externally(e: Edge) -> bool:
        if e.entry not in external:
            external[e.entry] = g.holds(N.some("routeNextHop", (k(e.entry), None), lambda a: N.ExtNH(a)))
        return external[e.entry]

    def goal(e: Edge, f) -> z3.BoolRef | None:
        if e.outcome in (DROP, DELIVER) or (e.outcome == EXITS and not exits_externally(e)):
            return TRUE
        return None

    out = GraphOutcome("exits-to-internet", ("s",))
    for (s,) in ctx.tuples([("s", "Subnet")], lambda s: N.Pop(s)):
        init = g.close(z3.And(N.HostIn(g.s, k(s)), N.internet_space(g.d)))
        starts = [((usf, i), init) for i in g.interfaces(usf, lambda i: N.Svi(i, k(usf), k(s)))]

        def message(w: GraphWitness, s=s) -> str:
            if w.trace:
                return f"Traffic from {ctx.net(s)} towards the internet does not leave through an external next hop: {_path(w.trace)}, and {w.end}."
            return f"Every packet from {ctx.net(s)} towards the internet leaves through an external next hop."

        _decide(out, ctx.horn(g, starts, accepting=False, loops=True), goal, {"s": s}, explain=ctx.explain, violated_if="derivable", message=message)
    return [out]


@graph_rule("HLD_DZF_USER_TO_DMZ_BOTH_FW")
def user_to_dmz(ctx: Context) -> list[GraphOutcome]:
    """User-to-DMZ packets start at the User Services firewall's interface in
    the population u, from a host of u, and the goal is a delivery to a host of
    the DMZ d (no firewall verdict: the clauses judge the policies on the way).

    * delivered: Ok derivable;
    * crosses-both-firewalls: ¬Ok with the flag "has met the DMZ firewall" down;
    * policy-on-each-firewall: ¬Ok with the flag "a hop through f crosses zones no policy governs" up;
    * dmz-firewall-refuses: when Ok with "a hop through f is governed" up, Ok
      with "a hop through f is governed by a policy refusing the packet it sees" up."""
    N, T, k = ctx.N, ctx.T, ctx.k
    usf, dzf = ctx.role("usf"), ctx.role("dzf")
    g = ctx.graph()
    pairs = ctx.tuples([("u", "Subnet"), ("d", "Subnet")], lambda u, d: z3.And(N.Pop(u), N.Dmz(d)))

    def starts(u: str):
        hosts = g.close(N.HostIn(g.s, k(u)))
        return [((usf, i), hosts) for i in g.interfaces(usf, lambda i: N.Svi(i, k(usf), k(u)))]

    def delivered(d: str, flag: Callable[[list], z3.BoolRef] = lambda f: TRUE):
        to_d = g.close(N.HostIn(g.d, k(d)))
        return lambda e, f: z3.And(to_d, flag(f)) if e.outcome == DELIVER else None

    def zones(o: str) -> list[z3.ExprRef]:
        return [k(z2) for _, z2 in T.lookup("interfacePartOfZone", {0: o})]

    def governed(e: Edge, extra=lambda z1, z2: TRUE) -> z3.BoolRef:
        """A policy of e's device governs the zones the hop crosses (and ``extra``)."""
        C, I = k(e.device), k(e.source[1])
        return z3.Or(*[N.exists([("z1", "SecurityZone")], lambda z1, z2=z2: z3.And(
            N.ZoneIn(C, TRUE, I, z1), N.HasPolicy(z1, z2), extra(z1, z2))) for z2 in zones(e.egress)])

    def hop_at(f: str, e: Edge) -> bool:
        return e.device == f and e.outcome != DROP and e.egress is not None

    flows = {(u, d): f"{ctx.net(u)}->{ctx.net(d)}" for u, d in pairs}

    delivered_out = GraphOutcome("delivered", ("u", "d"))
    for u, d in pairs:
        _decide(delivered_out, ctx.horn(g, starts(u), accepting=False), delivered(d), {"u": u, "d": d}, explain=ctx.explain, violated_if="underivable",
                focus=g.close(N.HostIn(g.d, k(d))),
                message=lambda w, u=u, d=d: (f"User traffic {flows[u, d]} is delivered: {_path(w.trace)}, and {w.end}." if w.trace else
                                             f"No user traffic {flows[u, d]} is delivered to the DMZ subnet: " + _cut_text(w, "nothing leaves") + "."))

    met = Monitor("met-dzf", lambda n: z3.BoolVal(n[0] == dzf), lambda e: z3.BoolVal(e.target is not None and e.target[0] == dzf))
    both_out = GraphOutcome("crosses-both-firewalls", ("u", "d"))
    for u, d in pairs:
        _decide(both_out, ctx.horn(g, starts(u), [met], accepting=False), delivered(d, lambda f: z3.Not(f[0])), {"u": u, "d": d},
                explain=ctx.explain, violated_if="derivable",
                message=lambda w, u=u, d=d: (f"{flows[u, d]} does not traverse both firewalls: {_path(w.trace)}, and {w.end}." if w.trace
                                             else f"{flows[u, d]} always traverses both firewalls."))

    policy_out = GraphOutcome("policy-on-each-firewall", ("f", "u", "d"))
    for f in sorted({usf, dzf}):
        no_policy = Monitor(f"no-policy@{f}", lambda n: z3.BoolVal(False),
                            lambda e, f=f: z3.BoolVal(hop_at(f, e) and not g.holds(governed(e))))
        for u, d in pairs:
            _decide(policy_out, ctx.horn(g, starts(u), [no_policy], accepting=False), delivered(d, lambda fl: fl[0]),
                    {"f": f, "u": u, "d": d}, explain=ctx.explain, violated_if="derivable",
                    message=lambda w, f=f, u=u, d=d: (f"{f} has no policy for the zones that user-to-DMZ traffic {flows[u, d]} crosses: "
                                                      f"{_path(w.trace)}, and {w.end}." if w.trace else f"{f} governs {flows[u, d]}."))

    refuses_out = GraphOutcome("dmz-firewall-refuses", ("f", "u", "d"))
    governs = Monitor(f"governed@{dzf}", lambda n: z3.BoolVal(False), lambda e: z3.BoolVal(hop_at(dzf, e) and g.holds(governed(e))))
    refusing = Monitor(f"refusing@{dzf}", lambda n: z3.BoolVal(False), lambda e: g.close(governed(e, lambda z1, z2: z3.Not(
        N.PairAccepts(z1, z2, g.s, g.dt, g.pt, g.qt)))) if hop_at(dzf, e) else z3.BoolVal(False))
    for u, d in pairs:
        when = ctx.horn(g, starts(u), [governs], accepting=False).goal(delivered(d, lambda fl: fl[0]))  # the clause's ``when``
        if when.status == "unknown":
            refuses_out.fail(f"Spacer gave up: {when.reason}")
            continue
        if when.status == "underivable":
            continue  # no governed hop on a delivered path: the clause does not apply to (u, d)
        _decide(refuses_out, ctx.horn(g, starts(u), [refusing], accepting=False), delivered(d, lambda fl: fl[0]),
                {"f": dzf, "u": u, "d": d}, explain=ctx.explain, violated_if="underivable", focus=g.close(N.HostIn(g.d, k(d))),
                message=lambda w, u=u, d=d: (f"{dzf} refuses part of {flows[u, d]}: {_path(w.trace)}, and {w.end}." if w.trace else
                                             f"{dzf} only relays user-to-DMZ traffic {flows[u, d]}: its policy refuses no packet it sees "
                                             "(no refusing hop is derivable), so the DMZ/Internet firewall does not control the flow."))
    return [delivered_out, both_out, policy_out, refuses_out]


@graph_rule("DP_FORWARDING_LOOP")
def forwarding_loop(ctx: Context) -> list[GraphOutcome]:
    """¬∃ c₀, x. P_{c₀,c₀}(x), the least relation with P_{c₀,c}(x) ← Fwd(c₀, x, c)
    and P_{c₀,c}(x) ← P_{c₀,c'}(x) ∧ Fwd(c', x, c), on the device graph whose
    edge c → c' by route r is labelled LPM(c, x, r) (r not a discard, its next
    hop on c'). Asked for each device on a cycle of that graph."""
    N, k = ctx.N, ctx.k
    g = ctx.graph()
    x = g.d
    chassis = g.chassis
    edges: dict[str, list[tuple[str, str, z3.BoolRef]]] = {c: [] for c in chassis}
    for c in chassis:
        for r in N.entries_of(c):
            if not g.holds(N.member("Route", k(r))) or g.holds(N.Discard(k(r))):
                continue
            targets = [c2 for c2 in chassis if g.holds(N.NHDev(k(r), k(c2)))]
            if targets:
                label = g.close(N.LPM(k(c), x, k(r)))
                if not z3.is_false(label):
                    edges[c] += [(c2, r, label) for c2 in targets]

    def reach(c: str) -> set[str]:
        seen, queue = set(), [c]
        while queue:
            for c2, _, _ in edges[queue.pop()]:
                if c2 not in seen:
                    seen.add(c2)
                    queue.append(c2)
        return seen

    forward = {c: reach(c) for c in chassis}
    out = GraphOutcome("no-cycle", ("c",))
    on_reported: set[str] = set()  # a device of a cycle already reported is not asked again
    for c0 in [c for c in chassis if c in forward[c]]:
        if c0 in on_reported:
            continue
        comp = {c for c in forward[c0] if c0 in forward[c]}
        fp = z3.Fixedpoint()
        fp.set(engine="spacer")
        fp.set(*SPACER_OPTIONS)
        fp.set("timeout", ctx.timeout_ms)
        P = {c: z3.Function(f"P[{c0}->{c}]", BV32, z3.BoolSort()) for c in comp}
        ok = z3.Function("Ok", z3.BoolSort())
        for rel in [*P.values(), ok]:
            fp.register_relation(rel)
        fp.declare_var(x)
        for c2, _, label in edges[c0]:
            if c2 in comp:
                fp.rule(P[c2](x), label)
        for c in comp:
            for c2, _, label in edges[c]:
                if c2 in comp:
                    fp.rule(P[c2](x), [P[c](x), label])
        fp.rule(ok(), P[c0](x))
        result = fp.query(ok())
        if result == z3.unknown:
            out.fail(f"Spacer gave up: {fp.reason_unknown()}")
            continue
        if result == z3.unsat:
            continue
        by_name = {rel.name(): c for c, rel in P.items()}
        facts: list[tuple[str, int]] = []
        _facts(fp.get_answer(), by_name, facts)
        dst = facts[-1][1] if facts else 0
        cycle = [c0] + [c for c, _ in facts]
        routes = []
        for a, b in zip(cycle, cycle[1:]):
            routes += [r for c2, r, label in edges[a]
                       if c2 == b and _sat(z3.substitute(label, (x, z3.BitVecVal(dst, 32))))][:1]
        on_reported.update(cycle)
        out.violate({"c": c0, "cycle": cycle[:-1], "x": dst}, f"Packets to {ip_text(dst)} loop between {' -> '.join(cycle)} without ever being delivered. "
                               f"Caused by KG routes: {', '.join(routes)}.")
    return [out]


def _facts(proof: z3.ExprRef, by_name: dict[str, str], out: list[tuple[str, int]], seen: set | None = None) -> None:
    """The facts P_{c₀,c}(x) of a derivation, in order."""
    seen = set() if seen is None else seen
    if proof.get_id() in seen or not z3.is_app(proof):
        return
    seen.add(proof.get_id())
    kids = proof.children()
    if proof.decl().kind() == z3.Z3_OP_PR_HYPER_RESOLVE:
        for kid in kids[:-1]:
            _facts(kid, by_name, out, seen)
        fact = kids[-1]
        if z3.is_app(fact) and fact.decl().name() in by_name and fact.num_args() == 1 and z3.is_bv_value(fact.arg(0)):
            out.append((by_name[fact.decl().name()], fact.arg(0).as_long()))
    else:
        for kid in kids:
            _facts(kid, by_name, out, seen)


# ---------------------------------------------------------------------- #
# Deciding a rule, comparing with the path encoding
# ---------------------------------------------------------------------- #
def applicable(run, rule_id: str) -> tuple[bool, str]:
    """The preconditions ``run._run_rule`` checks."""
    if rule_id in HLD_RULE_IDS and not run.preconditions["firewall"]:
        return False, "no firewall"
    missing = [req for req in RULES[rule_id].requires if not run.preconditions.get(req)]
    return (False, f"missing {', '.join(missing)}") if missing else (True, "")


def decide(run, rule_id: str, timeout_ms: int = 300_000, explain: bool = True) -> GraphRecord:
    clock = time.perf_counter()
    ok, reason = applicable(run, rule_id)
    if not ok:
        return GraphRecord(rule_id, "info", False, reason)
    record = GraphRecord(rule_id, "pass")
    try:
        record.outcomes = GRAPH_RULES[rule_id](Context(run, timeout_ms, explain))
    except TimeoutError as exc:
        record.outcomes = [GraphOutcome("?", (), "error", error=str(exc))]
    statuses = {o.status for o in record.outcomes}
    record.status = "error" if "error" in statuses else "fail" if "violated" in statuses else "pass"
    record.seconds = round(time.perf_counter() - clock, 3)
    return record


def path_keys(run, record, steps: int) -> dict[str, set[tuple]]:
    """The violating tuples of each clause of the path encoding (for
    DP_FORWARDING_LOOP: the devices on a cycle)."""
    out = {}
    for o in record.outcomes:
        if record.rule_id == "DP_FORWARDING_LOOP":
            from ..rules.forwarding import _cycle

            out[o.clause.name] = {(c,) for w in o.witnesses for c in _cycle(w, steps)[0]}
        else:
            names = [n for n, _ in o.clause.over]
            out[o.clause.name] = {tuple(w.values[n] for n in names) for w in o.witnesses}
    return out


@dataclass
class RuleComparison:
    rule_id: str
    path_status: str
    path_seconds: float
    path_keys: dict[str, set[tuple]]
    graph: GraphRecord
    path_messages: list[str] = field(default_factory=list)

    @property
    def graph_keys(self) -> dict[str, set[tuple]]:
        return {o.clause: o.keys for o in self.graph.outcomes}

    @property
    def agree(self) -> bool:
        if self.path_status != self.graph.status:
            return False
        names = set(self.path_keys) | set(self.graph_keys)
        return all(self.path_keys.get(n, set()) == self.graph_keys.get(n, set()) for n in names)


def _cold(network: Network) -> None:
    """Forget what an earlier decision cached, so that each encoding is timed alone."""
    network._memo.clear()
    network._entries.clear()
    network._egresses.clear()
    network._paths.clear()
    network._firewalls = None
    network._filtering = None


def compare(kg_dir: Path, rules: set[str] | None = None, timeout_ms: int = 300_000, explain: bool = True) -> dict[str, RuleComparison]:
    """Decide the translated rules on a KG with both encodings (the path
    encoding without unsat cores; the graph one with its cuts when ``explain``)."""
    from ..model import ValidationResult
    from .run import _run_rule, verify_kg

    importlib.import_module("kgfv.rules")
    result = ValidationResult()
    run = verify_kg(kg_dir, result, only=set(), explain=False, timeout_ms=timeout_ms)
    if not run.consistent:
        raise RuntimeError(f"{kg_dir}: the theory of the KG is inconsistent")
    out = {}
    for rule_id in [r for r in FOL_RULE_IDS if r in GRAPH_RULES and (rules is None or r in rules)]:
        _cold(run.network)
        path = _run_rule(run, RULES[rule_id], result)
        steps = run.network.forwarders + 1
        _cold(run.network)
        run.prover.reset()
        graph = decide(run, rule_id, timeout_ms, explain)
        out[rule_id] = RuleComparison(rule_id, path.status if path.applicable else "info", path.seconds,
                                      path_keys(run, path, steps), graph, [f["message"] for f in path.findings])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Decide the flow rules along unrolled paths and as fixpoints on the forwarding graph.")
    parser.add_argument("kg_dirs", nargs="+", type=Path)
    parser.add_argument("--only", help="comma-separated rule IDs (default: every translated rule)")
    parser.add_argument("--timeout", type=float, default=300, help="seconds per query")
    parser.add_argument("--quiet", action="store_true", help="one line per rule")
    parser.add_argument("--no-explain", action="store_true", help="no cut when a goal is underivable (to compare times)")
    parser.add_argument("--why", action="store_true", help="also say why each clause holds (its derivation or cut)")
    args = parser.parse_args(argv)
    rules = set(args.only.split(",")) if args.only else None
    disagreements = 0
    for kg_dir in args.kg_dirs:
        print(kg_dir)
        for rule_id, cmp in compare(kg_dir, rules, int(args.timeout * 1000), not args.no_explain).items():
            disagreements += not cmp.agree
            print(f"  {rule_id}: path {cmp.path_status} in {cmp.path_seconds:.2f} s, graph {cmp.graph.status} in "
                  f"{cmp.graph.seconds:.2f} s, same verdicts: {'yes' if cmp.agree else 'NO'}")
            if args.quiet:
                continue
            for o in cmp.graph.outcomes:
                for w in o.witnesses:
                    print(f"    graph [{o.clause}] {w.message}")
                for w in o.evidence if args.why else []:
                    print(f"    graph [{o.clause}, holds] {w.message}")
                if o.error:
                    print(f"    graph [{o.clause}] error: {o.error}")
            for message in cmp.path_messages:
                print(f"    path  {message}")
    return 1 if disagreements else 0


if __name__ == "__main__":
    sys.exit(main())
