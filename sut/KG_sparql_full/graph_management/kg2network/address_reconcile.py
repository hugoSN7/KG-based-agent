"""Reconcile interface addresses by native collection-member seats.

In baseV2 an address is the `:interfaceAddress` literal of an :L3Interface, so the
interface is the owner of every member it states, and `:interfaceInSubnet` restates the
member's network. A native member is (device, interface, subinterface, cidr); projecting
both complete graphs onto those members makes the identity explicit, so an interface
renamed or re-keyed by an agent compiles to the member that really moved, and two
interfaces stating one host address are seen as the duplicate they are.

The direct reconciler supplies exact member mutations and their provenance.  The
composition helper at the end seals those mutations with route work only where one
candidate transaction is required; Linux and unrelated targets remain independent.
"""
from __future__ import annotations

import ipaddress
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Mapping

from rdflib import Literal, RDF, RDFS, URIRef

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .emitters.address import CLASS, HAS_ADDRESS, IN_SUBNET, SUBNET_PREFIX
from .model import (Change, Delta, NativeCommit, NativeMutation, NativeSeat,
                    Unrepresentable)
from .order import ADDRESSING, ROUTING

L3_INTERFACE = ":L3Interface"
SUBNET = ":Subnet"

# Route additions, replacements and releases currently occupy 29, 30 and 31.  An
# address release must follow all three; reversing the ANI groups then restores the
# old address before restoring the route and withdraws the new address last.
ADDRESS_RELEASE = ROUTING + 2


@dataclass(frozen=True, order=True)
class AddressSeat:
    """One address member at its backend-native attachment point."""

    target: str
    family: str
    interface: str
    subinterface: str
    cidr: str

    @property
    def native_name(self) -> str:
        attachment = (f"{self.interface}.{self.subinterface}"
                      if self.subinterface else self.interface)
        return f"{self.cidr} on {attachment}"


@dataclass(frozen=True)
class AddressNativeValue:
    """One complete live address member suitable for exact compensation."""

    cidr: str
    # Empty means the platform's graph-modelled address command is already complete.
    # Linux and any platform member with opaque children supply exact restore lines.
    restore: tuple[str, ...] = ()
    # Identity-only evidence is still enough to make an already-present addition a
    # no-op. It is never enough to authorize a removal whose compensation must
    # reproduce the complete effective row.
    exact: bool = True
    # Exact install lines retargeted to the candidate prefix. ``None`` means opaque
    # children cannot be carried without guessing. An explicitly complete minimal
    # member (empty ``restore``) can still be rendered by its backend.
    retarget: tuple[str, ...] | None = None


@dataclass(frozen=True)
class AddressNativeEvidence:
    """Explicit occupancy for graph-touched native address identities.

    A key mapped to ``None`` proves vacancy. Missing keys are unknown. A concrete
    value may carry a different prefix for the same local host/attachment, which is
    an occupied mismatch rather than permission to overwrite it.
    """

    members: Mapping[AddressSeat, AddressNativeValue | None] = field(
        default_factory=dict)


@dataclass(frozen=True)
class AddressRecord:
    owner: str
    classes: tuple[str, ...]
    family: str
    host: str
    seats: frozenset[AddressSeat]


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    why: str


@dataclass(frozen=True)
class AddressConflict:
    family: str
    host: str
    seats: frozenset[AddressSeat]
    owners: frozenset[str]


@dataclass
class Projection:
    records: dict[str, AddressRecord]
    issues: list[ProjectionIssue]


@dataclass(frozen=True)
class MergedAddress:
    seat: AddressSeat
    owners: frozenset[str]


@dataclass
class AddressReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


@dataclass
class ComposedNativeWork:
    """Address and route work after candidate-boundary composition."""

    mutations: list[NativeMutation]
    commits: list[NativeCommit]


def _terms(ctx: GraphContext, owner: str, predicate: str) -> tuple:
    return tuple(sorted(
        ctx.graph.objects(_expand(owner), _expand(predicate)),
        key=lambda term: (str(term), type(term).__name__),
    ))


def _address(owner: str, value) -> ipaddress.IPv4Interface | ipaddress.IPv6Interface:
    """One `:interfaceAddress` literal, as the interface address it states."""
    if not isinstance(value, Literal):
        raise ValueError(f"{owner} carries a non-literal {HAS_ADDRESS} value")
    text = str(value)
    if "/" not in text:
        raise ValueError(
            f"{owner} states {HAS_ADDRESS} {text!r} without a prefix length; an "
            "interface address is written a.b.c.d/len")
    # ``ipaddress`` accepts IPv6 zone identifiers and treats every character after
    # ``%`` as an opaque scope id -- and ``IPv6Interface.ip`` drops it, so the parsed
    # value cannot be asked. The interface the address sits on is the individual
    # carrying it; a second, free-form interface token is ambiguous and unsafe to render.
    if "%" in text:
        raise ValueError(
            f"{owner} carries scoped IPv6 address {text!r}; the interface carrying the "
            "address is the only scope this compiler accepts")
    try:
        return ipaddress.ip_interface(text)
    except ValueError as exc:
        raise ValueError(f"{owner} carries invalid address {text!r}") from exc


def _subnet_network(term, owner: str, ctx: GraphContext):
    """The network a `:interfaceInSubnet` reference states, through `:subnetPrefix`."""
    if not isinstance(term, URIRef) or (term, RDF.type, _expand(SUBNET)) not in ctx.graph:
        raise ValueError(
            f"{owner} points {IN_SUBNET} at {_short(str(term))}, which is not a {SUBNET}")
    prefixes = tuple(ctx.graph.objects(term, _expand(SUBNET_PREFIX)))
    if len(prefixes) != 1:
        raise ValueError(
            f"{_short(str(term))} states {len(prefixes)} {SUBNET_PREFIX} values; the "
            "subnet's prefix is ambiguous")
    text = str(prefixes[0])
    if "%" in text:
        raise ValueError(
            f"{_short(str(term))} carries scoped IPv6 subnet {text!r}; a subnet prefix "
            "has no interface scope")
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(
            f"{_short(str(term))} carries invalid {SUBNET_PREFIX} {text!r}") from exc


def _addresses(owner: str, ctx: GraphContext) -> tuple:
    """The addresses an interface states, checked against the subnets it states.

    `:interfaceAddress` is the fact; `:interfaceInSubnet` restates its network. A
    subnet no stated address sits in contradicts the address, and the compiler does not
    pick between them. An address without its subnet is complete on its own.
    """
    addresses = tuple(_address(owner, value) for value in _terms(ctx, owner, HAS_ADDRESS))
    networks = {address.network for address in addresses}
    for term in _terms(ctx, owner, IN_SUBNET):
        network = _subnet_network(term, owner, ctx)
        if network not in networks:
            stated = ", ".join(sorted(str(address) for address in addresses)) or "none"
            raise ValueError(
                f"{owner} states {IN_SUBNET} {_short(str(term))} ({network}), which is "
                f"the network of none of its {HAS_ADDRESS} values ({stated})")
    return addresses


def _one_interface_label(interface: URIRef, owner: str,
                         ctx: GraphContext) -> str:
    if (interface, RDF.type, _expand(L3_INTERFACE)) not in ctx.graph:
        raise ValueError(f"{owner} is not a {L3_INTERFACE}")
    labels = tuple(ctx.graph.objects(interface, RDFS.label))
    if len(labels) != 1:
        raise ValueError(
            f"{_short(str(interface))} states {len(labels)} labels; its native "
            "interface name is ambiguous")
    label = str(labels[0])
    if not ctx.is_interface_name(label):
        raise ValueError(f"{_short(str(interface))} is named unsafe interface {label!r}")
    return label


def _placement(owner: str, ctx: GraphContext) -> tuple[str, str, str, str]:
    """(device, platform, interface, subinterface) of the interface `owner` names."""
    label = _one_interface_label(_expand(owner), owner, ctx)
    interface, subinterface = ((label.rpartition(".")[0], label.rpartition(".")[2])
                               if "." in label else (label, ""))
    target = ctx.device_of(owner)
    if target is None:
        raise ValueError(f"no device owns {owner}")
    kind = ctx.kind_of(target)
    if backend_for(kind) is None:
        raise ValueError(f"no backend for platform {kind!r}")
    # An SR Linux address always lives below a subinterface; omission renders to 0.
    # VyOS and Linux distinguish the parent from an explicitly named .0 child.
    native_subinterface = subinterface or ("0" if kind == "nokia_srlinux" else "")
    return target, kind, interface, native_subinterface


def _record(individual, ctx: GraphContext) -> AddressRecord:
    owner = individual.iri
    classes = tuple(sorted(individual.classes))
    addresses = _addresses(owner, ctx)
    if not addresses:
        # An interface with no address has no address seat; it is still projected, so
        # that losing its last address reads as the removal of that member.
        return AddressRecord(owner, classes, "", "", frozenset())
    target, kind, interface, subinterface = _placement(owner, ctx)
    seats: set[AddressSeat] = set()
    for address in addresses:
        family = "ipv4" if address.version == 4 else "ipv6"
        if family == "ipv6" and kind == "nokia_srlinux":
            raise ValueError(
                f"SR Linux address backend models only ipv4; cannot place "
                f"{address} on {target}")
        seats.add(AddressSeat(target=target, family=family, interface=interface,
                              subinterface=subinterface, cidr=str(address)))
    first = addresses[0]
    return AddressRecord(owner, classes, "ipv4" if first.version == 4 else "ipv6",
                         str(first.ip), frozenset(seats))


def _project(ctx: GraphContext) -> Projection:
    individuals, _ignored = _individuals(ctx.graph)
    records: dict[str, AddressRecord] = {}
    issues: list[ProjectionIssue] = []
    for iri, individual in sorted(individuals.items()):
        if CLASS not in individual.classes:
            continue
        try:
            records[iri] = _record(individual, ctx)
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, tuple(sorted(individual.classes)),
                f"{type(exc).__name__}: {exc}"))
    return Projection(records, issues)


def address_facts_moved(change: Change) -> bool:
    """Whether a change moves an interface's address or the subnet restating it."""
    def facts(individual):
        if individual is None:
            return (), ()
        return (tuple(sorted(individual.values(HAS_ADDRESS))),
                tuple(sorted(individual.values(IN_SUBNET))))
    return facts(change.before) != facts(change.after)


def _reduce(records: dict[str, AddressRecord]) -> dict[
        AddressSeat, MergedAddress]:
    grouped: dict[AddressSeat, set[str]] = defaultdict(set)
    for record in records.values():
        for seat in record.seats:
            grouped[seat].add(record.owner)
    return {
        seat: MergedAddress(seat, frozenset(owners))
        for seat, owners in sorted(grouped.items())
    }


def _carry_unclaimed_source(
        before: dict[AddressSeat, MergedAddress],
        after: dict[AddressSeat, MergedAddress],
        handled: set[str]) -> dict[AddressSeat, MergedAddress]:
    """Target native presence plus source occupants this delta cannot release.

    ``diff`` intentionally drops individuals whose fact kind becomes observed (and a
    class/type loss can also remove one from a projection).  Neither event authorises
    deleting that individual's running address.  Keeping every source claimant outside
    ``handled`` in the effective target prevents a changed sibling from deleting the
    shared member and lets duplicate-IP preflight see an occupant which projection loss
    would otherwise hide.
    """
    owners_by_seat = {
        seat: set(record.owners) for seat, record in after.items()
    }
    for seat, record in before.items():
        protected = set(record.owners) - handled
        if protected:
            owners_by_seat.setdefault(seat, set()).update(protected)
    return {
        seat: MergedAddress(seat, frozenset(owners))
        for seat, owners in sorted(owners_by_seat.items())
    }


def _seat_conflicts(records: dict[AddressSeat, MergedAddress]) -> dict[
        tuple[str, str], AddressConflict]:
    grouped: dict[tuple[str, str], list[MergedAddress]] = defaultdict(list)
    for record in records.values():
        host = str(ipaddress.ip_interface(record.seat.cidr).ip)
        grouped[(record.seat.family, host)].append(record)

    conflicts = {}
    for key, claims in sorted(grouped.items()):
        seats = frozenset(claim.seat for claim in claims)
        if len(seats) <= 1:
            continue
        conflicts[key] = AddressConflict(
            family=key[0], host=key[1], seats=seats,
            owners=frozenset(owner for claim in claims for owner in claim.owners),
        )
    return conflicts


def _unrepresentable(change_by_iri: dict[str, Change], owner: str,
                     classes: tuple[str, ...], why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=(tuple(sorted(change.subject.classes)) if change else classes),
        kind=(change.kind.value if change else "modified"),
        why=why,
    )


def _owner_native_noop(owner: str, old: Projection, new: Projection,
                       before: dict[AddressSeat, MergedAddress],
                       after: dict[AddressSeat, MergedAddress]) -> bool:
    seats = set()
    for projection in (old, new):
        record = projection.records.get(owner)
        if record is not None:
            seats.update(record.seats)
    return all((seat in before) == (seat in after) for seat in seats)


def _mutation(seat: AddressSeat, *, install: bool,
              ctx: GraphContext, owners: frozenset[str],
              native: AddressNativeValue | None = None) -> NativeMutation:
    backend = backend_for(ctx.kind_of(seat.target))
    if backend is None:
        raise ValueError(f"no backend for {seat.target}")
    subinterface = seat.subinterface or None
    add = backend.interface_address(
        interface=seat.interface, subinterface=subinterface, address=seat.cidr)
    remove = backend.delete_interface_address(
        interface=seat.interface, subinterface=subinterface, address=seat.cidr)
    forward = (native.retarget if install and native is not None
               and native.retarget is not None else (add,))
    rollback = ((remove,) if install else
                (native.restore if native and native.restore else (add,)))
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat(
            "interface-address",
            (seat.family, seat.interface, seat.subinterface, seat.cidr),
        ),
        forward=forward if install else (remove,),
        rollback=rollback,
        reason=(f"install native address member {seat.native_name}"
                if install else f"release native address member {seat.native_name}"),
        order=ADDRESSING if install else ADDRESS_RELEASE,
        provenance=owners,
    )


def reconcile_addresses(delta: Delta, ctx_before: GraphContext,
                        ctx_after: GraphContext, *,
                        evidence: AddressNativeEvidence | None = None,
                        ) -> AddressReconciliation:
    """Project complete address graphs and return exact member transitions."""
    evidence = evidence or AddressNativeEvidence()
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    # Only an interface whose address facts moved is this reconciler's: its admin
    # state, MTU and zone are interface_reconcile's, and an interface the diff's
    # referrer closure dragged in unchanged is nobody's.
    handled = {
        iri for iri, change in change_by_iri.items()
        if CLASS in ((change.before.classes if change.before else frozenset())
                     | (change.after.classes if change.after else frozenset()))
        and address_facts_moved(change)
    }
    if not handled or ctx_before is ctx_after:
        return AddressReconciliation(set(), [], [], [])

    old, new = _project(ctx_before), _project(ctx_after)
    before, after = _reduce(old.records), _reduce(new.records)
    effective_after = _carry_unclaimed_source(before, after, handled)
    diagnostics: list[Unrepresentable] = []
    diagnosed: set[str] = set()
    seen: set[tuple[str, str]] = set()

    def record_for(owner: str) -> AddressRecord | None:
        return new.records.get(owner) or old.records.get(owner)

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        key = owner, why
        if key in seen:
            return
        seen.add(key)
        diagnosed.add(owner)
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    for issue in old.issues + new.issues:
        if issue.owner in handled:
            report(issue.owner, issue.classes, issue.why)

    # A duplicate already present in both complete graphs is outside this delta.  A
    # newly introduced or placement-changing duplicate is not: applying it would put
    # one host address at several native attachment points, the duplicate-address fault
    # OWL's hasKey merge otherwise hides.
    old_conflicts = _seat_conflicts(before)
    for key, conflict in sorted(_seat_conflicts(effective_after).items()):
        previous = old_conflicts.get(key)
        if previous is not None and previous.seats == conflict.seats:
            continue
        if not (conflict.owners & handled):
            continue
        placements = ", ".join(sorted(
            f"{seat.target}/{seat.interface}"
            f"{'.' + seat.subinterface if seat.subinterface else ''}"
            for seat in conflict.seats))
        why = (f"address {conflict.host} claims {len(conflict.seats)} distinct "
               f"native attachments ({placements}); target duplicate-IP placement "
               "is refused")
        for owner in sorted(conflict.owners):
            record = record_for(owner)
            report(owner, record.classes if record else (), why)

    def withhold() -> AddressReconciliation:
        roots = ", ".join(sorted(diagnosed)) or "another address planning failure"
        for owner in sorted(handled - diagnosed):
            if _owner_native_noop(owner, old, new, before, effective_after):
                continue
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                f"address transaction is withheld because {roots} failed preflight; "
                "this native transition was not emitted",
            )
        return AddressReconciliation(handled, [], [], diagnostics)

    if diagnostics:
        return withhold()

    additions = [
        seat for seat in sorted(set(effective_after) - set(before))
        if after[seat].owners & handled
    ]
    removals = [
        seat for seat in sorted(set(before) - set(effective_after))
        if (before[seat].owners & handled
            and before[seat].owners <= handled)
    ]

    def local_identity(seat: AddressSeat) -> tuple[str, str, str, str, str]:
        return (seat.target, seat.family, seat.interface, seat.subinterface,
                str(ipaddress.ip_interface(seat.cidr).ip))

    additions_by_identity: dict[tuple[str, ...], list[AddressSeat]] = defaultdict(list)
    removals_by_identity: dict[tuple[str, ...], list[AddressSeat]] = defaultdict(list)
    for seat in additions:
        additions_by_identity[local_identity(seat)].append(seat)
    for seat in removals:
        removals_by_identity[local_identity(seat)].append(seat)

    prefix_transitions: list[
        tuple[AddressSeat, AddressSeat, AddressNativeValue, AddressNativeValue]
    ] = []
    paired_additions: set[AddressSeat] = set()
    paired_removals: set[AddressSeat] = set()
    for identity in sorted(set(additions_by_identity) & set(removals_by_identity)):
        candidates = additions_by_identity[identity]
        sources = removals_by_identity[identity]
        if len(candidates) != 1 or len(sources) != 1:
            continue
        new_seat, old_seat = candidates[0], sources[0]
        owners = ((after[new_seat].owners | before[old_seat].owners) & handled)
        old_observed = evidence.members.get(old_seat)
        new_observed = evidence.members.get(new_seat)
        why: str | None = None
        if old_seat not in evidence.members or new_seat not in evidence.members:
            why = (f"complete live preimage of prefix transition {old_seat.cidr} to "
                   f"{new_seat.cidr} on {old_seat.native_name} is unknown")
        elif old_observed is None or new_observed is None:
            why = (f"live native local-address identity for prefix transition "
                   f"{old_seat.cidr} to {new_seat.cidr} is not occupied by the "
                   "source member")
        elif (old_observed.cidr != old_seat.cidr
              or new_observed.cidr != old_seat.cidr):
            why = (f"live native local-address identity for prefix transition "
                   f"{old_seat.cidr} to {new_seat.cidr} is occupied by a different "
                   "member")
        elif not old_observed.exact or not new_observed.exact:
            why = (f"complete live preimage of prefix transition {old_seat.cidr} to "
                   f"{new_seat.cidr} is not replayable")
        elif (old_observed.restore != new_observed.restore
              or old_observed.exact != new_observed.exact):
            why = (f"live evidence disagrees about the complete source member for "
                   f"prefix transition {old_seat.cidr} to {new_seat.cidr}")
        elif new_observed.retarget is None and new_observed.restore:
            why = (f"opaque native children of {old_seat.cidr} cannot be carried to "
                   f"{new_seat.cidr} without guessing")
        if why is not None:
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
            paired_additions.add(new_seat)
            paired_removals.add(old_seat)
            continue
        assert old_observed is not None and new_observed is not None
        prefix_transitions.append(
            (old_seat, new_seat, old_observed, new_observed))
        paired_additions.add(new_seat)
        paired_removals.add(old_seat)

    planned_additions: list[AddressSeat] = []
    planned_removals: list[tuple[AddressSeat, AddressNativeValue]] = []
    native_noop_owners: set[str] = set()
    for seat in additions:
        if seat in paired_additions:
            continue
        owners = after[seat].owners & handled
        if seat not in evidence.members:
            why = (f"live occupancy of native address {seat.native_name} on "
                   f"{seat.target} is unknown; graph absence is not vacancy evidence")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
            continue
        observed = evidence.members[seat]
        if observed is None:
            planned_additions.append(seat)
        elif observed.cidr == seat.cidr:
            # The requested member pre-dates the graph edit. Re-emitting `replace`
            # and rolling it back with `delete` would destroy operator-owned state.
            native_noop_owners.update(owners)
        else:
            why = (f"native address identity for {seat.native_name} on {seat.target} "
                   f"is occupied by {observed.cidr}; refusing to overwrite it")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)

    for seat in removals:
        if seat in paired_removals:
            continue
        owners = before[seat].owners & handled
        if seat not in evidence.members:
            why = (f"complete live preimage of native address {seat.native_name} on "
                   f"{seat.target} is unknown; removal cannot be rolled back exactly")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
            continue
        observed = evidence.members[seat]
        if observed is None:
            why = (f"native address {seat.native_name} on {seat.target} is absent; "
                   "removal requires observed presence")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
        elif observed.cidr != seat.cidr:
            why = (f"native address identity for {seat.native_name} on {seat.target} "
                   f"contains {observed.cidr}, not the source graph member")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
        elif not observed.exact:
            why = (f"complete live preimage of native address {seat.native_name} on "
                   f"{seat.target} is not replayable; removal cannot be rolled back "
                   "exactly")
            for owner in sorted(owners):
                record = record_for(owner)
                report(owner, record.classes if record else (), why)
        else:
            planned_removals.append((seat, observed))

    if diagnostics:
        return withhold()

    mutations: list[NativeMutation] = []
    commits: list[NativeCommit] = []
    active_owners: frozenset[str] = frozenset()
    try:
        for old_seat, new_seat, old_native, new_native in prefix_transitions:
            active_owners = (
                before[old_seat].owners | after[new_seat].owners) & handled
            before_kind = ctx_before.kind_of(old_seat.target)
            after_kind = ctx_after.kind_of(new_seat.target)
            candidate = (
                (before_kind in {"vyos", "vyosnetworks_vyos"}
                 and after_kind in {"vyos", "vyosnetworks_vyos"})
                or before_kind == after_kind == "nokia_srlinux"
            )
            if candidate:
                release = _mutation(
                    old_seat, install=False, ctx=ctx_before,
                    owners=before[old_seat].owners, native=old_native)
                install = _mutation(
                    new_seat, install=True, ctx=ctx_after,
                    owners=after[new_seat].owners, native=new_native)
                commits.append(NativeCommit(
                    target=old_seat.target,
                    mutations=(release, install),
                    reason=(f"atomically replace address prefix {old_seat.cidr} with "
                            f"{new_seat.cidr} on {old_seat.interface}"),
                    order=ADDRESSING,
                ))
            elif before_kind == after_kind == "linux":
                # `ip address replace` replaces an address of the same prefix length
                # only: with another one it adds a second address beside the first.
                # E16 remove_ip.m4 left app1 holding 10.10.50.10/32 and /24 after this
                # transition compiled to the install alone. Linux has no transaction,
                # so the transition is two mutations of one command each: the new
                # member installed with the addresses, the old one released after the
                # routes (ADDRESS_RELEASE). Never the other way round: deleting the
                # last address carrying the local IP makes the kernel flush the routes
                # through it, and a default route lost that way is not restored by the
                # install (checked on the lab's Linux image). The plan's rollback runs
                # in reverse, so the old member comes back before the new one leaves.
                transition = (f"replace address prefix {old_seat.cidr} with "
                              f"{new_seat.cidr} on {old_seat.interface}")
                install = _mutation(
                    new_seat, install=True, ctx=ctx_after,
                    owners=(before[old_seat].owners | after[new_seat].owners),
                    native=new_native)
                release = _mutation(
                    old_seat, install=False, ctx=ctx_before,
                    owners=(before[old_seat].owners | after[new_seat].owners),
                    native=old_native)
                mutations.append(replace(
                    install, reason=f"{transition}: install the new member first"))
                mutations.append(replace(
                    release, reason=f"{transition}: release the old member after the routes"))
            else:
                raise ValueError(
                    f"prefix transition crosses unsupported platforms "
                    f"{before_kind!r} to {after_kind!r}")
        for seat in planned_additions:
            active_owners = after[seat].owners & handled
            mutations.append(_mutation(
                seat, install=True, ctx=ctx_after, owners=after[seat].owners))
        for seat, native in planned_removals:
            active_owners = before[seat].owners & handled
            mutations.append(_mutation(
                seat, install=False, ctx=ctx_before, owners=before[seat].owners,
                native=native))
    except Exception as exc:
        for owner in sorted(active_owners or frozenset(handled)):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                f"{type(exc).__name__}: {exc}",
            )
        return withhold()

    represented = frozenset(
        owner
        for mutation in (
            list(mutations)
            + [child for commit in commits for child in commit.mutations])
        for owner in mutation.provenance)
    for owner in sorted(handled - represented):
        if owner in native_noop_owners:
            continue
        if _owner_native_noop(owner, old, new, before, effective_after):
            continue
        record = record_for(owner)
        change = change_by_iri[owner]
        report(
            owner,
            record.classes if record else tuple(sorted(change.subject.classes)),
            "address change has no native mutation provenance and is not a native no-op",
        )
    if diagnostics:
        return withhold()

    return AddressReconciliation(handled, mutations, commits, [])


_CANDIDATE_KINDS = frozenset({
    "vyos", "vyosnetworks_vyos", "nokia_srlinux",
})


def _candidate_target(target: str, ctx_before: GraphContext,
                      ctx_after: GraphContext) -> bool:
    kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
    kinds.discard("unknown")
    return len(kinds) == 1 and next(iter(kinds), None) in _CANDIDATE_KINDS


def _address_host(mutation: NativeMutation) -> tuple[str, str]:
    """Family and host identity from an interface-address native seat."""
    if mutation.seat.kind != "interface-address" or len(mutation.seat.key) != 4:
        raise ValueError("address composition received a non-address native seat")
    family, _interface, _subinterface, cidr = mutation.seat.key
    return family, str(ipaddress.ip_interface(cidr).ip)


def _commit_order(mutations: tuple[NativeMutation, ...], *,
                  route_orders: tuple[int, ...]) -> int:
    if any(mutation.seat.kind == "interface-address"
           and mutation.order == ADDRESSING for mutation in mutations):
        return ADDRESSING
    if route_orders:
        return min(route_orders)
    if all(mutation.seat.kind == "interface-address"
           and mutation.order == ADDRESS_RELEASE for mutation in mutations):
        return ADDRESS_RELEASE
    return min(mutation.order for mutation in mutations)


def compose_address_route_work(
        addresses: AddressReconciliation,
        route_mutations: list[NativeMutation],
        route_commits: list[NativeCommit],
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> ComposedNativeWork:
    """Seal dependent address and route transitions per native candidate.

    Route commits are flattened without reordering their mutation tuple.  Address
    installs bracket the front and releases the back, so reversing mutation rollback
    blocks restores the old address before the old route and removes the new address
    last.  Targets without both families are preserved, except an address-only move of
    one host between attachment seats, which also needs one candidate validation.
    """
    address_mutations = list(addresses.mutations)
    address_commits = list(addresses.commits)
    remaining_route_mutations = list(route_mutations)
    remaining_route_commits = list(route_commits)
    composed: list[NativeCommit] = []

    address_targets = {mutation.target for mutation in address_mutations}
    route_targets = ({mutation.target for mutation in route_mutations}
                     | {commit.target for commit in route_commits})

    # A route transition and every address transition on the same candidate target
    # share one boundary.  Route units retain their own ordering and, critically, an
    # existing SR Linux commit retains the exact order of its mutation tuple.
    for target in sorted(address_targets & route_targets):
        if not _candidate_target(target, ctx_before, ctx_after):
            continue
        target_addresses = [
            mutation for mutation in address_mutations
            if mutation.target == target
        ]
        target_route_mutations = [
            mutation for mutation in remaining_route_mutations
            if mutation.target == target
        ]
        target_route_commits = [
            commit for commit in remaining_route_commits
            if commit.target == target
        ]
        route_units: list[tuple[int, int, tuple[NativeMutation, ...]]] = []
        route_units.extend(
            (mutation.order, index, (mutation,))
            for index, mutation in enumerate(target_route_mutations)
        )
        offset = len(route_units)
        route_units.extend(
            (commit.order, offset + index, commit.mutations)
            for index, commit in enumerate(target_route_commits)
        )
        route_units.sort(key=lambda item: (item[0], item[1]))
        route_work = tuple(
            mutation for _order, _index, unit in route_units for mutation in unit)
        installs = tuple(
            mutation for mutation in target_addresses
            if mutation.order == ADDRESSING)
        releases = tuple(
            mutation for mutation in target_addresses
            if mutation.order == ADDRESS_RELEASE)
        unexpected = tuple(
            mutation for mutation in target_addresses
            if mutation.order not in {ADDRESSING, ADDRESS_RELEASE})
        mutations = installs + unexpected + route_work + releases
        composed.append(NativeCommit(
            target=target,
            mutations=mutations,
            reason="atomically reconcile dependent addresses and static routes",
            order=_commit_order(
                mutations,
                route_orders=tuple(order for order, _index, _unit in route_units)),
        ))
        address_mutations = [
            mutation for mutation in address_mutations
            if mutation.target != target
        ]
        remaining_route_mutations = [
            mutation for mutation in remaining_route_mutations
            if mutation.target != target
        ]
        remaining_route_commits = [
            commit for commit in remaining_route_commits
            if commit.target != target
        ]

    # Without route work, only the two halves of the same host's attachment move need
    # a shared candidate.  Independent host additions/removals stay loose, preserving
    # their addressing (20) and post-route release (32) saga bands.
    grouped: dict[tuple[str, str, str], list[NativeMutation]] = defaultdict(list)
    for mutation in address_mutations:
        if _candidate_target(mutation.target, ctx_before, ctx_after):
            family, host = _address_host(mutation)
            grouped[(mutation.target, family, host)].append(mutation)
    consumed: set[int] = set()
    for (target, _family, _host), group in sorted(grouped.items()):
        installs = tuple(mutation for mutation in group
                         if mutation.order == ADDRESSING)
        releases = tuple(mutation for mutation in group
                         if mutation.order == ADDRESS_RELEASE)
        if not installs or not releases:
            continue
        mutations = installs + releases
        composed.append(NativeCommit(
            target=target,
            mutations=mutations,
            reason="atomically move one host address between native attachments",
            order=_commit_order(mutations, route_orders=()),
        ))
        consumed.update(id(mutation) for mutation in group)

    return ComposedNativeWork(
        mutations=(
            [mutation for mutation in address_mutations
             if id(mutation) not in consumed]
            + remaining_route_mutations
        ),
        commits=address_commits + remaining_route_commits + composed,
    )
