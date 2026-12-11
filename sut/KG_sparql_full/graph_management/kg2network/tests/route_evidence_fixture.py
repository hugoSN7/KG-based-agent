"""Explicit native route evidence for legacy positive compiler fixtures.

These tests predate running-state extraction.  Their declared fixture contract is that
the native source equals the before graph and every newly introduced destination seat
is vacant.  Production code must never infer either fact from RDF alone.
"""
from __future__ import annotations

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.route_reconcile import (
    GroupSpec,
    LinuxRouteNativeValue,
    MergedRoute,
    RouteNativeEvidence,
    SRLinuxNextHopGroupNativeValue,
    SRLinuxNextHopGroupSeat,
    SRLinuxNextHopNativeValue,
    SRLinuxRouteNativeValue,
    VyOSRouteNativeValue,
    _compiler_group_name,
    _group_for,
    _project,
    _reduce,
)

_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


def _linux_native(route: MergedRoute) -> LinuxRouteNativeValue:
    value = route.value
    if value.discard:
        tokens = ("blackhole", route.seat.prefix)
    elif len(value.next_hops) == 1:
        tokens = (route.seat.prefix, "via", value.next_hops[0])
    else:
        tokens = (route.seat.prefix,) + tuple(
            token
            for address in value.next_hops
            for token in ("nexthop", "via", address)
        )
    return LinuxRouteNativeValue(value, tokens)


def _vyos_native(route: MergedRoute) -> VyOSRouteNativeValue:
    value = route.value
    leaves = ((("blackhole",), None),) if value.discard else tuple(
        (("next-hop", address), None) for address in value.next_hops)
    return VyOSRouteNativeValue(value, leaves)


def _srl_group(name: str, entries: tuple[str, ...], *,
               blackhole: bool) -> SRLinuxNextHopGroupNativeValue:
    if blackhole:
        return SRLinuxNextHopGroupNativeValue(
            name=name, blackhole=True, next_hops=(),
            leaves=((('blackhole',), None),),
        )
    members = tuple(
        SRLinuxNextHopNativeValue(
            index=str(index), address=address,
            leaves=((('admin-state',), 'enable'),
                    (('ip-address',), address)),
        )
        for index, address in enumerate(entries, start=1)
    )
    leaves = tuple(
        (("nexthop", member.index) + path, value)
        for member in members for path, value in member.leaves
    )
    return SRLinuxNextHopGroupNativeValue(
        name=name, blackhole=False, next_hops=members, leaves=leaves)


def _fallback_source_group(route: MergedRoute,
                           ctx: GraphContext) -> GroupSpec:
    """Retain older negative fixtures' intended group-preflight diagnostic.

    A contradictory structured inventory can make ``_group_for`` fail before a source
    binding is returned.  The fixture still needs a syntactically complete occupant so
    reconciliation reaches that independently tested diagnostic.  Where the inventory
    names a binding, its first deterministic name/content is used; otherwise the graph's
    normal compiler name is used.
    """
    seat, value = route.seat, route.value
    inventory = ctx.observed_next_hop_groups(seat.target)
    bound = ctx.observed_route_group_names(seat.target, seat.prefix)
    if bound:
        name = sorted(bound)[0]
        entries = inventory.get(name, value.next_hops)
        blackhole = ctx.observed_group_is_blackhole(seat.target, name)
        return GroupSpec(name, entries, blackhole, name in inventory)
    if value.discard:
        return GroupSpec("kgnet-blackhole", (), True, False)
    name = _compiler_group_name(value.next_hops)
    return GroupSpec(name, value.next_hops, False, False)


def fixture_route_evidence(
        before: GraphContext, after: GraphContext) -> RouteNativeEvidence:
    """Declare exact graph-shaped source rows and explicit vacancy for additions."""
    old, _old_conflicts = _reduce(_project(before).routes)
    new, _new_conflicts = _reduce(_project(after).routes)

    routes = {}
    groups: dict[
        SRLinuxNextHopGroupSeat, SRLinuxNextHopGroupNativeValue
    ] = {}
    complete_srl_targets: set[str] = set()

    touched = {
        seat for seat in set(old) | set(new)
        if seat not in old or seat not in new or old[seat].value != new[seat].value
    }
    srl_targets = {
        seat.target for seat in touched
        if ((after.kind_of(seat.target) if seat in new else
             before.kind_of(seat.target)) == "nokia_srlinux")
    }
    for target in sorted(srl_targets):
        complete_srl_targets.add(target)
        observed = before.observed_next_hop_groups(target)
        observed.update(after.observed_next_hop_groups(target))
        for name, entries in sorted(observed.items()):
            blackhole = (before.observed_group_is_blackhole(target, name)
                         or after.observed_group_is_blackhole(target, name))
            groups[SRLinuxNextHopGroupSeat(target, name)] = _srl_group(
                name, entries, blackhole=blackhole)

    for seat, route in sorted(old.items()):
        if seat not in touched:
            continue
        kind = before.kind_of(seat.target)
        if kind == "linux":
            routes[seat] = _linux_native(route)
        elif kind in _VYOS_KINDS:
            routes[seat] = _vyos_native(route)
        elif kind == "nokia_srlinux":
            try:
                spec = _group_for(route, before, use_observed=True)
            except Exception:
                spec = _fallback_source_group(route, before)
            group_seat = SRLinuxNextHopGroupSeat(seat.target, spec.name)
            group = groups.get(group_seat)
            if group is None:
                group = _srl_group(
                    spec.name, spec.entries, blackhole=spec.blackhole)
                groups[group_seat] = group
            routes[seat] = SRLinuxRouteNativeValue(
                value=route.value,
                leaves=((('admin-state',), 'enable'),
                        (('next-hop-group',), group.name)),
                group=group,
            )

    for seat in touched:
        routes.setdefault(seat, None)

    return RouteNativeEvidence(
        routes=routes,
        srl_groups=groups,
        complete_srl_group_targets=frozenset(complete_srl_targets),
    )


__all__ = ["fixture_route_evidence"]
