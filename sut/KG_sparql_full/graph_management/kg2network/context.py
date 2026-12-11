"""Answers the questions an emitter asks about the world beyond one individual.

A route names its destination as `:Subnet_10_0_0_0_16`, whose `:subnetPrefix` is
`10.0.0.0/16`; an interface carries its address as the `:interfaceAddress` literal
`10.255.255.1/31`, and the device owning either is reached through ownership relations
ending at a `:Device` whose label is its name. Those resolutions are graph lookups, and
keeping them here means an emitter never carries a graph of its own.

Ported to the baseV2 ontology (NetworkManagementOntology, data/ontology/baseV2): the
`:L3Address` individuals of the base ontology are gone -- an address is a literal on its
interface -- and `:VirtualMachine` is `:Device`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from hashlib import sha256

from rdflib import RDF, Graph, RDFS, URIRef

from .backends.base import FIREWALL_GROUP

#: Default namespace of the ontology this project generates against. Overridable per
#: GraphContext, because nothing else here is tied to that ontology and a graph built
#: from a different one should not need a code change.
DEFAULT_BASE_IRI = ("http://www.semanticweb.org/ternardin/ontologies/2026/4/"
                    "network-management#")
BASE_IRI = DEFAULT_BASE_IRI

#: Predicates that tie a subordinate individual back to the device owning it, tried in
#: order. Declared rather than hardcoded per class so a new ontology relation is one
#: entry, not a new branch.
OWNERSHIP_PATHS: tuple[tuple[str, ...], ...] = (
    (":routePartOfTable", ":routingConfiguredOn"),
    (":routePartOfTable", ":l3ManagedBy"),
    # The same relation read one hop shorter, for the TABLE rather than a route
    # inside it. A :Routing_Table is a seat of its own (its admin state), and
    # without this entry it reaches a device only through the `:<Class>_<device>_`
    # IRI convention -- so a table an agent minted refused for "no device" while
    # its own :routingConfiguredOn said which VM configures it.
    (":routingConfiguredOn",),
    (":l3ManagedBy",),
    (":l2ManagedBy",),
    # A :QoSRule hangs off the interface it shapes; the interface knows its device.
    (":activatedOnL2", ":l2ManagedBy"),
    (":activatedOnL3", ":l3ManagedBy"),
    # A :FirewallRule reaches its device through the ruleset that holds it. Without
    # this hop a rule an agent created resolves only through the IRI naming fallback,
    # and an agent names its own individuals however it likes.
    (":ruleInRuleset",),
    (":zoneOnDevice",),
    # A ruleset an agent created carries no device in its IRI and no relation that
    # reaches one. The zone pair that applies it does, so the walk goes backwards
    # through `:policyUsesRuleset` and on through either zone. A rule inside such a
    # ruleset reaches its device the same way, one hop further out.
    ("^:policyUsesRuleset", ":policyFromZone", ":zoneOnDevice"),
    ("^:policyUsesRuleset", ":policyToZone", ":zoneOnDevice"),
    (":ruleInRuleset", "^:policyUsesRuleset", ":policyFromZone", ":zoneOnDevice"),
    (":ruleInRuleset", "^:policyUsesRuleset", ":policyToZone", ":zoneOnDevice"),
    # A :ZonePairPolicy reaches its device through either of the zones it relates;
    # both are tried so a pair survives one zone individual going missing.
    (":policyFromZone", ":zoneOnDevice"),
    (":policyToZone", ":zoneOnDevice"),
    # A :HookPolicy names its attachment point directly. A VyOS base chain is
    # device-wide and attaches at the device itself, whose IRI names it; an
    # SR Linux ACL binding attaches at the interface, which knows its device. The
    # ruleset a hook applies may be reachable no other way -- a base chain can consult
    # a ruleset no zone pair covers -- so the backwards walk is repeated here, and once
    # more for a rule inside such a ruleset.
    (":policyAppliesAt",),
    (":policyAppliesAt", ":l2ManagedBy"),
    (":policyAppliesAt", ":l3ManagedBy"),
    ("^:policyUsesRuleset", ":policyAppliesAt"),
    ("^:policyUsesRuleset", ":policyAppliesAt", ":l2ManagedBy"),
    ("^:policyUsesRuleset", ":policyAppliesAt", ":l3ManagedBy"),
    (":ruleInRuleset", "^:policyUsesRuleset", ":policyAppliesAt"),
    (":ruleInRuleset", "^:policyUsesRuleset", ":policyAppliesAt", ":l2ManagedBy"),
    (":ruleInRuleset", "^:policyUsesRuleset", ":policyAppliesAt", ":l3ManagedBy"),
    # A DHCP pool reaches its device through the service that manages it and the
    # VM that runs the service; a reservation one hop further in.
    ("^:managesPool", "^:runsNetworkService"),
    ("^:runsNetworkService",),
    (":mappingInPool", "^:managesPool", "^:runsNetworkService"),
    # A :Device is hosted on its chassis; its own label is its name, which
    # `_resolve_device_inner` reads before any path.
    (":hostedOn",),
    # An L1 interface reaches no :Device -- it hangs off the chassis, whose label
    # (`PhysicalChassis_<device>`) holds the device name as one underscore-delimited
    # segment, which `_device_name` accepts. Without this entry an L1 interface falls
    # through to the IRI-shape fallback below, which answers correctly but records the
    # device as *inferred from a naming convention* rather than asserted by the graph --
    # a distinction the caller reports on.
    (":belongsTo",),
)

#: The class of the individuals the ownership paths end at.
DEVICE = ":Device"
#: The address an L3 interface holds, as the literal `a.b.c.d/len`, and the subnet
#: individual that address sits in.
INTERFACE_ADDRESS = ":interfaceAddress"
INTERFACE_IN_SUBNET = ":interfaceInSubnet"
SUBNET_PREFIX = ":subnetPrefix"

#: A dotted-quad literal: how baseV2 writes a route's `:routeNextHop`.
_IPV4_LITERAL = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

#: Fallback when no relation reaches a device. Individuals are named
#: `:Route_<device>_<table>_<...>`, and the device name is the segment after the class
#: prefix -- `Routing_Table` is the one class whose own name holds an underscore.
#: Used only when the graph itself does not say, and reported as such.
_NAME_PATTERN = re.compile(
    r"^:(?:Routing_Table|[A-Za-z0-9]+)_(?P<device>[A-Za-z0-9-]+)(?:_|$)")


@dataclass(frozen=True)
class NextHopGroupInventory:
    """Structured SR Linux route evidence kept outside the RDF ontology.

    ``groups`` is device -> group name -> complete sorted next-hop set.  It is
    deliberately name-centric: two groups may legally carry the same addresses.
    ``route_bindings`` preserves the native prefix -> group edge which disambiguates
    those groups.  Multiple names for one prefix, or a name listed in
    ``ambiguous_groups``, represents conflicting running/state evidence and is refused
    only when a route seat needs that evidence.
    """

    groups: dict[str, dict[str, tuple[str, ...]]]
    route_bindings: dict[str, dict[str, tuple[str, ...]]]
    ambiguous_groups: dict[str, frozenset[str]] = field(default_factory=dict)
    blackhole_groups: dict[str, frozenset[str]] = field(default_factory=dict)


def _short(term) -> str:
    text = str(term)
    return text.replace(BASE_IRI, ":") if text.startswith(BASE_IRI) else text


def _expand(short: str) -> URIRef:
    return URIRef(BASE_IRI + short[1:]) if short.startswith(":") else URIRef(short)


def content_next_hop_group_name(entries: tuple[str, ...]) -> str:
    """Platform-safe compiler identity shared by an exact next-hop set."""
    digest = sha256("\0".join(sorted(entries)).encode("ascii")).hexdigest()[:16]
    return f"kgnet-nhg-{digest}"


class GraphContext:
    """Read-only view over the target graph, plus the device inventory."""

    def __init__(self, graph: Graph, *, kinds: dict[str, str],
                 next_hop_group_template: str = "to-{gateway}",
                 next_hop_groups: (NextHopGroupInventory
                                   | dict[str, dict[str, str]] | None) = None,
                 native_zones: dict[str, frozenset[str]] | None = None) -> None:
        self.graph = graph
        self._kinds = kinds
        #: device -> the zones its running configuration holds with a member the graph
        #: may not show (VyOS): a `local-zone`, which filters traffic to and from the
        #: device itself and has no interface, or a zone whose only interface is the
        #: management port the graph leaves out. Only running-state evidence names
        #: them; without it a member-less zone stays refused, as unknown is never
        #: taken for valid.
        self.native_zones = {device: frozenset(names)
                             for device, names in (native_zones or {}).items()}
        self._template = next_hop_group_template
        #: device -> {next-hop address: the group that already carries it}. The ontology
        #: models no group at all -- a `:Route` names one `:routeNextHop` -- so a graph
        #: cannot say that two hops share one ECMP group. Minting a name from the graph
        #: alone therefore replaces a dual-homed group with a fresh single-hop one and
        #: silently drops the redundant path. When the caller knows what the device
        #: already has, that wins.
        self._structured_nhg_inventory = isinstance(
            next_hop_groups, NextHopGroupInventory)
        if self._structured_nhg_inventory:
            assert isinstance(next_hop_groups, NextHopGroupInventory)
            self._groups_by_name = {
                device: {
                    name: tuple(sorted(set(str(hop) for hop in hops)))
                    for name, hops in groups.items()
                }
                for device, groups in next_hop_groups.groups.items()
            }
            self._route_group_bindings = {
                device: {
                    prefix: tuple(sorted(set(str(name) for name in names)))
                    for prefix, names in bindings.items()
                }
                for device, bindings in next_hop_groups.route_bindings.items()
            }
            self._ambiguous_nhg_groups = {
                device: frozenset(names)
                for device, names in next_hop_groups.ambiguous_groups.items()
            }
            self._blackhole_nhg_groups = {
                device: frozenset(names)
                for device, names in next_hop_groups.blackhole_groups.items()
            }

            # Legacy emitters can only ask ``address -> one group``.  Preserve that
            # answer when it is genuinely unique, and return no answer for a shared
            # address instead of silently selecting the first group observed.
            candidates: dict[str, dict[str, set[str]]] = {}
            for device, groups in self._groups_by_name.items():
                for name, hops in groups.items():
                    if name in self._ambiguous_nhg_groups.get(device, frozenset()):
                        continue
                    for hop in hops:
                        candidates.setdefault(device, {}).setdefault(hop, set()).add(name)
            self._groups = {
                device: {
                    hop: next(iter(names))
                    for hop, names in by_hop.items() if len(names) == 1
                }
                for device, by_hop in candidates.items()
            }
        else:
            self._groups = {
                device: dict(groups)
                for device, groups in (next_hop_groups or {}).items()
            }
            grouped: dict[str, dict[str, list[str]]] = {}
            for device, by_hop in self._groups.items():
                for hop, name in by_hop.items():
                    grouped.setdefault(device, {}).setdefault(name, []).append(hop)
            self._groups_by_name = {
                device: {
                    name: tuple(sorted(set(hops)))
                    for name, hops in groups.items()
                }
                for device, groups in grouped.items()
            }
            self._route_group_bindings: dict[
                str, dict[str, tuple[str, ...]]] = {}
            self._ambiguous_nhg_groups: dict[str, frozenset[str]] = {}
            self._blackhole_nhg_groups: dict[str, frozenset[str]] = {}
        self._device_cache: dict[str, str | None] = {}
        self._inferred_devices: set[str] = set()
        self._ambiguous: set[str] = set()
        self._ambiguous_iris: set[str] = set()
        self._ambiguous_hit = False

    # -- resolution -------------------------------------------------------------
    def device_of(self, iri: str) -> str | None:
        """Device owning an individual, or None when the graph does not say.

        Raises rather than returning None when the inventory matches more than one
        device: "nobody owns this" and "two devices could" need different handling, and
        an emitter that treats the second as the first would apply a plan to whichever
        name happened to sort first.
        """
        if iri in self._device_cache:
            device = self._device_cache[iri]
        else:
            device = self._resolve_device(iri)
            self._device_cache[iri] = device
        if device is None and iri in self._ambiguous_iris:
            raise ValueError(
                f"{iri} matches more than one inventory device; the graph does not say "
                f"which owns it")
        return device

    def _resolve_device(self, iri: str) -> str | None:
        self._ambiguous_hit = False
        result = self._resolve_device_inner(iri)
        if result is None and self._ambiguous_hit:
            self._ambiguous_iris.add(iri)
        return result

    def _resolve_device_inner(self, iri: str) -> str | None:
        from rdflib import RDF
        node = _expand(iri)
        if (node, RDF.type, _expand(DEVICE)) in self.graph:
            # A device owns itself. Its label is its name; an unlabelled or unknown one
            # falls through to the paths and the naming convention like anything else.
            name = self._device_name(node)
            if name:
                return name
        for path in OWNERSHIP_PATHS:
            # The walk carries a frontier, not a single term. A hop that fans out is
            # followed on every branch, because picking one of them made the answer
            # depend on set iteration order: the same graph pair compiled to 8 commands
            # on some runs and 4 on others, as a rule an agent minted found its device
            # through one zone pair and lost it through the other.
            frontier = {_expand(iri)}
            for step in path:
                # `Graph.value` returns an arbitrary object when a predicate is
                # set-valued, and several ownership predicates are. Reading them all
                # lets a genuine fork be refused instead of silently resolved.
                reached: set = set()
                for term in frontier:
                    if step.startswith("^"):
                        # An inverse step, walked from object to subject. A ruleset does
                        # not point at anything that reaches a device -- the ontology
                        # gives it no such relation -- but the zone pair that applies it
                        # points AT it, and the pair reaches a device through its zones.
                        # Generated rulesets get away without this because their IRI
                        # spells the device; one an agent created does not.
                        reached |= set(self.graph.subjects(_expand(step[1:]), term))
                    else:
                        reached |= set(self.graph.objects(term, _expand(step)))
                if not reached:
                    frontier = set()
                    break
                if len(reached) > 1:
                    resolved = {o: self._device_name(o) for o in reached}
                    named = {n for n in resolved.values() if n}
                    if len(named) > 1:
                        self._ambiguous_hit = True
                        self._ambiguous.update(named)
                        frontier = set()
                        break
                    # An agent states the same relation twice often enough to matter:
                    # once as the reference the ontology asks for, once as the plain
                    # name. Both were read above, so a genuine fork is still refused;
                    # narrowing to the object that names a device keeps a hop that
                    # already answers from dragging its twin along.
                    preferred = {o for o, name in resolved.items() if name}
                    if preferred:
                        reached = preferred
                frontier = reached
            if not frontier:
                continue
            names = {self._device_name(term) for term in frontier}
            names.discard(None)
            if len(names) > 1:
                # Branches that reached different devices. Refused for the same reason
                # a fork at a single hop is: answering with either one is a guess.
                self._ambiguous_hit = True
                self._ambiguous.update(names)
                continue
            if names:
                return names.pop()

        if self._ambiguous_hit:
            # An ownership fork was seen and refused. Falling through to the name
            # pattern below would answer with whatever device the IRI happens to spell,
            # which need not be either of the candidates -- the caller would get a
            # confident wrong device instead of the refusal the fork earned.
            return None

        match = _NAME_PATTERN.match(iri)
        if match:
            candidate = match.group("device")
            if candidate in self._kinds:
                # Recorded so the caller can say which devices were inferred from a
                # naming convention rather than asserted by the graph.
                self._inferred_devices.add(iri)
                return candidate
        return None

    def _device_name(self, term) -> str | None:
        """Device an individual resolves to, or None when the graph is ambiguous.

        A bare substring test is not safe here: with `leaf1` and `leaf10` both in the
        inventory, `leaf1` matches inside `:OS_leaf10` and the plan would be applied to
        the wrong device. Only an exact label, an exact IRI, or a full underscore-
        delimited segment counts, and a name that matches two devices resolves to
        neither.
        """
        label = self.graph.value(term, RDFS.label)
        if label and str(label) in self._kinds:
            return str(label)

        short = _short(term)
        if short.startswith(":"):
            short = short[1:]
        segments = set(short.split("_"))
        matches = {known for known in self._kinds
                   if known == short or known in segments}
        if len(matches) == 1:
            return matches.pop()
        if len(matches) > 1:
            # Ambiguity is reported, not guessed: the wrong device is unrecoverable,
            # an Unrepresentable is not. Recorded per-name AND signalled to the caller,
            # because a set that already holds the name would otherwise make every
            # individual after the first look like "no owner" instead of "ambiguous".
            self._ambiguous.add(short)
            self._ambiguous_hit = True
        return None

    @property
    def ambiguous_devices(self) -> tuple[str, ...]:
        """Individuals whose owning device the inventory matches more than once."""
        return tuple(sorted(self._ambiguous))

    @property
    def inferred_devices(self) -> tuple[str, ...]:
        return tuple(sorted(self._inferred_devices))

    def kind_of(self, device: str) -> str:
        return self._kinds.get(device, "unknown")

    # -- literals ---------------------------------------------------------------
    def address_value(self, iri: str) -> str | None:
        """The value behind an address individual: a :MACAddress's `:hasMacValue`.

        baseV2 has no IP address individual -- an interface holds its address as a
        literal (`interface_addresses`) and a route its next hop -- so an IRI handed
        here names a MAC or nothing, and a literal resolves to nothing.
        """
        return self._literal(iri, (":hasMacValue",))

    def interface_addresses(self) -> tuple[tuple[str, str], ...]:
        """Every (L3 interface, `a.b.c.d/len`) pair the graph states, sorted."""
        from rdflib import RDF
        pairs = []
        for interface, value in self.graph.subject_objects(_expand(INTERFACE_ADDRESS)):
            if (interface, RDF.type, _expand(":L3Interface")) in self.graph:
                pairs.append((_short(interface), str(value)))
        return tuple(sorted(pairs))

    def interface_iri_by_label(self, label: str) -> str | None:
        """The one interface individual carrying this rdfs:label, or None.

        An agent may name an interface by its LABEL ("ethernet-1/50.0") where the
        ontology asks for the individual -- the exact text `interface_label` would have
        returned for it. The literal is accepted only when it names precisely one
        interface in the graph:
        zero matches means the agent invented a port, two means the label alone does
        not say which device's port is meant, and both stay refusals.
        """
        return self._iri_by_label(
            label, (":L1Interface", ":L2Interface", ":L3Interface"))

    def zone_iri_by_label(self, label: str,
                          device: str | None = None) -> str | None:
        """The one :SecurityZone carrying this rdfs:label, or None.

        Same agent-literal tolerance the interfaces get: a write tool may state the
        zone's NAME where the generated graphs put the reference, and the literal is
        accepted only when it names precisely one zone.
        """
        return self._iri_by_label(label, (":SecurityZone",), device=device)

    def ruleset_iri_by_label(self, label: str,
                             device: str | None = None) -> str | None:
        """The one matching ruleset, optionally scoped to its owning device.

        Native ruleset names are local to a device. Two firewalls can both have a
        ruleset named ``R`` without making an agent literal ``"R"`` ambiguous when
        the referring rule itself has an unambiguous owner.
        """
        return self._iri_by_label(label, (":FirewallRuleset",), device=device)

    def rule_slot_occupants(self, ruleset_iri: str, order: int,
                            exclude: str | None = None) -> tuple[str, ...]:
        """Every :FirewallRule this graph puts at one position of one ruleset.

        A device holds one rule per number, so two individuals at the same position
        describe one native object twice. SHACL has no cross-individual uniqueness
        constraint and cannot say so, and the compiler renders one individual at a
        time and cannot see it either: the second rendering overwrites the first,
        and the rollback of that deletes the position, taking a rule nobody asked to
        remove.
        """
        from rdflib import RDF
        found = []
        for subject in self.graph.subjects(_expand(":ruleInRuleset"),
                                           _expand(ruleset_iri)):
            if exclude and subject == _expand(exclude):
                continue
            if (subject, RDF.type, _expand(":FirewallRule")) not in self.graph:
                continue
            stated = self.graph.value(subject, _expand(":fw_order"))
            if stated is None:
                continue
            try:
                if int(str(stated)) != int(order):
                    continue
            except (TypeError, ValueError):
                continue
            found.append(str(subject))
        return tuple(sorted(found))

    def zone_members(self, iri: str, exclude: str | None = None) -> tuple[str, ...]:
        """Labels of the interfaces this graph places in a zone.

        `exclude` drops one individual from the answer, for a caller asking what
        the REST of the graph puts in the zone. The zone holds names and knows
        nothing of individuals, so "is this seat already taken" is only a useful
        question about everybody else -- asked of the whole graph it is answered
        by the asker's own membership.
        """
        skip = _expand(exclude) if exclude else None
        members = []
        for subject in self.graph.subjects(_expand(":interfacePartOfZone"),
                                           _expand(iri)):
            if skip is not None and subject == skip:
                continue
            label = self.graph.value(subject, RDFS.label)
            if label:
                members.append(str(label))
        return tuple(sorted(members))

    def _iri_by_label(self, label: str, classes: tuple[str, ...],
                      device: str | None = None) -> str | None:
        from rdflib import RDF
        kinds = {_expand(cls) for cls in classes}
        found = None
        for subject, value in self.graph.subject_objects(RDFS.label):
            if str(value) != label:
                continue
            if any((subject, RDF.type, kind) in self.graph for kind in kinds):
                short = _short(str(subject))
                if device is not None:
                    try:
                        if self.device_of(short) != device:
                            continue
                    except ValueError:
                        continue
                if found is not None:
                    return None
                found = short
        return found

    def interface_label_is_known(self, label: str) -> bool:
        """True when `interface_iri_by_label` resolves this label to one individual."""
        return self.interface_iri_by_label(label) is not None

    #: What a platform accepts as an interface name. Every interface label the shipped
    #: graphs and lab states carry matches it -- `ethernet-1/1`, `ethernet-1/10.0`,
    #: `mgmt0`, `eth2`, `eth1.10`, `e1-30` -- and nothing that reads as prose does. The
    #: read tools hand an agent a disambiguated display string (`ethernet-1/30 @ leaf1`)
    #: and an agent that writes that back as a name must not have it rendered into a
    #: device command. Anchored with `\Z`, not `$`: Python's `$` also matches before a
    #: trailing newline, and `ethernet-1/1\n` would have split one command into two.
    INTERFACE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*\Z")

    @classmethod
    def is_interface_name(cls, text: str) -> bool:
        """Whether a bare string is spelled like an interface name.

        The emitters accept a literal where the ontology asks for a reference, because
        that is what agents actually write. Those literal paths need the same check as
        the reference paths or the guard only covers half the ways in.
        """
        return bool(text) and bool(cls.INTERFACE_NAME.match(text))

    def interface_name(self, iri: str) -> str | None:
        """Interface name behind an IRI, refusing anything a device would not accept.

        `interface_label` answers with whatever the graph says, which is right for a
        caller that only reports it. A caller building a command needs the stronger
        promise, because a name is a path into the device's configuration tree and a
        malformed one either fails loudly or, worse, addresses something else.
        """
        label = self.interface_label(iri)
        if label is None:
            return None
        if not self.INTERFACE_NAME.match(label):
            raise ValueError(
                f"{iri} is named {label!r}, which is not an interface name; a display "
                f"string written back as a name must not reach the device")
        return label

    def interface_label(self, iri: str) -> str | None:
        """Name the platform uses for an interface, e.g. `ethernet-1/1` or `bond0.100`.

        The label is authoritative: the IRI mangles dots and slashes out of the name
        (`:L3_firewall-interne_bond0_100`), so reconstructing it from the IRI would
        guess where the separator was.
        """
        label = self.graph.value(_expand(iri), RDFS.label)
        return str(label) if label else None

    def subnet_value(self, iri: str) -> str | None:
        """Prefix behind a :Subnet individual.

        baseV2 gives a subnet its value property, `:subnetPrefix`, and that is read
        first. The label, then the `Subnet_a_b_c_d_len` IRI shape, remain fallbacks
        for a subnet an agent created without one; a stated prefix that is not one is
        refused rather than passed over for the label.
        """
        stated = {str(value) for value in
                  self.graph.objects(_expand(iri), _expand(SUBNET_PREFIX))}
        if len(stated) > 1:
            raise ValueError(
                f"{iri} states {len(stated)} {SUBNET_PREFIX} values; the graph does not "
                "say which prefix it is")
        if stated:
            return stated.pop()
        label = self.graph.value(_expand(iri), RDFS.label)
        if label and "/" in str(label):
            return str(label).split()[0]
        name = iri.split("_", 1)[-1] if "_" in iri else ""
        parts = name.split("_")
        if len(parts) == 5 and all(p.isdigit() for p in parts):
            return f"{'.'.join(parts[:4])}/{parts[4]}"
        return None

    def route_sibling_hops(self, *, table: str, subnet: str) -> tuple[str, ...]:
        """Every static next hop this graph gives one destination in one table.

        iproute2 REPLACES a destination rather than adding a path to it, so a repair
        naming one leg of an ECMP route has to restate the others or they come off the
        device with nothing in the diff ever saying so. The graph models each leg as
        its own :Route, which is what makes the set recoverable here. Discard routes
        and non-static ones are left out: neither is a path, and the route emitter
        does not install them.
        """
        table_iri, subnet_iri = _expand(table), _expand(subnet)
        hops: set[str] = set()
        for route in self.graph.subjects(_expand(":routePartOfTable"), table_iri):
            if self.graph.value(route, _expand(":routeTargetSubnet")) != subnet_iri:
                continue
            protocol = self.graph.value(route, _expand(":routeProtocol"))
            if protocol is not None and str(protocol).lower() != "static":
                continue
            discard = self.graph.value(route, _expand(":routeDiscard"))
            if discard is not None and str(discard).lower() in {"true", "1"}:
                continue
            for hop in self.graph.objects(route, _expand(":routeNextHop")):
                address = self.address_value(_short(str(hop)))
                if not address:
                    # The same agent-written literal the route emitter tolerates.
                    text = str(hop).rsplit("#", 1)[-1].lstrip(":")
                    address = text if _IPV4_LITERAL.match(text) else None
                if address:
                    hops.add(address)
        return tuple(sorted(hops))

    def qos_classifier_band(self, *, interface: str, priority: str) -> tuple[str, ...]:
        """Labels of the classes whose classifier sits at one priority on one interface.

        A u32 filter can only be deleted by its priority band, so a band holding two
        classifiers cannot have one of them removed. HTB allows sibling classes to
        share a priority, and the class priority is what the filter is installed at,
        so this asks the graph whether the band is shared before anything is deleted.
        """
        labels: list[str] = []
        for rule in set(self.graph.subjects(_expand(":activatedOnL2"), _expand(interface))) | \
                set(self.graph.subjects(_expand(":activatedOnL3"), _expand(interface))):
            band = self.graph.value(rule, _expand(":setPriority"))
            if band is None or self.qos_value(_short(str(band))) != priority:
                continue
            matcher = self.graph.value(rule, _expand(":applyTo"))
            if matcher is None or self.discriminant_prefix(_short(str(matcher))) is None:
                continue  # no classifier of its own, so nothing in the band
            label = self.graph.value(rule, RDFS.label)
            if label:
                labels.append(str(label))
        return tuple(sorted(labels))

    def qos_value(self, iri: str) -> str | None:
        """Rate or priority behind a QoS value individual.

        `:rateValue` carries the bandwidth as the device writes it, and is where the
        value belongs: until the ontology had it the value lived only in rdfs:label,
        which is a display string and free to be reworded. The label is still read for
        graphs written before the property existed, and for :Priority, which has no
        value property of its own. The cos parser writes "N/A" for a guarantee tc did
        not print, and that spelling is a missing value, not a rate.
        """
        stated = set(self.graph.objects(_expand(iri), _expand(":rateValue")))
        if len(stated) > 1:
            raise ValueError(
                f"{iri} states {len(stated)} rate values; the graph does not say which "
                f"one the device enforces")
        for value in (next(iter(stated), None), self.graph.value(_expand(iri), RDFS.label)):
            if value is None:
                continue
            text = str(value)
            if text.upper() == "N/A":
                return None
            return text
        return None

    def discriminant_prefix(self, iri: str) -> str | None:
        """Source prefix a :Discriminant classifies on, or None when it names none.

        The cos parser writes "default" for the catch-all class the qdisc itself
        steers (it owns no filter) and "N/A" for a class whose filter is absent, so
        both read as "no classifier to emit" -- exactly like the label fallback that
        `_literal` would take, which is a display name here, not a match.
        """
        prefix = self.graph.value(_expand(iri), _expand(":disc_source_prefix"))
        if prefix is None or str(prefix).upper() in {"N/A", "DEFAULT"}:
            return None
        return str(prefix)

    #: What `:port_spec` carries for a matcher that constrains nothing. The graph
    #: states it explicitly -- see PortObjectRequiredShape -- so that a rule matching
    #: every port cannot be confused with one whose port was never extracted.
    ANY_PORT_SPEC = "0-65535"

    def port_object_value(self, iri: str) -> str | None:
        """Port span behind a :PortObject, or None when it constrains nothing.

        The counterpart of `address_object_value` on the port side, and it resolves
        through `:port_spec` for the same reason that one resolves through
        `:addr_prefix`: the label is a display name and reads "any".

        None for the unconstrained matcher, because that is what the backends take as
        "emit no port line". Returning "0-65535" instead would write a port range the
        operator never configured, and the rule would then differ from the graph it
        was built from on the very next diff.
        """
        # Read straight off the graph rather than through `_literal`, whose rdfs:label
        # fallback is right for an address and wrong here. A :Subnet genuinely carries
        # its CIDR in its label; a :PortObject's label is a display name ("any", "443"),
        # so a matcher missing its :port_spec -- which PortObjectRequiredShape forbids,
        # but the emitter writes to real devices -- would compile to `destination port
        # any`. Unconstrained is the safe reading of a matcher that states nothing.
        spec = self.graph.value(_expand(iri), _expand(":port_spec"))
        if spec is None or str(spec) == self.ANY_PORT_SPEC:
            return None
        return str(spec)

    def port_object_is_present(self, iri: str) -> bool:
        """Whether the reference resolves to anything at all in this graph.

        `port_object_value` returns None both for a matcher that STATES nothing and
        for a reference to NOWHERE, and the two must not read alike: the first is the
        pinned unconstrained reading, the second is a dangling reference whose silent
        acceptance would widen the rule to every port.
        """
        return any(True for _ in self.graph.predicate_objects(_expand(iri)))

    #: The address classes a firewall rule names as a native group rather than a
    #: prefix, with the group family each one is on the device.
    FIREWALL_GROUP_CLASSES = ((":AddressGroup", "address-group"),
                              (":NetworkGroup", "network-group"))

    def firewall_group(self, iri: str) -> str | None:
        """``group <family> <name>`` for a group individual, None for any other.

        baseV2 types a firewall group as both its group class and `:AddressObject`,
        with the members' prefix in `:addr_prefix`. A rule on the device names the
        group, not the prefix, so the matcher is the group reference; its name is
        the individual's one label.
        """
        subject = _expand(iri)
        families = [family for cls, family in self.FIREWALL_GROUP_CLASSES
                    if (subject, RDF.type, _expand(cls)) in self.graph]
        if not families:
            return None
        if len(families) > 1:
            raise ValueError(f"{iri} is typed as both an address group and a network group")
        labels = {str(label) for label in self.graph.objects(subject, RDFS.label)}
        if len(labels) != 1:
            raise ValueError(f"{iri} states {len(labels)} labels; a group has one name")
        token = f"group {families[0]} {labels.pop()}"
        if not FIREWALL_GROUP.match(token):
            raise ValueError(f"{iri} has no name a device group can carry: {token!r}")
        return token

    def address_object_value(self, iri: str) -> str | None:
        """Prefix or address behind an :AddressObject or a :Subnet.

        A firewall rule points at whichever of the three the graph modelled, so all
        three are tried rather than assuming one.
        """
        # `:AddressObject` carries its value in `:addr_prefix`
        # (ontologyMultiLayers.ttl:277); a matcher resolves through it rather than
        # through the label, which is a display name and may be "any".
        prefix = self._literal(iri, (":addr_prefix",))
        if prefix:
            return prefix
        for resolver in (self.subnet_value, self.address_value):
            value = resolver(iri)
            if value:
                return value
        return None

    def _literal(self, iri: str, predicates: tuple[str, ...]) -> str | None:
        subject = _expand(iri)
        for predicate in predicates:
            value = self.graph.value(subject, _expand(predicate))
            if value is not None:
                return str(value)
        label = self.graph.value(subject, RDFS.label)
        return str(label) if label else None

    # -- conventions ------------------------------------------------------------
    @property
    def has_structured_next_hop_inventory(self) -> bool:
        """Whether route/group evidence includes native prefix bindings."""
        return self._structured_nhg_inventory

    def observed_next_hop_groups(
            self, device: str) -> dict[str, tuple[str, ...]]:
        """Complete observed groups keyed by name; callers receive a copy."""
        return dict(self._groups_by_name.get(device, {}))

    def observed_route_group_names(
            self, device: str, prefix: str) -> tuple[str, ...]:
        """Every group running/state evidence binds to one native route seat."""
        return self._route_group_bindings.get(device, {}).get(prefix, ())

    def observed_group_names_for_hop(
            self, device: str, address: str) -> tuple[str, ...]:
        """All groups carrying an address, including valid shared-content groups."""
        return tuple(sorted(
            name for name, hops in self._groups_by_name.get(device, {}).items()
            if address in hops))

    def observed_group_is_ambiguous(self, device: str, name: str) -> bool:
        """Whether running/state reported conflicting complete content for a group."""
        return name in self._ambiguous_nhg_groups.get(device, frozenset())

    def observed_group_is_blackhole(self, device: str, name: str) -> bool:
        """Whether structured evidence explicitly marks the group as blackhole."""
        return name in self._blackhole_nhg_groups.get(device, frozenset())

    def route_next_hop_group_name(
            self, device: str, prefix: str,
            next_hops: tuple[str, ...], *,
            compiler_name=content_next_hop_group_name) -> str:
        """Project a complete native route seat onto one safe group identity.

        Full rendering and delta reconciliation both call this selector.  Native
        binding evidence wins only when its complete group content equals the requested
        hop set; otherwise a unique exact-content group may be reused.  An existing
        bound seat with no such identity is refused.  A genuinely new seat gets a
        deterministic content-addressed name, guarded against inventory collision.
        """
        requested = tuple(sorted(set(next_hops)))
        inventory = self.observed_next_hop_groups(device)
        bound = self.observed_route_group_names(device, prefix)
        if len(bound) > 1:
            raise ValueError(
                f"native route {prefix} on {device} has {len(bound)} conflicting "
                "group bindings in running/state evidence")
        if bound:
            name = bound[0]
            if name not in inventory:
                raise ValueError(
                    f"route binding names next-hop group {name!r}, but inventory has "
                    "no complete content for it")
            if self.observed_group_is_ambiguous(device, name):
                raise ValueError(
                    f"running/state evidence gives next-hop group {name!r} "
                    "conflicting complete content")

        exact = tuple(sorted(
            name for name, entries in inventory.items()
            if entries == requested
            and not self.observed_group_is_ambiguous(device, name)))
        if bound and bound[0] in exact:
            return bound[0]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise ValueError(
                f"requested next-hop set for {prefix} exactly matches multiple "
                f"observed groups {exact}, but no route binding disambiguates them")
        if bound:
            observed = tuple(sorted(inventory[bound[0]]))
            if set(requested) < set(observed):
                # The route's own next hops on the device are the requested ones and
                # more. A graph that dropped ECMP members reads exactly this way (the
                # SR Linux route parser reported one member per group before
                # 8c1d3e5), and so does an intent that removes a path; the graph alone
                # cannot tell them apart, so the compiler refuses instead of choosing.
                # The reason speaks in next hops, never in groups: a group is how
                # SR Linux stores a route's paths, the graph has no such node, and the
                # agent reads this text.
                raise ValueError(
                    f"existing route {prefix} on {device} goes through next hops "
                    f"{observed} on the device, and the graph names only {requested}: "
                    "a graph that omitted some of a route's next hops reads this way, "
                    "and it compiles once it names every one of them")
            # The requested set names a hop the route does not go through today, so
            # nothing here reads as a graph that dropped ECMP members: it is a change.
            # Other routes' groups do not count: one carrying the requested hops and
            # more was refused here until 2026-10-21, which named a group the graph
            # cannot show and turned a single-path repair away (E16
            # wrong_routing_table.m1). Fall through to the content-addressed compiler
            # group below -- the same group this selector already returns for this
            # hop set the moment the prefix happens to be unbound. It is built, never
            # mutated; the operator's bound group is only read; and rollback switches
            # the route back to it by name. Refusing here instead made SR Linux route
            # repair work only when the destination group already happened to exist
            # on the device.

        name = compiler_name(requested)
        if name in inventory:
            raise ValueError(
                f"content-addressed compiler group {name!r} collides with an "
                "inventory group carrying different or ambiguous content")
        return name

    def route_blackhole_group_name(self, device: str, prefix: str) -> str:
        """Project one discard route onto an explicitly blackhole native group."""
        inventory = self.observed_next_hop_groups(device)
        bound = self.observed_route_group_names(device, prefix)
        if len(bound) > 1:
            raise ValueError(
                f"native route {prefix} on {device} has {len(bound)} conflicting "
                "group bindings in running/state evidence")
        if bound:
            name = bound[0]
            if name not in inventory:
                raise ValueError(
                    f"route binding names next-hop group {name!r}, but inventory has "
                    "no complete content for it")
            if self.observed_group_is_ambiguous(device, name):
                raise ValueError(
                    f"running/state evidence gives next-hop group {name!r} "
                    "conflicting complete content")
            if self.observed_group_is_blackhole(device, name):
                return name
            # In next hops, not in the group's name: the agent reads this text, and
            # the graph has no group node to point it at.
            raise ValueError(
                f"route {prefix} on {device} forwards through next hops "
                f"{tuple(sorted(inventory[name]))} on the device, and the compiler "
                "does not turn a route the device forwards into a discard route")

        candidates = tuple(sorted(
            name for name in inventory
            if self.observed_group_is_blackhole(device, name)
            and not self.observed_group_is_ambiguous(device, name)))
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            raise ValueError(
                f"discard route {prefix} matches multiple observed blackhole groups "
                f"{candidates} without a native binding")
        name = "kgnet-blackhole"
        if name in inventory:
            raise ValueError(
                f"compiler blackhole group {name!r} collides with an inventory group")
        return name

    def next_hop_index(self, route_iri: str, address: str) -> int:
        """Position of a next hop inside its group.

        The shipped graphs give a route one next hop, so 1 is the answer there. A graph
        that models several orders them, and reading the position rather than assuming 1
        keeps a multi-hop group from collapsing onto a single entry.
        """
        hops = sorted(
            str(o) for o in self.graph.objects(_expand(route_iri), _expand(":routeNextHop")))
        # In delta mode this context spans both graphs, so a route whose hop changed
        # carries the old and the new one. Position is only meaningful when the route
        # genuinely has several hops in ONE graph, which a two-graph context cannot tell
        # apart, so anything ambiguous falls back to the single-hop answer rather than
        # writing the new hop into slot 2 of a group that has one entry.
        if len(hops) <= 1:
            return 1
        # baseV2 states a next hop as the address literal itself.
        matches = [i for i, hop in enumerate(hops, start=1) if hop == address]
        return matches[0] if len(matches) == 1 else 1

    def next_hop_group_name(self, device: str, next_hop: str) -> str:
        """Group name for a next hop, following the topology descriptor's template.

        A group the device already carries for this next hop wins over any name derived
        here: reusing it keeps the other hops in that group, and inventing a name creates
        a second, single-hop group beside the real one. Otherwise the descriptor's
        `static_next_hop_group_template: "to-{gateway}"` applies -- the shipped states
        name groups after the peer device (`to-leaf2`) -- and the address is used when
        the graph does not say who holds it.
        """
        existing = self._groups.get(device, {}).get(next_hop)
        if existing:
            return existing
        peer = self._peer_holding(next_hop)
        return self._template.format(gateway=peer or next_hop.replace(".", "-"))

    def next_hop_group_is_ours(self, device: str, next_hop: str) -> bool:
        """True when the group naming this hop does not already exist on the device.

        A group we mint has to be removed again on rollback or it outlives the route it
        was created for. A group the device already had must NOT be removed: other routes
        ride it, and deleting it would take them with it.
        """
        return not self.observed_group_names_for_hop(device, next_hop)

    def _peer_holding(self, address: str) -> str | None:
        for interface, value in self.interface_addresses():
            if value.split("/", 1)[0] == address:
                try:
                    owner = self.device_of(interface)
                except ValueError:
                    # An ambiguous third-party address must not abort naming a group;
                    # the caller falls back to the address itself.
                    continue
                if owner:
                    return owner
        return None
