# Semantics of the first-order verification

How kgfv turns the KG into a first-order theory and decides every rule of
`kgfv/rules/` with Z3. The code is in `kgfv/logic/`.

```
KG files (*.ttl) --owl:imports--> catalog --> ontology + gUFO + validation axioms   ontology.py
        |                                                                          (KG -> OWL)
        v
signature Σ, Horn axioms, integrity constraints, untranslated axioms             signature.py
interpretation of literals (IPv4, prefixes, ports, protocols, actions)           datatypes.py
theory Δ: finite sort Ind, facts, closed world (Clark completion)                theory.py
network definitions over Σ (roles, LPM, first match, NAT, paths, reachability)   network.py
rules: closed formulas φ over Σ and the definitions                               kgfv/rules/*.py
        |
        v
Z3: Δ ∧ ¬φ unsatisfiable -> PASS;  satisfiable -> counterexample                 prove.py
```

## 1. KG -> OWL

The KG files are OWL: each declares an `owl:Ontology` that imports the
network-management ontology. kgfv reads them as they are and follows the
closure of their `owl:imports` through `ontology-catalog.yml` (IRI or
versionIRI -> local file, like a Protégé catalog):

- `ontologyMultiLayers.ttl` (NetworkManagementOntology, nested submodule of
  containerlab2kg pinned at 9d33216), which imports gUFO;
- the ontology's validation axioms `axiome_reasoner.ttl`, which the KG does not
  import but which `containerlab2kg/src/validator/reasoner.py` loads too: they
  declare all gUFO Kinds pairwise disjoint, which turns a mistyped triple into a
  violation (`--no-validation-axioms` leaves them out).

Diagnostics, reported like findings:

| ID | severity | meaning |
|---|---|---|
| `KG_IMPORT_IRI_MISMATCH` | warn | the KG imports `<…network-management#>` (the namespace) instead of the ontology IRI; resolved to the ontology |
| `KG_IMPORT_MISSING` | warn | the KG imports nothing; the catalog's default ontology is assumed |
| `KG_IMPORT_UNRESOLVED` | fail | an imported ontology is not in the catalog |
| `KG_UNDECLARED_TERM` | fail | a predicate or class the KG uses is declared by no loaded ontology; its triples are not translated |
| `KG_DEPRECATED_TERM` | warn | the KG uses an `owl:deprecated` term |
| `KG_LABEL_INTERPRETED` | info | values read from `rdfs:label` (§4) |
| `KG_UNINTERPRETED_LITERAL` | warn | a literal its interpretation cannot read; left out of the theory |
| `KG_ILL_TYPED_TRIPLE` | fail | an object property with a literal, or a data property with a resource |

`kgfv owl` exports the merged ontology (`owl/kg.owl`, RDF/XML, readable by
Protégé, the OWL API, Owlready2 and HermiT) and `translation.json`.

## 2. Signature Σ

- One sort `Ind` whose elements are the named individuals of the KG: a Z3
  enumeration, so distinct names denote distinct individuals and there is no
  other individual (unique-name and domain-closure assumptions).
- A predicate `C : Ind → Bool` for every class, `P : Ind × Ind → Bool` for every
  object property, `D : Ind × V → Bool` for every data property, V being Int,
  Bool or String after the property's XSD range.
- The interpreted relations of §4, over 32-bit bit-vectors and integers.
- `rank : Ind → Int`, a fixed order on the names, used only to break ties
  (two routes of the same prefix, the first interface of a device in a subnet).

gUFO punning (classes and properties typed as gUFO individuals) is a
meta-level statement and is not translated; classes, properties and the
taxonomy of gUFO are.

## 3. Axioms

| OWL | translation |
|---|---|
| `SubClassOf(D, C)` | Horn rule `C(x) ← D(x)` |
| `SubPropertyOf(Q, P)` | Horn rule `P(x,y) ← Q(x,y)` |
| `ObjectPropertyDomain(P, C)`, data property domain | Horn rule `C(x) ← P(x,y)` |
| `ObjectPropertyRange(P, C)` | Horn rule `C(y) ← P(x,y)` |
| `SymmetricProperty(P)` | Horn rule `P(y,x) ← P(x,y)`, unfolded once |
| `InverseObjectProperties(P, R)` | Horn rule `P(y,x) ← R(x,y)`, unfolded once |
| `FunctionalProperty(P)` | constraint `∀x,y,z. P(x,y) ∧ P(x,z) → y = z` |
| `InverseFunctionalProperty(P)` | constraint `∀x,y,z. P(x,z) ∧ P(y,z) → x = y` |
| `IrreflexiveProperty(P)` | constraint `∀x. ¬P(x,x)` |
| `AsymmetricProperty(P)` | constraint `∀x,y. P(x,y) → ¬P(y,x)` |
| `DisjointClasses`, `AllDisjointClasses`, disjointness half of `DisjointUnion` | constraint `∀x. ⋀ᵢ<ⱼ ¬(Cᵢ(x) ∧ Cⱼ(x))` |
| domain `C₁ ⊔ … ⊔ Cₙ` | constraint `∀x,y. P(x,y) → ⋁ Cᵢ(x)` |
| `HasKey(C, (D))` | constraint `∀x,y,v. C(x) ∧ C(y) ∧ D(x,v) ∧ D(y,v) → x = y` |
| transitivity, restrictions, `complementOf`, equivalences, the covering half of `DisjointUnion`, property chains | not translated, listed in `translation.json` with the reason |

**The model.** The KG facts and the Horn rules form an acyclic Horn program
(`signature.py` checks it), so its Clark completion has exactly one model: the
least model, i.e. what the KG and the ontology entail and nothing more. This is
the closed world. `theory.py` computes it (`least_model`) and states it to Z3
extensionally,

    Δ = { ∀x̄. P(x̄) ↔ ⋁_{t ∈ ext(P)} x̄ = t  |  P ∈ Σ }

because the intensional completion (`∀x. C(x) ↔ ⋁ x = a ∨ ⋁ D(x) ∨ ∃y. P(x,y) …`)
puts existentials in every query. Two checks tie Δ to the ontology:
`verify_horn` has Z3 prove that Δ satisfies every Horn axiom (the model is
closed under them) and `verify_least_model` that Δ and the intensional
completion define the same extension for every symbol (it is the least such
model). Both are tested; `verify_horn` runs on every verification.

**Integrity constraints** are not used to derive facts: they are checked
against the model (Tao et al., *Integrity Constraints in OWL*, AAAI 2010) and
each violation is an `OWL_*_VIOLATION` finding with its witness. The
existential of a violation is guarded by the property or class it is about,
so it ranges over that extension (§8). They are
reported apart from the 32 rules, some of which `validators.py` also checks
(e.g. `TOPO_SELF_LINK` and irreflexivity).

## 4. Literals

OWL gives a literal its value through the lexical-to-value mapping of its
datatype; most KG values are plain strings, so the translation fixes their
mapping (`datatypes.py`):

| data property | lexical form | relation | value |
|---|---|---|---|
| `hasIpValue`, `ip_address`, `dhcp_range_low/high`, `dhcp_dns_server` | dotted quad | `…_ipv4(x, v)` | 32-bit bit-vector |
| `addr_prefix` | CIDR, bare host (/32), `any` | `addr_prefix_range(x, lo, hi, len)` | interval of BV32 |
| `port_spec` | `80`, `1024-65535` | `port_spec_range(x, lo, hi)` | interval of Int |
| `fw_flow`, `nat_protocol` | `tcp`, `udp`, `icmp`, `tcp_udp`, IANA names, `any` | `…_proto(x, n)`, `…_any(x)` | IANA number |
| `fw_action`, `rulesetDefaultAction`, `zoneDefaultAction` | accept/permit, drop/deny/reject, other | `…_value(x, a)` | `accept`, `drop`, `other` |
| `rdfs:label` of a `Subnet` | CIDR | `subnetPrefix(s, lo, hi, len)` | interval of BV32 (KG_LABEL_INTERPRETED) |
| `rdfs:label` of a `NATAction` | `masquerade`, … | `natActionLabel(a, t)` | lower-cased text (KG_LABEL_INTERPRETED) |

The ontology has no typed property for the prefix of a subnet or the kind of a
NAT action: that convention is the only one read from an annotation. A plain
`"10"` for an integer-ranged property (`fw_order`, `vlanNumber`) is coerced.

## 5. Closed world, consequences

What the KG does not state is false. In particular:

- a packet is accepted by a firewall only if the KG says so: the first rule of
  the governing ruleset that matches it accepts it, or no rule matches and the
  ruleset's `rulesetDefaultAction` is accept, or no `ZonePairPolicy` exists for
  the zone pair and the destination zone's `zoneDefaultAction` is accept (for
  traffic between two zones). A missing default, a missing policy and traffic
  inside one zone without an intra-zone policy are **refusals**. VyOS accepts
  intra-zone traffic by default: a KG that relies on it must say so;
- a `HookPolicy` is a chain of its own, which every packet it meets must pass
  besides the zone policy: device-wide when it `policyAppliesAt` an OS of the
  device (a VyOS base chain -- prerouting and forward or input on the way in,
  output for what the device sends, postrouting on the way out), on one L3
  interface otherwise (an SR Linux binding -- `input` for what enters by it,
  `output` for what leaves by it). A VyOS chain numbers its jumps (hooks with a
  `hookOrder`) and its own rules (the `fw_order`ed rules of the ruleset its
  rankless hook applies) in one sequence, consulted by number, and its default
  (that ruleset's `rulesetDefaultAction`) last. A jump whose ruleset accepts or
  drops ends the chain, any other outcome (a `return` default, none stated)
  hands the packet back to the chain; a rule of the chain decides on its own;
  a chain nothing ends accepts. A packet is therefore refused by a hook only
  when the first element of its chain to decide drops it. Tables of another
  family (`mac`, `ipv6`) do not filter the IPv4 path;
- a port with no `isWiredTo` is not cabled; a device that runs no
  `ForwardingL3` process does not route; a DNS server shown neither by an
  attached address nor by an ARP entry is not present;
- a NAT rule whose translation is not stated (anything but a masquerade to the
  outbound interface's address) does not rewrite the header.

There is therefore no UNKNOWN verdict for the rules (the structural checks of
`validators.py` keep theirs). A failure can come from a missing fact as much as
from a wrong one: `missing_kg_requirements.md` lists them with the fact to add.

## 6. Rules as formulas

A rule (`@rule` in `kgfv/rules/*.py`) is a list of clauses, each a closed
formula over Σ and the definitions:

| shape | formula | decided as |
|---|---|---|
| `never` | `¬∃x̄ [h] w̄. C̄(x̄) ∧ guard(x̄) ∧ bad(x̄, h, w̄)` | one query `Δ ∧ C̄(c̄) ∧ guard ∧ bad`, c̄ fresh constants |
| `always` | `∀x̄ [h]. C̄(x̄) ∧ guard(x̄) → ok(x̄, h)` | one query `Δ ∧ C̄(c̄) ∧ guard ∧ ¬ok` |
| `exists` | `∀x̄. C̄(x̄) ∧ guard(x̄) [∧ ∃z̄. when(x̄, z̄)] → ∃ȳ. body(x̄, ȳ)` | the tuples of the guard are enumerated; each that satisfies `when` must make `body` satisfiable |

`[h]` is a symbolic packet: 32-bit source and destination, protocol 0-255,
destination port 0-65535. Unsatisfiable means the clause holds; satisfiable
gives a counterexample (individuals and packet), which is blocked (`c̄ ≠ its
values`) and the query repeated until every violating tuple is found. A clause
whose guard no tuple satisfies holds vacuously and is marked so. A query that
spends its budget of Z3 resource units is asked again with another random seed
and twice the budget, and the last attempt has no budget; the answer does not
depend on the seed, only the model a counterexample quotes does. A solver
timeout gives the status `error`, never a pass. `when` is an optional
existential condition (a forwarding path, say) decided for each tuple with the
tuple's values, which keeps it out of the enumeration of the guard; the
blocking clauses of an enumeration are added to one solver scope, so each new
counterexample starts from the previous query's work.

Verdict of a rule: `pass` when every clause holds; otherwise the highest
severity of its violated clauses (`fail`, `warn`, `info`); `info` with no
clause run when the rule does not apply (§7). Every violation is a finding;
packet witnesses and loops are counterexamples.

**Explanations.** A second solver gives every KG fact a selector. The unsat
core of a proof is the set of facts it used (`checked_triples` of a PASS); for a
counterexample, the core of ¬violation (its variables set to the
counterexample's values) is the set of facts that make it one (the finding's
evidence). The clause is rebuilt for this with its atoms kept (§8), since the
decided query no longer contains them.

## 7. Definitions

`network.py` names every notion the rules need, each a definition
`∀x̄. Name(x̄) ↔ body(x̄)` over Σ (listed with their bodies in
`fol/formulas.md`): attachment of interfaces and zones to devices (`DevL3`,
`ZoneDev`, `LocalZone`, …), addresses and prefixes (`InSubnet`, `HostIn`,
`Overlap`), roles, routing (`StaticEntry`, `ConnEntry`, `LPM`, `Fwd`, `Egress`),
first-match policies (`Match`, `FirstMatch`, `Accepts`, `Refuses`,
`PairAccepts`), hooks (`HookBefore`, `HookRefuses`, `Meets`, `HopRefused`),
the verdict of one hop (`HopAccepts`: no hook refuses, and on a firewall the
zone policy accepts), NAT (`SnatTo`, `SnatStep`), one forwarding step (`Step`)
and connectivity (`Reach…`).

**Roles** are definite descriptions: the User Services firewall is
`ιx. UserFw(x)` (a firewall terminating a population VLAN) and the
DMZ/Internet firewall `ιx. InternetFw(x)` (a firewall routing to a next hop no
KG interface owns). Z3 decides existence and uniqueness; the role constant is
then bound (`usf = firewall-interne`). A rule that needs a role that is not
unique, the internet edge or the management network does not apply (`info`).
When both roles are one chassis, the rules relating two firewalls
(`HLD_RAT_SECURITY_ISOLATION`, `HLD_DZF_INTER_FW_LINK`) do not apply either,
and no rule reports the shared chassis itself.
Every HLD rule is `info` when no device runs a TrafficFiltering process.

A **DMZ subnet** is a subnet of the DMZ/Internet firewall that is neither a
population, management, internet nor inter-firewall subnet, nor a transit link:
a subnet carrying the next hop, owned by a KG device, of one of that firewall's
routes (a routed remote site is reached through it; it holds no servers of its own).

**Longest-prefix match** of chassis c for destination x:

    LPM(c, x, e) ↔ Entry(c, e) ∧ Covers(e, x) ∧ ¬∃e'. Entry(c, e') ∧ Covers(e', x) ∧ Better(e', e)

`Better` orders by prefix length, then connected before static, then name.

**Transitive closures** are not first-order definable in general. On the
finite domain they are, at a fixed size:

- connectivity by iterated squaring: `Reach₀(x,y) ↔ x = y ∨ Link(x,y)`,
  `Reachₖ₊₁(x,y) ↔ ∃z. Reachₖ(x,z) ∧ Reachₖ(z,y)`, with ⌈log₂ n⌉ levels for n
  chassis (and variants without one cable, without one device, restricted to
  the cables carrying a VLAN). Where a clause needs two devices to be
  *disconnected* (single failure, VLAN continuity, partition), the negated
  ladder is replaced by its dual: x and y are disconnected iff some set S of
  chassis has `S(x) ∧ ¬S(y) ∧ ∀u,v. S(u) ∧ Link(u,v) → S(v)` (take S the set
  reachable from x). S is one fresh Boolean per chassis, existential like the
  clause's other variables (`Network.disconnected`); Z3 finds such a cut far
  faster than it refutes every path. The printed and exported formulas keep
  `¬Reach…`;
- forwarding paths unrolled K steps (bounded model checking): `Step` relates a
  packet at a device to its outcome (forwarded, delivered, exits the network,
  dropped), the next device and ingress interface, and the source after NAT.
  Forwarding depends on (device, destination) only and source NAT does not
  change the destination, so a path that forwards more often than there are
  forwarding devices repeats a device and loops: K is the number of devices
  that forward to another KG device, plus one. The same pigeonhole argument
  makes `DP_FORWARDING_LOOP` exact: a chain of K forwarding steps exists iff a
  destination loops.

## 8. Quantifiers: ground (default) and native

A quantifier over a class, or guarded by a KG relation (`∃v. l3ManagedBy(i, v)
∧ …`), ranges under the closed world over a finite extension known from Δ. In
the default `ground` mode the formulas are unfolded over those extensions (and
the definitions into the formulas that use them), so every query Z3 receives is
quantifier-free over `Ind` -- only the packet quantifiers (∀h in `covers`,
`matches_all`) remain. The unfolding is equivalent under the domain-closure
assumption. Case splits enumerate, for a device, its FIB entries and egress
interfaces; these sets are themselves decided by Z3 once.

Once unfolded, most atoms have only values as arguments (`belongsTo(p, c)` for
two named individuals). Δ states `P(x̄) ↔ ⋁_{t ∈ ext(P)} x̄ = t` and distinct
value terms denote distinct values, so such an atom is true iff its arguments
are a tuple of `ext(P)`: the unfolding writes that truth value in place of the
atom (`Theory.truth`), which is the first step Z3 would take anyway (it
expands Δ's axioms as macros) but costs Z3 a pass over the whole extension per
atom and per query. Atoms with a symbolic argument (a packet address, a path
variable, a witness) are left to Δ. A forwarding path does not depend on the
tuple a query is about, only the constraints put on it do: a rule that decides
one query per tuple builds it once (`Network.shared_path`).

`--quantifiers native` leaves the quantifiers to Z3 (model-based
instantiation). Both modes are tested to give the same verdicts; the native one
is much slower on the real KG (minutes per query for the nested role
definitions, against about a second unfolded).

## 9. Artifacts

| file | content |
|---|---|
| `owl/kg.owl` | the KG with its import closure, RDF/XML |
| `translation.json` | ontologies loaded, signature, translated and untranslated axioms, literal interpretations, diagnostics, roles |
| `fol/theory.smt2` | Δ, every definition as `define-fun` (in dependency order) and the role bindings; it sets `smt.macro_finder`, which lets Z3 expand Δ's axioms |
| `fol/queries/<RULE>__<clause>.smt2` | `(assert (not φ))` for the clause; `cat theory.smt2 query.smt2` is `unsat` exactly when the clause holds (Z3 decides it natively, so the larger queries are slow) |
| `fol/formulas.md` | every rule and definition in first-order notation, with verdicts and counterexamples |
| `fol_results.json` | per rule: clauses, formulas, verdicts, timings, facts used |

## 10. Differences with the previous engine

On the generated KG, every rule the previous (Python) engine decided gets the
same verdict. Its UNKNOWNs are decided by the closed world:

| rule | before | now | reason |
|---|---|---|---|
| `DHCP_DNS_UNREACHABLE` | unknown | fail | DMZ-to-DMZ traffic on firewall-DMZ-internet has no policy, so it is refused: the DNS server 172.16.3.53 is not reached from 172.16.1.0/24 and 172.16.2.0/24 |
| `DP_EXPLICIT_TOPOLOGY_INCOMPLETE` | unknown | warn | 23 active ports without `isWiredTo` are not cabled |
| `DP_VLAN_DISCONTINUITY` | unknown | warn | the missing cables split five population VLANs |
| `HLD_DZF_INTER_FW_LINK` | unknown | fail | the firewalls' link ports have no `isWiredTo` between them |
| `HLD_SEPARATION_OF_FUNCTIONS` | unknown | pass | the servers with addresses in several domains run no `ForwardingL3` process, so they route nothing |
| `HLD_RAT_SECURITY_ISOLATION` | unknown | pass | the DMZ servers run no `ForwardingL3` process: the DMZ/Internet firewall is the only L3 device in the DMZ |
| `HLD_USF_DEFAULT_GATEWAY` | unknown | pass | dns-access-4, in 10.0.3.0/24, runs no `ForwardingL3` process and is no gateway |

Some rules report more findings than before: one per counterexample tuple
(a user subnet and a DMZ subnet, an ordered pair of DMZ subnets, a population
subnet) where the previous engine reported one per rule.
