"""Every verification rule, written as first-order formulas over the OWL
vocabulary of the KG and decided by Z3 (``kgfv.logic``).

* Part 1, generic rules taken from no document: topology (``topology.py``),
  forwarding (``forwarding.py``), firewall rule lists (``firewall.py``) and
  addressing (``addressing.py``).
* Part 2, HLD compliance rules: separation of functions
  (``hld_separation.py``), least privilege (``hld_least_privilege.py``), the
  User Services firewall (``hld_user_firewall.py``), the DMZ and Internet
  firewall (``hld_dmz_firewall.py``) and the lab DNS/DHCP rules
  (``hld_lan.py``), with shared definitions in ``hld_defs.py``.

Each module registers its rules with ``kgfv.logic.dsl.rule``;
``kgfv.logic.run.verify_kg`` decides them.
"""

from __future__ import annotations

from . import (  # importing a module registers its rules
    addressing,
    firewall,
    forwarding,
    hld_dmz_firewall,
    hld_lan,
    hld_least_privilege,
    hld_separation,
    hld_user_firewall,
    topology,
)

__all__ = [
    "addressing",
    "firewall",
    "forwarding",
    "hld_dmz_firewall",
    "hld_lan",
    "hld_least_privilege",
    "hld_separation",
    "hld_user_firewall",
    "topology",
]
