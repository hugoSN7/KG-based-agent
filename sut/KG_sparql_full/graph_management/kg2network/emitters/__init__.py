"""Ontology class -> command emitter.

The diff is generic; the knowledge of "a :Route becomes a static-route line" lives
here, one module per class -- or per group of classes that configure the same thing, as
`interface` does for the three interface layers. Covering a new part of the ontology is a
new module plus a `register` call: no other file changes.

A class with no registered emitter is not an error. Its changes are reported as
Unrepresentable so the caller sees that the graph moved and the network did not.
"""
from __future__ import annotations

from .base import Emitter

_EMITTERS: dict[str, Emitter] = {}

#: Classes that describe the network without configuring anything: a chassis, a routing
#: table, a subnet, an address object exist so other individuals can point at them. They
#: are declared here rather than left unregistered so a full render reports them as
#: expected-silent instead of burying a genuine coverage gap among them.
#: `:FirewallRuleset` is deliberately NOT here: the ontology gives it
#: `:rulesetDefaultAction`, so a ruleset whose default flips from accept to drop is a
#: policy change that must reach the device. It has its own emitter (ruleset.py).
STRUCTURAL: frozenset[str] = frozenset({
    # `:Device` is baseV2's device (the base ontology's VM). Its one configured fact,
    # `:ipForwarding`, is routing_instance_reconcile's; every other changed fact of it
    # is still audited by name (compile._refuse_unrepresented_facts).
    ":PhysicalChassis", ":Device", ":NetworkOS",
    ":Routing_Table", ":Subnet", ":AddressObject", ":AddressGroup", ":NetworkGroup",
    # KNOWN GAP for `:Discriminant`: it carries policy through its relations (a
    # classifier's `:disc_source_prefix`), and structural means a membership move
    # compiles to ZERO commands with no warning. It stays here because its
    # memberships co-vary with node coverage, and a visible-gap veto would refuse
    # whole plans over a rebuild that merely read one device more. The exit is a
    # tc-filter membership emitter, tracked with the QoS work. `:VLANid` left this
    # set on 2026-09-03: vlan_reconcile.py owns its membership seat and judges each
    # move on live evidence, so coverage co-variance is scoped to changed claimants.
    # `:SecurityZone` left this set when the ontology gave a zone something of its own
    # to say. Everything else about it still lives on its members and VyOS creates the
    # zone node as a side effect of the first one, so a zone that states no
    # `:zoneDefaultAction` still compiles to nothing -- the emitter answers
    # NotConfiguration for exactly that case. What it does not do any more is swallow
    # the terminal action, which no member states and which decides whether traffic
    # nobody named is delivered.
    ":MACAddress",
    ":MlagId", ":MLAGDomain", ":Discriminant",
    # `:PortObject` is the port side of a rule matcher: the FirewallRule emitter reads
    # its `:port_spec` through the rule that names it, so the object itself configures
    # nothing -- the `:AddressObject` situation exactly. Without this entry, a port
    # appearing in only one graph vetoes the whole plan as Unrepresentable.
    ":PortObject",
    # QoS value objects: a :TransmitRate, :Priority or :ShapingRate exists so a
    # :QoSRule can point at it, and the QoSRule emitter reads the values through the
    # rule that names them -- the `:PortObject` situation again. Left unregistered
    # they would veto every plan whose rebuild touched a rate label. `:QoSProtocol`
    # is declared by the ontology but emitted by no generator; listed so its first
    # appearance cannot veto a plan either. `:Discriminant` stays above with its
    # KNOWN GAP note (its exit is a tc-filter membership emitter).
    ":TransmitRate", ":Priority", ":ShapingRate", ":QoSProtocol",
    # Process and service markers. The parsers HARDCODE their process lists
    # (ForwardingL2 for a switch, TrafficFiltering for a firewall), so the marker maps
    # to no command on any platform: a marker differing between two graphs is node
    # coverage or a side effect of covered facts, never a repair, and must not veto a
    # plan. Forwarding itself is no marker in baseV2 but the device's `:ipForwarding`.
    # `:DNSService` is a pure referent: it is read off a DHCP option or off the
    # sockets bind listens on, and no device command creates it -- the repairable
    # facts are the DHCP server option that names it and the server's own address.
    ":ForwardingL2", ":NetworkProcess", ":TrafficFiltering", ":DNSService",
    # Observed-state containers: their contents are learned, not configured, and the
    # factKind filter already drops the entries; the containers themselves would
    # otherwise surface as a coverage gap that no emitter should ever fill.
    ":MACTable", ":ARPTable", ":MACTableEntry", ":ARPEntry",
    # The packet-level vocabulary (:Frames, :Packets, :NetworkFlow, :TCPSession, :UDPFlow,
    # :Port) is no longer in the base ontology: it describes traffic, not configuration,
    # and lives in the dataplane_network_management variant (ontology of 2026-09-07).
})


def is_structural(classes: frozenset[str]) -> bool:
    return bool(classes & STRUCTURAL)


def register(ontology_class: str, emitter: Emitter) -> None:
    _EMITTERS[ontology_class] = emitter


def emitter_for(classes: frozenset[str]) -> tuple[str, Emitter] | None:
    """First registered emitter matching any of an individual's classes.

    Individuals carry both their own class and `owl:NamedIndividual`, and some carry
    several, so this matches on the set rather than on a single type.
    """
    for cls in sorted(classes):
        emitter = _EMITTERS.get(cls)
        if emitter is not None:
            return cls, emitter
    return None


def covered_classes() -> tuple[str, ...]:
    return tuple(sorted(_EMITTERS))


from . import interface as _interface  # noqa: E402  (registers on import)
from . import route as _route  # noqa: E402
from . import address as _address  # noqa: E402
from . import firewall as _firewall  # noqa: E402
from . import ruleset as _ruleset  # noqa: E402
from . import qos as _qos  # noqa: E402
from . import zone_pair as _zone_pair  # noqa: E402
from . import hook_policy as _hook_policy  # noqa: E402
from . import zone as _zone  # noqa: E402
