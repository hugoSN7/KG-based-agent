"""First-order verification of the KG: KG -> OWL -> first-order theory -> Z3.

* ``ontology``  -- the KG files and the closure of their ``owl:imports`` (via
  ``ontology-catalog.yml``) form one OWL ontology; translation diagnostics.
* ``signature`` -- the vocabulary Σ of that ontology and its axioms, split into
  the Horn part (derivation rules), integrity constraints and the axioms left
  untranslated.
* ``datatypes`` -- how the KG's literals are interpreted (IPv4 addresses and
  prefixes as 32-bit bit-vectors, port ranges, protocols, actions).
* ``theory``    -- the first-order theory Δ: one finite sort ``Ind`` of named
  individuals, one predicate per class and property, the KG facts, and the
  Clark completion of the Horn program (closed world).
* ``dsl`` / ``network`` -- rules as first-order formulas over Σ and the network
  definitions they use (roles, longest-prefix match, first-match policies,
  NAT, bounded forwarding paths, bounded reachability).
* ``prove``     -- Z3 decides every rule: Δ ∧ ¬φ unsatisfiable means PASS,
  satisfiable gives a counterexample.
* ``printer``   -- formulas in readable first-order notation.

``SEMANTICS.md`` documents the translation.
"""

from __future__ import annotations
