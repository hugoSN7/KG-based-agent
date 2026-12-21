"""Ordering bands for emitted commands.

A graph delta is a set and carries no order; a command list is a sequence and its order
decides whether it works. Installing a route through an interface that is still down
fails, so the bands below are what an emitter declares through `Emitter.order`.

    10  physical and interface state
    20  addressing
    25  next-hop groups (a route's prerequisite)
    30  routing
    40  filtering and policy
    50  services

Bands rather than a dependency graph: the relations that would drive a topological sort
are exactly the ones the ontology does not always assert, and a wrong sort is harder to
notice than a coarse but stable one.
"""
from __future__ import annotations

INTERFACE = 10
ADDRESSING = 20
NEXT_HOP_GROUP = 25
# An instance forwards before its routes are worth installing: enabling it goes
# ahead of the routes, and its groups, that the same plan may add to it.
ROUTING_INSTANCE = 28
ROUTING = 30
FILTERING = 40
SERVICES = 50

#: Shaping classes rewrite bandwidth guarantees on interfaces whose reachability the
#: earlier bands establish, and services depend on the bandwidth being right; hence
#: between filtering and services.
QOS = 45

#: An ADDED ruleset is the container its rules land in, so it sorts one notch before
#: FILTERING: the reversed compensation then deletes the children before the parent.
#: Parent-first removal took the rules down with the ruleset, and the children's own
#: rollback deletes then addressed paths that no longer existed.
FILTERING_CONTAINER = 39

#: Zone commands bracket the filtering cluster. An interface joins its zone before any
#: zone pair is bound (a zone with no interfaces refuses to commit), so membership
#: sits one notch before the ruleset container; a binding INSTALL references a ruleset
#: and must follow the rules, hence one notch after FILTERING; and a binding RELEASE
#: must precede a ruleset's deletion -- the device refuses to delete a ruleset a zone
#: pair still names -- so removals sort before the whole cluster.
ZONE_MEMBERSHIP = 38
ZONE_BINDING = 41
ZONE_RELEASE = 37

#: A hook states the same fact as a zone pair -- this ruleset is consulted here -- so it
#: brackets the filtering cluster the same way, one notch further out on each side. The
#: extra notch keeps the two orderings independent: a repair that moves a ruleset from a
#: zone pair to a base chain releases both bindings before either installs.
HOOK_BINDING = 42
HOOK_RELEASE = 36

#: A ruleset can be deleted only after every application has stopped naming it.
#: Creation remains at FILTERING_CONTAINER and rules at FILTERING; this final release
#: band makes a retarget prepare the replacement, switch the binding, and only then
#: vacate the old native name.
RULESET_RELEASE = 44

#: A zone's own terminal action. Sorts after ZONE_MEMBERSHIP because VyOS creates the
#: zone node as a side effect of its first member, so there is nothing to set the
#: default on until a member has landed.
ZONE_DEFAULT = 43

#: VLAN membership. A port's bridged subinterface can sit in one mac-vrf at a
#: time, so a port that moves VLANs must leave before it joins: LEAVE sorts first.
#: Both sit right after INTERFACE (the port must exist) and before ADDRESSING, so a
#: vif created here can carry its address in the same plan; a VyOS vif that still
#: carries configuration is refused rather than deleted from under it.
#: A join needs the VLAN declared on the switch (EOS `vlan N`) and the port in the
#: mode its membership is stated in (`switchport mode trunk`), so both go first: the
#: declaration, then the mode, then the leaves and the joins. A trunk the mode change
#: makes is pinned to an empty allowed list, which a join before it would lose. The
#: reversed rollback then undoes the joins, the mode, and the declaration last, once
#: no port of the switch names the VLAN any more.
VLAN_DECLARE = 11
PORT_MODE = 12
VLAN_LEAVE = 13
VLAN_JOIN = 14

#: A `service dhcp-server listen-address X` seat depends on an interface of the same
#: device carrying X: VyOS refuses the whole dhcp-server subtree when it does not.
#: The install sits at SERVICES, after ADDRESSING has put the address there. The
#: release has the mirrored dependency and needs its own notch ahead of ADDRESSING,
#: the way ZONE_RELEASE and HOOK_RELEASE sit ahead of their clusters: a plan that
#: both stops listening on an address and takes that address off the interface must
#: vacate the listener first, and the reversed rollback must restore the address
#: before it puts the listener back. Left at SERVICES, both directions issued the
#: fatal ordering -- the address left the interface while the server still named it.
DHCP_LISTEN_RELEASE = 19
