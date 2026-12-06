# Beyond SHACL: Global Verification of the Current KG

SHACL is appropriate for local graph-shape requirements such as type,
cardinality, required relations, and value formats. The structural checks of
`validators.py` keep that role. The rules of `kgfv/rules/` go further: the KG
and its OWL ontology are translated into a first-order theory, each rule is a
first-order formula, and Z3 decides it (`SEMANTICS.md`).

## From OWL to a first-order theory

The KG imports the network-management ontology; kgfv follows that import (and
gUFO's) and translates the OWL axioms themselves, not only the triples:
subclass, subproperty, domain, range, symmetric and inverse properties are Horn
rules whose least model is the closed world; functional, inverse-functional,
irreflexive and asymmetric properties, class disjointness (all gUFO Kinds are
pairwise disjoint), union domains and keys are integrity constraints Z3 checks
against that model. A shape engine validates triples one node at a time; here
the ontology's semantics and the rules live in one logic, and a rule can rely
on a type the ontology derives (a `ZonePairPolicy` known only from its
`policyFromZone`, an interface typed by the range of `ipAttachedTo`).

## Derived forwarding behavior

`device A forwards destination D to device B` is not stored as a KG triple. It
is the first-order definition

```text
Fwd(c, x, c') ↔ ∃r. LPM(c, x, r) ∧ ¬Discard(r) ∧ NHDev(r, c')
LPM(c, x, e)  ↔ Entry(c, e) ∧ Covers(e, x) ∧ ¬∃e'. Entry(c, e') ∧ Covers(e', x) ∧ Better(e', e)
```

over the routes, the connected prefixes and next-hop ownership, with x a
32-bit bit-vector: every destination at once, not one representative per
equivalence class. A forwarding loop is a chain of K forwarding steps, K one
more than the number of forwarding devices (pigeonhole). On an earlier version
of the KG this found a cycle for unused addresses inside `10.0.0.0/16`:

```text
firewall-DMZ-internet
  -- 10.0.0.0/16 via 10.255.255.2 --> firewall-interne
  -- 0.0.0.0/0 via 10.255.255.1 --> firewall-DMZ-internet
```

The current KG adds a `10.0.0.0/16` route with `routeDiscard true` on
firewall-interne; `Discard` makes those destinations dropped, and Z3 proves
that no destination loops.

## Transitive closure, quantification and perturbation

Reachability is the transitive closure of the cable relation, which first-order
logic cannot define in general. On the finite set of devices it is exactly
⌈log₂ n⌉ levels of iterated squaring, and single-failure tolerance quantifies
over the cable or device removed:
`¬∃p,q,c₁,c₂. Wire(p,q) ∧ Reach(c₁,c₂) ∧ ¬ReachMinusWire(c₁,c₂,p,q)`. Z3
decides the negated reachability through its dual: two devices are
disconnected iff some set of devices holds one, not the other, and is closed
under the remaining links, and the counterexample comes with that cut. VLAN
continuity restricts the cables to those carrying the VLAN. SHACL has no notion
of "the graph minus this edge", and leaves recursive shapes undefined.

## Ordered packet-space reasoning

Firewall rules are matched on a symbolic packet (32-bit source and destination,
protocol, port). First match is a definition: `FirstMatch(r, rs, h)` holds when
r matches h and no rule of rs before r does. Coverage between two rules is a
universally quantified formula `∀h. Match(b, h) → Match(a, h)`, which Z3
decides on bit-vectors; contradictory, shadowed and order-dependent rules are
mutually exclusive formulas over it.

## End-to-end flows with NAT

The flow rules unroll the path of a symbolic packet K steps: each step is the
longest-prefix match of the device it is on, source NAT rewrites the header
after the hop, and every firewall applies its first-match policy to the header
it sees. One query covers every address of the subnets involved: a discard
route over a few hosts, or a masquerade that hides user addresses from the next
firewall, changes the verdict exactly where it applies.

## Closed world instead of open facts

The previous engine kept missing default actions as symbolic unknowns and
reported conditional verdicts. The first-order verification reads the KG under
the closed world: a missing default, a missing zone-pair policy or intra-zone
traffic without policy refuses the packet; a port without `isWiredTo` is not
cabled. Every rule is therefore decided, and a failure that comes from an
absent fact names the fact to add (`missing_kg_requirements.md`).

## Cross-layer arithmetic

DHCP ranges are converted to integer intervals and checked against subnet,
gateway and static-address facts. QoS percentages sharing one shaper are
summed against a 100% budget. The current values total 101%; this is a
conditional warning because the KG does not state whether `TransmitRate` means
a guaranteed share, a ceiling, or a scheduling weight. (These are structural
checks of `validators.py`.)

## Important boundary

Not every check in this project is impossible in every SHACL implementation.
Basic structural checks and some arithmetic can be written with SHACL-SPARQL.
The research distinction is that the KG, its ontology and the rules live in one
logic decided by one solver: derived forwarding over the whole address space,
packet-space satisfiability, first-match sequencing, bounded transitive closure
under failures, and proofs and counterexamples that are tied back to KG facts
(unsat cores and witnesses) and replayable from the exported SMT-LIB.
