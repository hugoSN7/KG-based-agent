"""Reconcile complete route graphs by their native ``(target, prefix)`` seats.

The RDF model may use one Route individual per path, while Linux and SR Linux
replace a whole destination at once.  Projecting both complete graphs first keeps
unchanged ECMP legs in the mutation, makes IRI churn a no-op, and lets SR Linux
next-hop groups be prepared and released with exact lifecycle compensation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import ipaddress
import shlex
from typing import Mapping, TypeAlias

from .backends import backend_for
from .context import GraphContext, _expand, content_next_hop_group_name
from .diff import _individuals, _short
from .emitters.route import (CLASS as ROUTE_CLASS, DISCARD, NEXT_HOP,
                             PART_OF_TABLE, PROTOCOL, TARGET_SUBNET,
                             RouteEmitter, _hop_address)
from .model import (Change, ChangeKind, Delta, NativeCommit, NativeMutation,
                    NativeSeat, Unrepresentable)
from .order import NEXT_HOP_GROUP, ROUTING
from .registry import DERIVED, METADATA, role_of


#: The one network instance every static-route command this compiler emits
#: writes: `network-instance default` on SR Linux, the main table on Linux and
#: VyOS.  A :Routing_Table that states no :vrfName is that instance -- both the
#: RML generator and every parser spell it "default".
DEFAULT_INSTANCE = "default"
VRF_NAME = ":vrfName"


@dataclass(frozen=True, order=True)
class RouteSeat:
    target: str
    prefix: str
    #: The routing instance the destination lives in.  A native route seat is
    #: (device, instance, prefix): the generator gives one VM one :Routing_Table
    #: per VRF for exactly that reason, and a seat that dropped the instance
    #: merged two tables' routes to one prefix into a single destination whose
    #: next hops were the union of both.
    vrf: str = DEFAULT_INSTANCE


#: Protocols whose routes the device derives from its own interface state; a next
#: hop or discard authored on one of them cannot come from any interface fact.
INTERFACE_DERIVED_PROTOCOLS = frozenset({"connected", "local", "host"})
#: The metric and preference a platform gives a static route it was handed
#: without either: what the device reads back after `static_route()` is applied,
#: since no backend command spells them. A static route carrying exactly these
#: is restating the command's outcome, not authoring a rank; any other value is
#: an authored claim the seat would silently omit and stays owed by name. Only
#: the platforms measured on a lab are listed: an unlisted kind grants nothing.
STATIC_ROUTE_DEFAULTS: dict[str, dict[str, str]] = {
    "nokia_srlinux": {":routeMetric": "1", ":routePreference": "5"},
}


@dataclass(frozen=True)
class RouteValue:
    discard: bool
    next_hops: tuple[str, ...]


NativeLeaf: TypeAlias = tuple[tuple[str, ...], str | None]
NativeLeaves: TypeAlias = tuple[NativeLeaf, ...]
_VIA_FAMILIES = frozenset({"inet", "inet6", "mpls", "bridge", "link"})
#: Linux discard rows whose whole native identity can be ``TYPE PREFIX``: the kernel
#: drops the packet (blackhole) or answers it unreachable or prohibited.  Written that
#: way, each turns into a forwarding row and back with no option to carry.  `throw` is
#: not one: it continues the lookup in the next table, and stays refused.
_LINUX_PLAIN_DISCARDS = frozenset({"blackhole", "prohibit", "unreachable"})


@dataclass(frozen=True)
class LinuxRouteNativeValue:
    """Complete normalized ``ip -o route`` row for one destination seat."""

    value: RouteValue
    # Tokens after ``ip route replace``.  Keeping tokens instead of a graph-shaped
    # reconstruction preserves dev/metric/onlink/weight and every other iproute2
    # option the running kernel reported.
    tokens: tuple[str, ...]
    # ``ip route show`` may append operational/output-only words which ``replace``
    # cannot consume.  Such a row still proves occupancy, but cannot be a rollback
    # preimage for a destructive transition.
    replayable: bool = True
    # The RDF route handled here is static.  A kernel/dynamic row with the same hops is
    # an occupied different seat, not an identical static preimage.
    static_compatible: bool = True
    # The IPv4 addresses (CIDR) the row's ``dev`` interface held in the same capture
    # (``ip -o -4 addr show``).  None when the row names no ``dev`` or the addresses
    # were not read: a new gateway can then not be shown to be on that link.
    dev_addresses: tuple[str, ...] | None = None


@dataclass(frozen=True)
class VyOSRouteNativeValue:
    """Complete leaf set below ``protocols static route <prefix>``."""

    value: RouteValue
    leaves: NativeLeaves


@dataclass(frozen=True)
class SRLinuxNextHopNativeValue:
    """One exact indexed member of an SR Linux next-hop group."""

    index: str
    address: str
    leaves: NativeLeaves


@dataclass(frozen=True)
class SRLinuxNextHopGroupNativeValue:
    """Complete group identity, member indexes/options, and opaque leaves."""

    name: str
    blackhole: bool
    next_hops: tuple[SRLinuxNextHopNativeValue, ...]
    leaves: NativeLeaves

    @property
    def addresses(self) -> tuple[str, ...]:
        return tuple(sorted(member.address for member in self.next_hops))


@dataclass(frozen=True)
class SRLinuxRouteNativeValue:
    """Complete route subtree and the complete group to which it is bound."""

    value: RouteValue
    leaves: NativeLeaves
    group: SRLinuxNextHopGroupNativeValue


RouteNativeOccupant: TypeAlias = (
    LinuxRouteNativeValue | VyOSRouteNativeValue | SRLinuxRouteNativeValue
)


def describe_occupant(observed: RouteNativeOccupant) -> str:
    """Spell a live route occupant the way its platform reports it.

    A refusal that only says "occupied" sends the reader back to the device; naming
    the occupant lets the graph author see whether the seat holds a kernel or DHCP
    row, or a static route with other or more next hops. An SR Linux route is told
    by its next hops, not by the group that stores them: the agent reads this text,
    and the graph has no group node to point it at.
    """
    if isinstance(observed, LinuxRouteNativeValue):
        row = "ip route " + " ".join(observed.tokens)
        if not observed.static_compatible:
            # The row's own `proto` token names the installer; the tokens are
            # the device's, so nothing beyond them is asserted.
            tokens = list(observed.tokens)
            proto = (tokens[tokens.index("proto") + 1]
                     if "proto" in tokens and tokens.index("proto") + 1 < len(tokens)
                     else None)
            installer = f"protocol {proto}" if proto else "a non-static protocol"
            return f"row {row!r} installed by {installer} (not a static route)"
        return f"static row {row!r}"
    if isinstance(observed, VyOSRouteNativeValue):
        leaves = ", ".join(
            "/".join(path) + (f" {value}" if value is not None else "")
            for path, value in observed.leaves)
        return f"static route leaves [{leaves}]"
    group = observed.group
    if group.blackhole:
        return "discard route"
    return f"route through next hops {group.addresses}"


def ecmp_leg_hint(observed: RouteNativeOccupant, requested: RouteValue) -> str:
    """Name the legs the live route carries beyond what the graph states.

    A live hop set that is a strict superset of the requested one is what a graph
    that dropped ECMP members looks like (the SR Linux route parser reported one
    member per group before 8c1d3e5); it is also what an intent that removes a leg
    looks like. The compiler cannot tell the two apart from the graph alone, so the
    refusal names the legs instead of choosing.
    """
    if requested.discard or observed.value.discard:
        return ""
    if isinstance(observed, LinuxRouteNativeValue) and not observed.static_compatible:
        # A row another protocol installed stays a different seat however many
        # legs the graph names; the occupant description already says so.
        return ""
    extra = tuple(sorted(set(observed.value.next_hops) - set(requested.next_hops)))
    if not extra or not set(requested.next_hops) <= set(observed.value.next_hops):
        return ""
    return (f"; the live route carries {len(extra)} more leg(s) {extra} than the "
            "graph states: a graph that omitted ECMP members reads this way, and "
            "it compiles as a native no-op only once it names every leg; an intent "
            "that removes a leg needs the complete live hop set as its source")


@dataclass(frozen=True, order=True)
class SRLinuxNextHopGroupSeat:
    target: str
    name: str


@dataclass(frozen=True)
class RouteNativeEvidence:
    """Authoritative live state for route seats touched by a graph delta.

    A route key mapped to ``None`` proves that destination seat vacant.  A missing
    key means unknown.  SR Linux group snapshots are complete only for targets in
    ``complete_srl_group_targets``; absence from a complete snapshot proves a group
    name vacant, while absence from an incomplete snapshot proves nothing.
    """

    routes: Mapping[RouteSeat, RouteNativeOccupant | None] = field(
        default_factory=dict)
    srl_groups: Mapping[
        SRLinuxNextHopGroupSeat, SRLinuxNextHopGroupNativeValue
    ] = field(default_factory=dict)
    complete_srl_group_targets: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RouteRecord:
    owner: str
    classes: tuple[str, ...]
    seat: RouteSeat
    value: RouteValue


@dataclass(frozen=True)
class MergedRoute:
    seat: RouteSeat
    value: RouteValue
    owners: frozenset[str]


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    seat: RouteSeat | None
    target: str | None
    why: str


@dataclass
class Projection:
    routes: dict[str, RouteRecord]
    issues: list[ProjectionIssue]
    #: Non-static routes, by owner: (classes, protocol). They project no seat, but a
    #: change to one must still be refused by name rather than vanish from the plan.
    skipped: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)


@dataclass
class RouteReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


class PlanningFailure(Exception):
    """A planning failure with the precise RDF owners which made it fail."""

    def __init__(self, owners: frozenset[str], why: str) -> None:
        super().__init__(why)
        self.owners = frozenset(owners)


def _project(ctx: GraphContext) -> Projection:
    individuals, _ignored = _individuals(ctx.graph)
    routes: dict[str, RouteRecord] = {}
    issues: list[ProjectionIssue] = []
    skipped: dict[str, tuple[tuple[str, ...], str]] = {}

    for iri, individual in sorted(individuals.items()):
        if ROUTE_CLASS not in individual.classes:
            continue
        classes = tuple(sorted(individual.classes))
        seat: RouteSeat | None = None
        device: str | None = None
        device_error: Exception | None = None
        try:
            protocols = individual.values(PROTOCOL)
            if len(protocols) > 1:
                raise ValueError(
                    f"{iri} states {len(protocols)} route protocols; one native "
                    "route cannot be static and non-static at once")
            if protocols and str(protocols[0]).lower() != "static":
                # Connected/local routes are consequences of interface state.  The
                # legacy emitter deliberately produces no command for them too.
                skipped[iri] = (classes, str(protocols[0]))
                continue

            # Resolve ownership first so even a prefix-cardinality failure retains
            # its partial target for fail-closed impact analysis.  Do not surface an
            # ownership failure yet: a missing/ambiguous destination is the more
            # direct defect and should remain the diagnostic when both are broken.
            try:
                device = ctx.device_of(iri)
            except Exception as exc:
                device_error = exc
            targets = individual.values(TARGET_SUBNET)
            if len(targets) != 1:
                raise ValueError(
                    f"{iri} states {len(targets)} destination subnets; one native "
                    "route requires exactly one prefix")
            if device_error is not None:
                raise device_error
            if device is None:
                raise ValueError(f"no device owns {iri}")
            if backend_for(ctx.kind_of(device)) is None:
                raise ValueError(
                    f"no backend for platform {ctx.kind_of(device)!r}")
            instances = {
                str(table.value(VRF_NAME) or DEFAULT_INSTANCE)
                for table in (individuals.get(_short(value))
                              for value in individual.values(PART_OF_TABLE))
                if table is not None
            }
            if len(instances) > 1:
                raise ValueError(
                    f"{iri} is stated in routing instances "
                    f"{tuple(sorted(instances))}; one native route lives in "
                    "exactly one instance")
            vrf = instances.pop() if instances else DEFAULT_INSTANCE
            seat = RouteSeat(
                device, RouteEmitter._prefix(individual, ctx), vrf)
            if vrf != DEFAULT_INSTANCE:
                # The seat is built before the refusal so fail-closed impact
                # analysis still knows which destination was at stake.  No
                # backend command this reconciler emits names an instance --
                # SR Linux writes `network-instance default` and the others the
                # main table -- so a route in another instance has no reachable
                # native seat here, and merging it into the default one would
                # install its hops as extra legs of a route it does not belong to.
                raise ValueError(
                    f"{iri} is in routing instance {vrf!r}; every static-route "
                    "command this compiler emits writes the "
                    f"{DEFAULT_INSTANCE!r} instance")

            discards = individual.values(DISCARD)
            if len(discards) > 1:
                raise ValueError(
                    f"{iri} states {len(discards)} discard values; expected one")
            discard = False
            if discards:
                lexical = str(discards[0]).lower()
                if lexical not in {"true", "false", "1", "0"}:
                    raise ValueError(
                        f"{iri} carries invalid routeDiscard {discards[0]!r}")
                discard = lexical in {"true", "1"}

            hops: set[str] = set()
            for value in individual.values(NEXT_HOP):
                address = _hop_address(value, ctx)
                if address is None:
                    raise ValueError(
                        f"{iri} has no resolvable address for next hop {value!r}")
                hops.add(address)
            if not discard and not hops:
                raise ValueError(
                    f"{iri} has neither a next-hop nor discard disposition")

            routes[iri] = RouteRecord(
                owner=iri,
                classes=classes,
                seat=seat,
                value=RouteValue(discard, tuple(sorted(hops))),
            )
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, classes, seat, device,
                f"{type(exc).__name__}: {exc}"))
    return Projection(routes, issues, skipped)


def _reduce(records: dict[str, RouteRecord]) -> tuple[
        dict[RouteSeat, MergedRoute],
        list[tuple[RouteSeat, tuple[RouteRecord, ...]]]]:
    grouped: dict[RouteSeat, list[RouteRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.seat].append(record)

    merged: dict[RouteSeat, MergedRoute] = {}
    conflicts: list[tuple[RouteSeat, tuple[RouteRecord, ...]]] = []
    for seat, claims in sorted(grouped.items()):
        has_discard = any(claim.value.discard for claim in claims)
        hops = tuple(sorted({hop for claim in claims
                             for hop in claim.value.next_hops}))
        if has_discard and hops:
            conflicts.append((seat, tuple(claims)))
            continue
        merged[seat] = MergedRoute(
            seat=seat,
            value=RouteValue(has_discard, hops),
            owners=frozenset(claim.owner for claim in claims),
        )
    return merged, conflicts


def _device_addressing(ctx: GraphContext, device: str) -> tuple[
        dict[str, str], tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]]:
    """The device's own addresses (address -> interface) and the subnets they sit in.

    Read from the graph alone -- the `:interfaceAddress` of every L3 interface the
    device manages, whose network is the connected subnet -- so the answer is the same
    on every platform.
    """
    own: dict[str, str] = {}
    connected: set[ipaddress.IPv4Network | ipaddress.IPv6Network] = set()
    for interface, value in ctx.interface_addresses():
        try:
            owner = ctx.device_of(interface)
        except ValueError:
            continue
        if owner != device:
            continue
        try:
            address = ipaddress.ip_interface(value)
        except ValueError:
            continue
        own[str(address.ip)] = ctx.interface_label(interface) or interface
        connected.add(address.network)
    return own, tuple(sorted(connected, key=str))


def _next_hop_refusal(seat: RouteSeat, hop: str, own: dict[str, str],
                      connected: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
                      ) -> str | None:
    """Why ``hop`` cannot be a next hop of ``seat``, or None.

    A next hop is the address of a neighbour on a subnet the device is connected
    to. Two edits break that on every platform alike, and the graph alone shows
    both: the device's own address (E16 kg_layer wrong_routing_table.m1 named
    leaf2's 10.255.0.5 for spine1's, and SR Linux accepted the route), and an
    address on none of its subnets. The subnet is the device's, not the route's
    exit interface: one Route node may carry every next hop of an ECMP route
    under a single :routeExitInterface, and compiles that way.
    """
    if hop in own:
        return (f"next hop {hop} of route {seat.prefix} on {seat.target} is an "
                f"address of {seat.target} itself, on {own[hop]}: a next hop is the "
                f"address of a neighbour on a subnet {seat.target} is connected to")
    try:
        address = ipaddress.ip_address(hop)
    except ValueError:
        return None
    same_family = [network for network in connected if network.version == address.version]
    if same_family and not any(address in network for network in same_family):
        return (f"next hop {hop} of route {seat.prefix} on {seat.target} is on none "
                f"of the subnets {seat.target} is connected to "
                f"({', '.join(str(network) for network in same_family)}): a next hop "
                "is the address of a neighbour on one of them")
    return None


def _unrepresentable(change_by_iri: dict[str, Change], owner: str,
                     classes: tuple[str, ...], why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=(tuple(sorted(change.subject.classes)) if change else classes),
        kind=(change.kind.value if change else "modified"),
        why=why,
    )


def _owners(old: MergedRoute | None,
            new: MergedRoute | None) -> frozenset[str]:
    return ((old.owners if old else frozenset())
            | (new.owners if new else frozenset()))


def _join_native(tokens: tuple[str, ...] | list[str]) -> str:
    """Quote observed native tokens without ever re-interpreting shell syntax."""
    if not tokens or any(not token or "\n" in token or "\r" in token or "\0" in token
                         for token in tokens):
        raise ValueError("native route evidence contains an unsafe or empty CLI token")
    return shlex.join(list(tokens))


def _linux_restore(native: LinuxRouteNativeValue) -> str:
    if not native.replayable:
        raise ValueError(
            "complete Linux route row contains output-only or unsupported tokens and "
            "is not exactly replayable with ip route replace")
    return f"ip route replace {_join_native(native.tokens)}"


def _linux_dev_only(native: LinuxRouteNativeValue) -> str | None:
    """The interface of a ``PREFIX via ADDRESS dev IF`` row, or None for any other row.

    It is how the kernel lists a gateway route nothing else was set on, so a route
    written ``ip route replace PREFIX via ADDRESS`` reads back in this form.
    """
    tokens = native.tokens
    if len(native.value.next_hops) == 1 and len(tokens) == 5 \
            and tokens[1:4] == ("via", native.value.next_hops[0], "dev"):
        return tokens[4]
    return None


def _on_link(address: str, held: tuple[str, ...]) -> bool:
    hop = ipaddress.ip_address(address)
    return any(hop in ipaddress.ip_interface(cidr).network for cidr in held)


def _linux_retarget(native: LinuxRouteNativeValue,
                    target: RouteValue) -> str:
    """Retarget a complete iproute2 row while retaining its native options.

    A compact one-hop row may change identity when it is the minimal ``PREFIX via
    ADDRESS`` form, or ``PREFIX via ADDRESS dev IF`` with one new gateway on IF's own
    link: ``dev`` is then kept and nothing is guessed.  In a multipath row every
    unchanged leg retains its full ``dev/weight/onlink/...`` suffix.  A new leg is a
    bare ``nexthop via`` member: the graph supplies no old-to-new leg correspondence,
    so donating a removed leg's opaque options would be an unsupported guess.
    """
    if not native.replayable:
        return _linux_restore(native)  # raises the precise replayability diagnostic
    tokens = list(native.tokens)
    if native.value.discard != target.discard:
        prefix: str | None = None
        if native.value.discard:
            if len(tokens) == 2 and tokens[0] in _LINUX_PLAIN_DISCARDS:
                prefix = tokens[1]
        elif len(tokens) == 3 and len(native.value.next_hops) == 1 \
                and tokens == [tokens[0], "via", native.value.next_hops[0]]:
            prefix = tokens[0]
        if prefix is None:
            raise ValueError(
                "route changes between discard and forwarding, but only a minimal "
                "blackhole/prefix-via row can change disposition without guessing "
                "how to carry opaque native options")
        if target.discard:
            return f"ip route replace {_join_native(['blackhole', prefix])}"
        rendered = [prefix]
        if len(target.next_hops) == 1:
            rendered.extend(("via", target.next_hops[0]))
        else:
            for address in target.next_hops:
                rendered.extend(("nexthop", "via", address))
        return f"ip route replace {_join_native(rendered)}"
    if target.discard:
        return _linux_restore(native)

    markers = [index for index, token in enumerate(tokens) if token == "nexthop"]
    if not markers:
        vias = [index for index, token in enumerate(tokens) if token == "via"]
        if len(vias) != 1 or vias[0] + 1 >= len(tokens):
            raise ValueError("complete Linux route preimage has no unique via token")
        minimal = (len(native.value.next_hops) == 1
                   and tokens == [tokens[0], "via", native.value.next_hops[0]])
        device = None if minimal else _linux_dev_only(native)
        if not minimal and (device is None or native.dev_addresses is None
                            or len(target.next_hops) != 1):
            raise ValueError(
                "a compact Linux next-hop identity cannot change while preserving "
                "dev/metric/onlink or other opaque options without an old-to-new "
                "child correspondence")
        if device is not None:
            assert native.dev_addresses is not None
            gateway = target.next_hops[0]
            if not _on_link(gateway, native.dev_addresses):
                held = ", ".join(native.dev_addresses) or "no IPv4 address"
                raise ValueError(
                    f"gateway {gateway} is not on the link of dev {device}, which holds "
                    f"{held}: route {tokens[0]} keeps its dev when its next hop "
                    "changes, and the kernel refuses a gateway off that link")
            rendered = [tokens[0], "via", gateway, "dev", device]
            return f"ip route replace {_join_native(rendered)}"
        rendered = [tokens[0]]
        if len(target.next_hops) == 1:
            rendered.extend(("via", target.next_hops[0]))
        else:
            for address in target.next_hops:
                rendered.extend(("nexthop", "via", address))
        return f"ip route replace {_join_native(rendered)}"

    head = tokens[:markers[0]]
    segments: list[list[str]] = []
    for position, marker in enumerate(markers):
        end = markers[position + 1] if position + 1 < len(markers) else len(tokens)
        segment = tokens[marker:end]
        vias = [index for index, token in enumerate(segment) if token == "via"]
        if len(vias) != 1 or vias[0] + 1 >= len(segment):
            raise ValueError("complete Linux multipath member has no unique via token")
        segments.append(segment)

    by_address: dict[str, list[str]] = {}
    for segment in segments:
        via = segment.index("via")
        address_index = via + 1
        if segment[address_index] in _VIA_FAMILIES:
            address_index += 1
        if address_index >= len(segment):
            raise ValueError("complete Linux multipath member has no via address")
        address = segment[address_index]
        if address in by_address:
            raise ValueError(
                "duplicate Linux next-hop addresses cannot be paired with exact "
                "per-leg rollback options")
        by_address[address] = segment
    rendered: list[str] = []
    for address in target.next_hops:
        segment = list(by_address.get(address) or
                       ["nexthop", "via", address])
        rendered.extend(segment)
    if len(target.next_hops) == 1 and len(head) == 1 \
            and rendered == ["nexthop", "via", target.next_hops[0]]:
        return f"ip route replace {_join_native(head + rendered[1:])}"
    return f"ip route replace {_join_native(head + rendered)}"


def _leaf_commands(base: tuple[str, ...], leaves: NativeLeaves) -> tuple[str, ...]:
    commands = []
    for path, value in leaves:
        tokens = base + path + ((value,) if value is not None else ())
        commands.append(_join_native(tokens))
    return tuple(commands)


def _vyos_restore(seat: RouteSeat,
                  native: VyOSRouteNativeValue) -> tuple[str, ...]:
    return _leaf_commands(
        ("set", "protocols", "static", "route", seat.prefix), native.leaves)


def _vyos_target_leaves(native: VyOSRouteNativeValue,
                        target: RouteValue) -> NativeLeaves:
    disposition = {"next-hop", "blackhole", "reject"}
    preserved = [leaf for leaf in native.leaves
                 if not leaf[0] or leaf[0][0] not in disposition]
    if target.discard:
        preserved.append((("blackhole",), None))
    else:
        for address in target.next_hops:
            same_member = [leaf for leaf in native.leaves
                           if len(leaf[0]) >= 2
                           and leaf[0][0] == "next-hop"
                           and leaf[0][1] == address]
            preserved.extend(same_member or [(("next-hop", address), None)])
    return tuple(sorted(set(preserved), key=lambda leaf: (leaf[0], leaf[1] or "")))


def _srl_route_sets(seat: RouteSeat, leaves: NativeLeaves) -> tuple[str, ...]:
    return _leaf_commands(
        ("set", "/", "network-instance", "default", "static-routes", "route",
         seat.prefix), leaves)


def _srl_group_sets(name: str,
                    native: SRLinuxNextHopGroupNativeValue) -> tuple[str, ...]:
    if native.name != name:
        raise ValueError(
            f"native next-hop-group evidence names {native.name!r}, not {name!r}")
    return _leaf_commands(
        ("set", "/", "network-instance", "default", "next-hop-groups", "group",
         name), native.leaves)


def _linux_line(backend, seat: RouteSeat,
                route: MergedRoute | None) -> str:
    if route is None:
        return backend.delete_static_route(prefix=seat.prefix)
    if route.value.discard:
        return backend.static_route(
            prefix=seat.prefix, next_hop=None, discard=True, group=None)
    line = backend.multipath_route(
        prefix=seat.prefix, next_hops=route.value.next_hops)
    if line is None:
        raise ValueError(f"Linux route {seat.prefix} has no next hops")
    return line


def _vyos_install(backend, seat: RouteSeat,
                  route: MergedRoute) -> tuple[str, ...]:
    if route.value.discard:
        return (backend.static_route(
            prefix=seat.prefix, next_hop=None, discard=True, group=None),)
    return tuple(backend.static_route(
        prefix=seat.prefix, next_hop=hop, discard=False, group=None)
        for hop in route.value.next_hops)


def _vyos_transition(backend, seat: RouteSeat,
                     old: MergedRoute | None,
                     new: MergedRoute | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    delete = backend.delete_static_route(prefix=seat.prefix)

    def side(source: MergedRoute | None,
             target: MergedRoute | None) -> tuple[str, ...]:
        if target is None:
            return (delete,)
        install = _vyos_install(backend, seat, target)
        # A replacement must clear every old leaf, including unknown ordering of
        # next-hop and blackhole leaves.  Creation starts from an absent seat.
        return ((delete,) + install) if source is not None else install

    return side(old, new), side(new, old)


def _generic_mutation(seat: RouteSeat, old: MergedRoute | None,
                      new: MergedRoute | None, ctx_before: GraphContext,
                      ctx_after: GraphContext,
                      native: RouteNativeOccupant | None) -> NativeMutation:
    old_kind = ctx_before.kind_of(seat.target) if old else None
    new_kind = ctx_after.kind_of(seat.target) if new else None
    if old_kind and new_kind and old_kind != new_kind:
        raise ValueError(
            f"route {seat.prefix} changes platform from {old_kind} to {new_kind}")
    kind = new_kind or old_kind
    backend = backend_for(kind)
    if backend is None:
        raise ValueError(f"no backend for platform {kind!r}")

    if kind == "linux":
        if old is None:
            forward = (_linux_line(backend, seat, new),)
            rollback = (_linux_line(backend, seat, None),)
        else:
            if not isinstance(native, LinuxRouteNativeValue):
                raise ValueError("complete Linux route preimage is unavailable")
            forward = ((_linux_retarget(native, new.value),) if new is not None
                       else (_linux_line(backend, seat, None),))
            rollback = (_linux_restore(native),)
    elif kind in {"vyos", "vyosnetworks_vyos"}:
        delete = backend.delete_static_route(prefix=seat.prefix)
        if old is None:
            assert new is not None
            forward = _vyos_install(backend, seat, new)
            rollback = (delete,)
        else:
            if not isinstance(native, VyOSRouteNativeValue):
                raise ValueError("complete VyOS route subtree preimage is unavailable")
            restore = _vyos_restore(seat, native)
            if new is None:
                forward, rollback = (delete,), restore
            else:
                target = _leaf_commands(
                    ("set", "protocols", "static", "route", seat.prefix),
                    _vyos_target_leaves(native, new.value))
                forward, rollback = (delete,) + target, (delete,) + restore
    else:
        raise ValueError(
            f"native route reconciliation is not modelled for {kind!r}")
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("static-route", (seat.prefix,)),
        forward=forward,
        rollback=rollback,
        reason=f"reconcile the complete static route to {seat.prefix}",
        order=_route_transition_order(old, new),
        provenance=_owners(old, new),
    )


def _route_transition_order(old: object | None, new: object | None) -> int:
    """Install a destination target before releasing its source target.

    ANI records only successfully committed groups and rolls those groups back in
    reverse order.  The adjacent bands therefore make a cross-device move exact:
    target install (29), in-place transition (30), source release (31).
    """
    if old is None:
        return ROUTING - 1
    if new is None:
        return ROUTING + 1
    return ROUTING


@dataclass(frozen=True)
class GroupSpec:
    name: str
    entries: tuple[str, ...]
    blackhole: bool
    operator_owned: bool

    @property
    def content(self) -> tuple[bool, tuple[str, ...]]:
        return self.blackhole, self.entries


@dataclass(frozen=True)
class RouteBinding:
    route: MergedRoute
    group: GroupSpec


@dataclass(frozen=True)
class GroupUse:
    spec: GroupSpec
    owners: frozenset[str]
    seats: frozenset[RouteSeat]


@dataclass(frozen=True)
class GroupIssue:
    name: str | None
    owners: frozenset[str]
    why: str


@dataclass
class SRProjection:
    routes: dict[RouteSeat, RouteBinding]
    groups: dict[str, GroupUse]
    issues: list[GroupIssue]


def _compiler_group_name(entries: tuple[str, ...]) -> str:
    """Stable, platform-safe identity shared by every route with this hop set."""
    return content_next_hop_group_name(entries)


def _observed_groups(ctx: GraphContext, target: str) -> dict[str, tuple[str, ...]]:
    return ctx.observed_next_hop_groups(target)


def _observed_spec(ctx: GraphContext, target: str, name: str, *,
                   blackhole: bool = False) -> GroupSpec:
    inventory = _observed_groups(ctx, target)
    if name not in inventory:
        raise ValueError(
            f"route binding names next-hop group {name!r}, but inventory has no "
            "complete content for it")
    if ctx.observed_group_is_ambiguous(target, name):
        raise ValueError(
            f"running/state evidence gives next-hop group {name!r} conflicting "
            "complete content")
    return GroupSpec(name, inventory[name], blackhole, True)


def _legacy_source_group(route: MergedRoute, ctx: GraphContext) -> GroupSpec:
    """Best available preimage for callers which still supply address-only evidence."""
    seat, value = route.seat, route.value
    inventory = _observed_groups(ctx, seat.target)
    if value.discard:
        name = "kgnet-blackhole"
        if name in inventory:
            raise ValueError(
                f"compiler blackhole group {name!r} collides with an inventory group")
        return GroupSpec(name, (), True, False)

    name = ctx.route_next_hop_group_name(
        seat.target, seat.prefix, value.next_hops,
        compiler_name=_compiler_group_name)
    if name in inventory:
        return _observed_spec(ctx, seat.target, name)
    return GroupSpec(name, value.next_hops, False, False)


def _source_group_for(route: MergedRoute, ctx: GraphContext) -> GroupSpec:
    """Resolve the exact observed route->group preimage used by rollback."""
    seat, value = route.seat, route.value
    if not ctx.has_structured_next_hop_inventory:
        return _legacy_source_group(route, ctx)

    names = ctx.observed_route_group_names(seat.target, seat.prefix)
    if len(names) != 1:
        detail = "no binding" if not names else f"{len(names)} conflicting bindings"
        raise ValueError(
            f"native route {seat.prefix} on {seat.target} has {detail} in "
            "running/state evidence; its rollback preimage is unknown")
    name = names[0]
    if value.discard:
        if not ctx.observed_group_is_blackhole(seat.target, name):
            raise ValueError(
                f"discard route {seat.prefix} is observed through group {name!r}; "
                "inventory does not prove that group has blackhole semantics")
        return _observed_spec(
            ctx, seat.target, name, blackhole=True)
    if ctx.observed_group_is_blackhole(seat.target, name):
        raise ValueError(
            f"next-hop route {seat.prefix} is observed through blackhole group "
            f"{name!r}; its rollback preimage conflicts with the graph")
    return _observed_spec(ctx, seat.target, name)


def _target_group_for(route: MergedRoute, ctx: GraphContext) -> GroupSpec:
    """Choose target state by exact content, never by topology/name inference."""
    seat, value = route.seat, route.value
    inventory = _observed_groups(ctx, seat.target)

    if value.discard:
        name = ctx.route_blackhole_group_name(seat.target, seat.prefix)
        if name in inventory:
            return _observed_spec(
                ctx, seat.target, name, blackhole=True)
        return GroupSpec(name, (), True, False)

    name = ctx.route_next_hop_group_name(
        seat.target, seat.prefix, value.next_hops,
        compiler_name=_compiler_group_name)
    if name in inventory:
        return _observed_spec(ctx, seat.target, name)
    return GroupSpec(name, value.next_hops, False, False)


def _group_for(route: MergedRoute, ctx: GraphContext, *,
               use_observed: bool) -> GroupSpec:
    return (_source_group_for(route, ctx) if use_observed
            else _target_group_for(route, ctx))


def _srl_projection(routes: dict[RouteSeat, MergedRoute], target: str,
                    ctx: GraphContext, *, use_observed: bool) -> SRProjection:
    bindings: dict[RouteSeat, RouteBinding] = {}
    claims: dict[str, list[RouteBinding]] = defaultdict(list)
    issues: list[GroupIssue] = []
    for seat, route in sorted(routes.items()):
        if seat.target != target:
            continue
        try:
            binding = RouteBinding(route, _group_for(
                route, ctx, use_observed=use_observed))
            bindings[seat] = binding
            claims[binding.group.name].append(binding)
        except Exception as exc:
            issues.append(GroupIssue(
                None, route.owners, f"{type(exc).__name__}: {exc}"))

    groups: dict[str, GroupUse] = {}
    for name, group_claims in sorted(claims.items()):
        owners = frozenset(owner for claim in group_claims
                           for owner in claim.route.owners)
        seats = frozenset(claim.route.seat for claim in group_claims)
        compiler_contents = {
            claim.group.content for claim in group_claims
            if not claim.group.operator_owned
        }
        if len(compiler_contents) > 1:
            issues.append(GroupIssue(
                name, owners,
                f"compiler next-hop group {name!r} is claimed with conflicting "
                "complete entry sets"))
        # Inventory groups are opaque ownership-wise.  Their full next-hop content is
        # available for equality checks, but we never rebuild or delete them.
        spec = group_claims[0].group
        groups[name] = GroupUse(spec, owners, seats)
    return SRProjection(bindings, groups, issues)


def _group_build(backend, spec: GroupSpec) -> tuple[str, ...]:
    if spec.operator_owned:
        raise ValueError(f"inventory group {spec.name!r} is not compiler-owned")
    if spec.blackhole:
        special = backend.discard_group()
        if special is None or special[0] != spec.name:
            raise ValueError(f"backend cannot define blackhole group {spec.name!r}")
        return (special[1],)
    lines = tuple(backend.next_hop_group(
        group=spec.name, index=index, address=address)
        for index, address in enumerate(spec.entries, start=1))
    if not lines or any(line is None for line in lines):
        raise ValueError(f"backend cannot define next-hop group {spec.name!r}")
    return tuple(line for line in lines if line is not None)


def _group_delete(backend, name: str) -> tuple[str, ...]:
    line = backend.delete_next_hop_group(group=name)
    if line is None:
        raise ValueError(f"backend cannot delete next-hop group {name!r}")
    return (line,)


def _group_mutation(target: str, name: str, old: GroupUse | None,
                    new: GroupUse | None, backend,
                    native: SRLinuxNextHopGroupNativeValue | None = None,
                    ) -> NativeMutation:
    if old is None:
        assert new is not None
        forward = _group_build(backend, new.spec)
        rollback = _group_delete(backend, name)
        owners = new.owners
        reason = f"prepare compiler next-hop group {name}"
    elif new is None:
        if native is None:
            raise ValueError(
                f"complete native preimage for next-hop group {name!r} is unavailable")
        forward = _group_delete(backend, name)
        rollback = _srl_group_sets(name, native)
        owners = old.owners
        reason = f"release unreferenced compiler next-hop group {name}"
    else:
        if native is None:
            raise ValueError(
                f"complete native preimage for next-hop group {name!r} is unavailable")
        forward = _group_delete(backend, name) + _group_build(backend, new.spec)
        rollback = _group_delete(backend, name) + _srl_group_sets(name, native)
        owners = old.owners | new.owners
        reason = f"rebuild compiler next-hop group {name} completely"
    return NativeMutation(
        target=target,
        seat=NativeSeat("next-hop-group", (name,)),
        forward=forward,
        rollback=rollback,
        reason=reason,
        order=NEXT_HOP_GROUP,
        provenance=owners,
    )


def _route_binding_mutation(seat: RouteSeat, old: RouteBinding | None,
                            new: RouteBinding | None, backend,
                            native: SRLinuxRouteNativeValue | None) -> NativeMutation:
    def install(binding: RouteBinding) -> str:
        value = binding.route.value
        return backend.static_route(
            prefix=seat.prefix,
            next_hop=(value.next_hops[0] if value.next_hops else None),
            discard=value.discard,
            group=binding.group.name,
        )

    delete = backend.delete_static_route(prefix=seat.prefix)
    if old is None:
        assert new is not None
        forward, rollback = (install(new),), (delete,)
    else:
        if native is None:
            raise ValueError(
                f"complete SR Linux route preimage for {seat.prefix} is unavailable")
        if native.group.name != old.group.name:
            raise ValueError(
                f"live route {seat.prefix} binds group {native.group.name!r}, but the "
                f"source projection resolves {old.group.name!r}")
        restore = _srl_route_sets(seat, native.leaves)
        if new is None:
            forward, rollback = (delete,), restore
        else:
            # Only the modelled binding changes.  Leaf-level forward and compensation
            # preserve native admin-state and every opaque sibling in both directions.
            switch = _join_native((
                "set", "/", "network-instance", "default", "static-routes",
                "route", seat.prefix, "next-hop-group", new.group.name))
            unswitch = _join_native((
                "set", "/", "network-instance", "default", "static-routes",
                "route", seat.prefix, "next-hop-group", old.group.name))
            forward, rollback = (switch,), (unswitch,)
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("static-route", (seat.prefix,)),
        forward=forward,
        rollback=rollback,
        reason=f"switch static route {seat.prefix} to its complete next-hop group",
        order=_route_transition_order(old, new),
        provenance=_owners(
            old.route if old else None, new.route if new else None),
    )


def _srl_commit(target: str, touched: set[RouteSeat],
                before: dict[RouteSeat, MergedRoute],
                after: dict[RouteSeat, MergedRoute],
                ctx_before: GraphContext, ctx_after: GraphContext,
                evidence: RouteNativeEvidence,
                ) -> tuple[NativeCommit | None, list[GroupIssue]]:
    # The source is the observed prefix->group preimage rollback must restore.  Target
    # intent reuses an observed group only by exact complete-content equality; unseen
    # content gets a deterministic content-addressed compiler group.  Neither path
    # guesses a target name from peer topology.
    old = _srl_projection(
        before, target, ctx_before, use_observed=True)
    new = _srl_projection(
        after, target, ctx_after, use_observed=False)
    affected_groups = {
        binding.group.name
        for seat in touched
        for binding in (old.routes.get(seat), new.routes.get(seat))
        if binding is not None
    }
    issues = [issue for issue in old.issues + new.issues
              if issue.owners & frozenset(
                  owner for seat in touched
                  for route in (before.get(seat), after.get(seat))
                  if route is not None for owner in route.owners)
              or (issue.name is not None and issue.name in affected_groups)]
    if issues:
        return None, issues

    if target not in evidence.complete_srl_group_targets:
        owners = frozenset(
            owner for seat in touched
            for route in (before.get(seat), after.get(seat))
            if route is not None for owner in route.owners)
        return None, [GroupIssue(
            None, owners,
            f"complete SR Linux next-hop-group inventory for {target} is unavailable")]

    # Cross-check every group the projection plans to reuse or create against the
    # complete native snapshot.  Context's reduced address inventory is useful for
    # naming, but it cannot by itself prove name vacancy or preserve member indexes and
    # options.
    for name in sorted(affected_groups):
        group = evidence.srl_groups.get(SRLinuxNextHopGroupSeat(target, name))
        old_use = old.groups.get(name)
        use = new.groups.get(name)
        if old_use is not None and not old_use.spec.operator_owned \
                and (group is None
                     or group.blackhole != old_use.spec.blackhole
                     or group.addresses != old_use.spec.entries):
            return None, [GroupIssue(
                name, old_use.owners,
                f"complete native preimage for compiler next-hop group {name!r} "
                "does not match the source projection")]
        if use is not None and use.spec.operator_owned:
            if group is None or group.blackhole != use.spec.blackhole \
                    or group.addresses != use.spec.entries:
                return None, [GroupIssue(
                    name, use.owners,
                    f"complete native content for reused next-hop group {name!r} "
                    "does not match the target projection")]
        elif use is not None and not use.spec.operator_owned and group is not None:
            return None, [GroupIssue(
                name, use.owners,
                f"compiler next-hop group {name!r} is already occupied in the live "
                "complete group inventory")]

    backend = backend_for("nokia_srlinux")
    assert backend is not None
    mutations: list[NativeMutation] = []

    # Prepare every new compiler group before a route can reference it.  A group
    # present in the complete source projection already exists, even if it was derived
    # rather than listed by inventory.
    for name in sorted(affected_groups):
        old_group, new_group = old.groups.get(name), new.groups.get(name)
        if old_group is None and new_group is not None:
            if not new_group.spec.operator_owned:
                mutations.append(_group_mutation(
                    target, name, None, new_group, backend))
        elif old_group is not None and new_group is not None \
                and not old_group.spec.operator_owned \
                and not new_group.spec.operator_owned \
                and old_group.spec.content != new_group.spec.content:
            mutations.append(_group_mutation(
                target, name, old_group, new_group, backend,
                evidence.srl_groups.get(
                    SRLinuxNextHopGroupSeat(target, name))))

    for seat in sorted(
            touched,
            key=lambda candidate: (
                _route_transition_order(
                    old.routes.get(candidate), new.routes.get(candidate)),
                candidate)):
        old_binding, new_binding = old.routes.get(seat), new.routes.get(seat)
        old_name = old_binding.group.name if old_binding else None
        new_name = new_binding.group.name if new_binding else None
        if old_name != new_name:
            mutations.append(_route_binding_mutation(
                seat, old_binding, new_binding, backend,
                evidence.routes.get(seat)
                if isinstance(evidence.routes.get(seat),
                              SRLinuxRouteNativeValue) else None))

    # Release only graph-derived groups with zero target-graph references.  Every
    # inventory group is operator-owned regardless of how generated its name looks.
    for name in sorted(affected_groups):
        old_group, new_group = old.groups.get(name), new.groups.get(name)
        if old_group is not None and new_group is None \
                and not old_group.spec.operator_owned:
            mutations.append(_group_mutation(
                target, name, old_group, None, backend,
                evidence.srl_groups.get(
                    SRLinuxNextHopGroupSeat(target, name))))

    if not mutations:
        return None, []
    if all(seat not in before for seat in touched):
        commit_order = ROUTING - 1
    elif all(seat not in after for seat in touched):
        commit_order = ROUTING + 1
    else:
        commit_order = ROUTING
    return NativeCommit(
        target=target,
        mutations=tuple(mutations),
        reason="atomically reconcile static routes and compiler next-hop groups",
        order=commit_order,
    ), []


def reconcile_routes(delta: Delta, ctx_before: GraphContext,
                     ctx_after: GraphContext, *,
                     evidence: RouteNativeEvidence | None = None,
                     ) -> RouteReconciliation:
    """Return native-seat route mutations for a two-graph delta.

    A one-context full render deliberately falls through to ``RouteEmitter``.  During
    reconciliation every changed Route is handled here, including refusals, so a bad
    source or rollback half cannot leak a target-only legacy command.
    """
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    handled = {
        iri for iri, change in change_by_iri.items()
        if ROUTE_CLASS in ((change.before.classes if change.before else frozenset())
                           | (change.after.classes if change.after else frozenset()))
    }
    if not handled or ctx_before is ctx_after:
        return RouteReconciliation(set(), [], [], [])

    native_evidence = evidence or RouteNativeEvidence()

    old_projection, new_projection = _project(ctx_before), _project(ctx_after)
    before, old_conflicts = _reduce(old_projection.routes)
    after, new_conflicts = _reduce(new_projection.routes)
    changed = {
        seat for seat in set(before) | set(after)
        if (seat not in before or seat not in after
            or before[seat].value != after[seat].value)
        and bool(_owners(before.get(seat), after.get(seat)) & handled)
    }
    touched_targets = {seat.target for seat in changed}
    diagnostics: list[Unrepresentable] = []
    seen: set[tuple[str, str]] = set()
    diagnosed_owners: set[str] = set()

    def record_for(owner: str) -> RouteRecord | None:
        return new_projection.routes.get(owner) or old_projection.routes.get(owner)

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        key = owner, why
        if key in seen:
            return
        seen.add(key)
        diagnosed_owners.add(owner)
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    for issue in old_projection.issues + new_projection.issues:
        if (issue.owner in handled or issue.seat in changed
                or (issue.seat is None and issue.target in touched_targets)):
            report(issue.owner, issue.classes, issue.why)

    for seat, claims in old_conflicts + new_conflicts:
        claim_owners = {claim.owner for claim in claims}
        if not claim_owners & handled:
            continue
        why = (f"route seat {seat.prefix} on {seat.target} combines discard and "
               "next-hop dispositions; one native route cannot express both")
        for claim in claims:
            report(claim.owner, claim.classes, why)

    # A changed connected/local route projects no seat, so without this it would
    # leave the plan as "the graphs differ in nothing this compiler expresses" --
    # an answer that sends the agent hunting for an edit it already made. Only a
    # route that is non-static on both sides and whose own represented facts moved
    # is an edit of that kind: a protocol flip has a static side whose seat the
    # logic below already adds or removes; a whole-individual add or remove is the
    # graph restating a consequence of interface state, which the projection has
    # always let pass; and a referrer dragged in by `diff` (a corrected Subnet
    # label pulls every route on that subnet along) carries no difference of its
    # own, so refusing it would veto the very repair the closure came from.
    for owner in sorted(handled):
        change = change_by_iri.get(owner)
        if change is None or change.after is None:
            continue
        new_skip = new_projection.skipped.get(owner)
        if new_skip is None:
            continue
        classes, protocol = new_skip
        if change.kind is ChangeKind.ADDED:
            # A route that arrives whole may restate a consequence of interface
            # state, but no interface state produces a connected, local or host
            # route with a next hop or a discard: that is an authored route wearing
            # the wrong protocol. The generator keys route IRIs on the hop, so a hop
            # repair written onto a local route arrives exactly this way
            # (REMOVED+ADDED). A dhcp route legitimately carries the hop its lease
            # installed, and every generated route states `:routeDiscard false`, so
            # only the interface-derived protocols and a true discard count.
            if protocol.lower() not in INTERFACE_DERIVED_PROTOCOLS:
                # Known boundary, unchanged from before this rule: removing a local
                # route and re-adding its prefix as a dhcp route wearing a hop passes
                # silently here, exactly as it did when every non-static add did.
                continue
            edited = []
            if change.after.properties.get(NEXT_HOP):
                edited.append(NEXT_HOP)
            if any(str(value).lower() in {"true", "1"}
                   for value in change.after.properties.get(DISCARD, ())):
                edited.append(DISCARD)
        elif change.kind is ChangeKind.MODIFIED and change.before is not None:
            if old_projection.skipped.get(owner) is None:
                continue
            # DERIVED facts (the exit interface) restate what the device resolves
            # from the hop; a dhcp route whose exit interface differs while its hop
            # stays is not an edit, and counting it would withhold unrelated repairs.
            edited = sorted(
                key for key in set(change.before.properties) | set(change.after.properties)
                if change.before.properties.get(key) != change.after.properties.get(key)
                and role_of((ROUTE_CLASS,), key) not in (METADATA, DERIVED))
        else:
            continue
        if not edited:
            continue
        try:
            device = ctx_after.device_of(owner)
        except Exception:
            device = None
        where = f" on {device}" if device else ""
        report(owner, classes,
               f"{owner}{where} is a {protocol} route and {', '.join(edited)} "
               f"{'is stated' if change.kind is ChangeKind.ADDED else 'changed'} on it: "
               f"only static routes compile to device commands, and a {protocol} "
               "route is installed by the device from interface or system state; "
               "repair the interface address, or add a static route, instead of "
               "editing this route")

    native_by_seat: dict[RouteSeat, RouteNativeOccupant] = {}
    live_noop_seats: set[RouteSeat] = set()
    expected_native = {
        "linux": LinuxRouteNativeValue,
        "vyos": VyOSRouteNativeValue,
        "vyosnetworks_vyos": VyOSRouteNativeValue,
        "nokia_srlinux": SRLinuxRouteNativeValue,
    }

    def report_seat(seat: RouteSeat, why: str) -> None:
        for owner in sorted(_owners(before.get(seat), after.get(seat))):
            record = record_for(owner)
            report(owner, record.classes if record else (), why)

    # Only the next hops an edit adds to a route are judged: a route the device
    # already has, however it reaches its hop, is not this apply's to refuse, and
    # neither is one whose :routeNextHop still names the same address node while
    # that node's value changed under it (an address edit pulls its routes in).
    refused_seats: set[RouteSeat] = set()
    addressing: dict[str, tuple[dict[str, str], tuple]] = {}
    for seat in sorted(changed):
        target = after.get(seat)
        if target is None or target.value.discard:
            continue
        source = before.get(seat)
        old_hops = set(source.value.next_hops if source else ())
        added: set[str] = set()
        for owner in sorted(target.owners & handled):
            change = change_by_iri.get(owner)
            record = new_projection.routes.get(owner)
            if change is None or change.after is None or record is None:
                continue
            if change.before is not None and (
                    change.before.properties.get(NEXT_HOP)
                    == change.after.properties.get(NEXT_HOP)):
                continue
            added.update(set(record.value.next_hops) - old_hops)
        if not added:
            continue
        if seat.target not in addressing:
            addressing[seat.target] = _device_addressing(ctx_after, seat.target)
        own, connected = addressing[seat.target]
        for hop in sorted(added):
            why = _next_hop_refusal(seat, hop, own, connected)
            if why is not None:
                report_seat(seat, why)
                refused_seats.add(seat)

    # The RDF source is intent history, not proof of the live native preimage.  Every
    # changed destination therefore needs an explicit vacant marker or a complete
    # occupant captured from get_running_config.
    for seat in sorted(changed - refused_seats):
        source, target = before.get(seat), after.get(seat)
        kind = (ctx_after.kind_of(seat.target) if target is not None
                else ctx_before.kind_of(seat.target))
        if seat not in native_evidence.routes:
            report_seat(
                seat,
                f"live-native evidence for route {seat.prefix} on {seat.target} is "
                "unknown; graph absence is not proof that the native destination "
                "seat is vacant and graph state is not an exact rollback preimage")
            continue
        observed = native_evidence.routes[seat]
        expected = expected_native.get(kind)
        if observed is not None and (expected is None or not isinstance(observed, expected)):
            report_seat(
                seat,
                f"route evidence for {seat.prefix} has the wrong platform shape for "
                f"{kind!r}")
            continue

        if kind == "nokia_srlinux" and observed is not None:
            assert isinstance(observed, SRLinuxRouteNativeValue)
            group_seat = SRLinuxNextHopGroupSeat(
                seat.target, observed.group.name)
            complete_group = native_evidence.srl_groups.get(group_seat)
            if seat.target not in native_evidence.complete_srl_group_targets \
                    or complete_group != observed.group:
                report_seat(
                    seat,
                    f"complete SR Linux group/index/options evidence for route "
                    f"{seat.prefix} via {observed.group.name!r} is unavailable or "
                    "contradictory")
                continue

        if source is None:
            assert target is not None
            if observed is None:
                continue
            if observed.value == target.value \
                    and (not isinstance(observed, LinuxRouteNativeValue)
                         or observed.static_compatible):
                # The graph discovered an already-correct native occupant.  Emitting a
                # set followed by delete-on-rollback would erase that pre-existing seat.
                live_noop_seats.add(seat)
                continue
            if kind == "nokia_srlinux" \
                    and isinstance(observed, SRLinuxRouteNativeValue) \
                    and not ecmp_leg_hint(observed, target.value) \
                    and ctx_before.observed_route_group_names(
                        seat.target, seat.prefix) == (observed.group.name,):
                # Graph-side silence is not proof of vacancy, but it is not a limit of
                # the seat contract either once the whole occupant is in hand: the
                # complete group evidence above proved it, running/state bind the
                # prefix to exactly the group it names, and an SR Linux route
                # transition rewrites one leaf and leaves every opaque sibling alone.
                # The occupant is therefore an exact rollback preimage, so the seat is
                # a replacement whose source was read off the device rather than out of
                # the graph -- which is all that was missing, the graph builder's
                # routing parser keeping active routes only.  Every other platform
                # replaces the whole row and would drop the occupant's native options,
                # and a live hop set that contains the requested one is the omitted-ECMP
                # ambiguity ecmp_leg_hint refuses by name; both stay refused.
                before[seat] = MergedRoute(
                    seat=seat, value=observed.value, owners=target.owners)
                native_by_seat[seat] = observed
                continue
            report_seat(
                seat,
                f"graph adds route {seat.prefix}, but complete live evidence proves "
                "that destination seat is already occupied by a different route: "
                + describe_occupant(observed)
                + ecmp_leg_hint(observed, target.value))
            continue

        if observed is None:
            report_seat(
                seat,
                f"source graph claims route {seat.prefix}, but complete live evidence "
                "proves the native destination seat vacant; exact replacement/removal "
                "rollback is impossible")
            continue
        if observed.value != source.value:
            report_seat(
                seat,
                f"live route {seat.prefix} does not match the source graph's complete "
                "discard/next-hop projection; refusing a stale destructive preimage "
                f"(live: {describe_occupant(observed)}; graph source: "
                f"{'discard' if source.value.discard else source.value.next_hops})")
            continue
        if isinstance(observed, LinuxRouteNativeValue) and not observed.static_compatible:
            # The hops agree; what differs is who installed the row. The graph's
            # static route is not this seat, so its preimage cannot be replayed.
            report_seat(
                seat,
                f"live route {seat.prefix} matches the source graph's discard/next-hop "
                f"projection but is not a static route ({describe_occupant(observed)}); "
                "refusing a stale destructive preimage")
            continue
        native_by_seat[seat] = observed

    def native_noop(owner: str) -> bool:
        """Prove an owner's complete native seats equal across both graphs."""
        seats = {
            record.seat for record in (
                old_projection.routes.get(owner), new_projection.routes.get(owner))
            if record is not None
        }
        if not seats:
            # A non-static Route is deliberately outside native static-route state.
            return owner not in diagnosed_owners
        if seats and seats <= live_noop_seats:
            return True
        for seat in seats:
            if seat not in before or seat not in after:
                return False
            if before[seat].value == after[seat].value:
                continue
            if (ctx_before.kind_of(seat.target) != "nokia_srlinux"
                    or ctx_after.kind_of(seat.target) != "nokia_srlinux"):
                return False
            try:
                old_group = _group_for(
                    before[seat], ctx_before, use_observed=True)
                new_group = _group_for(
                    after[seat], ctx_after, use_observed=False)
            except Exception:
                return False
            if old_group.name != new_group.name:
                return False
            if not (old_group.operator_owned and new_group.operator_owned) \
                    and old_group.content != new_group.content:
                return False
        return True

    def withhold() -> RouteReconciliation:
        roots = ", ".join(sorted(diagnosed_owners)) \
            or "another route planning failure"
        for owner in sorted(handled - diagnosed_owners):
            if native_noop(owner):
                continue
            source = record_for(owner)
            classes = (source.classes if source is not None
                       else tuple(sorted(change_by_iri[owner].subject.classes)))
            report(
                owner, classes,
                f"route transaction is withheld because {roots} failed preflight; "
                "this native transition was not emitted")
        return RouteReconciliation(handled, [], [], diagnostics)

    if diagnostics:
        return withhold()

    mutations: list[NativeMutation] = []
    commits: list[NativeCommit] = []
    try:
        srl_by_target: dict[str, set[RouteSeat]] = defaultdict(set)
        for seat in sorted(changed - live_noop_seats):
            old, new = before.get(seat), after.get(seat)
            old_kind = ctx_before.kind_of(seat.target) if old else None
            new_kind = ctx_after.kind_of(seat.target) if new else None
            if old_kind and new_kind and old_kind != new_kind:
                raise PlanningFailure(
                    _owners(old, new),
                    f"route {seat.prefix} changes platform from {old_kind} to "
                    f"{new_kind}")
            kind = new_kind or old_kind
            if kind == "nokia_srlinux":
                srl_by_target[seat.target].add(seat)
                continue
            try:
                mutations.append(_generic_mutation(
                    seat, old, new, ctx_before, ctx_after,
                    native_by_seat.get(seat)))
            except Exception as exc:
                raise PlanningFailure(
                    _owners(old, new), f"{type(exc).__name__}: {exc}") from exc

        for target, seats in sorted(srl_by_target.items()):
            commit, issues = _srl_commit(
                target, seats, before, after, ctx_before, ctx_after,
                native_evidence)
            if issues:
                issue = issues[0]
                raise PlanningFailure(issue.owners, issue.why)
            if commit is not None:
                commits.append(commit)
    except PlanningFailure as exc:
        for owner in sorted(exc.owners):
            source = record_for(owner)
            if source is not None:
                report(owner, source.classes, str(exc))
        return withhold()

    mutation_owners = {
        owner for mutation in mutations for owner in mutation.provenance
    }
    mutation_owners.update(
        owner for commit in commits for mutation in commit.mutations
        for owner in mutation.provenance)
    for owner in sorted(handled - mutation_owners):
        if native_noop(owner):
            continue
        source = record_for(owner)
        classes = (source.classes if source is not None
                   else tuple(sorted(change_by_iri[owner].subject.classes)))
        report(
            owner, classes,
            "route reconciler claimed this change but produced neither mutation "
            "provenance nor a proven native no-op")
    if diagnostics:
        return withhold()

    return RouteReconciliation(handled, mutations, commits, [])
