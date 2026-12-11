""":Route -> a static-route command on the device that owns the routing table.

A route is the smallest unit that maps cleanly onto one command: the graph gives its
destination, its next hop, whether it is a blackhole and which table it belongs to, and
every platform expresses that as a single line. Which is why the diff is per individual
and not per triple: `:routeNextHop` alone does not name a destination, so a triple-level
diff could not produce this command without going back to the graph.
"""
from __future__ import annotations

import ipaddress

from ..backends import backend_for
from ..model import Change, ChangeKind, Command
from ..order import NEXT_HOP_GROUP, ROUTING
from . import register

CLASS = ":Route"

TARGET_SUBNET = ":routeTargetSubnet"
NEXT_HOP = ":routeNextHop"
DISCARD = ":routeDiscard"
PART_OF_TABLE = ":routePartOfTable"
PROTOCOL = ":routeProtocol"


def _is_true(value: str | None) -> bool:
    return str(value).lower() in {"true", "1"}

#: A dotted-quad IPv4 literal: baseV2 states `:routeNextHop` as the address itself
#: ("10.255.254.1"). An individual is still resolved first, through `address_value`,
#: and refused when what it names is not an address.
def _canonical_ipv4_address(text: str) -> str:
    try:
        address = ipaddress.ip_address(text)
    except ValueError as exc:
        raise ValueError(f"{text!r} is not an IPv4 address") from exc
    if not isinstance(address, ipaddress.IPv4Address):
        raise ValueError(
            f"{text!r} is IPv6; route next hops require an unscoped IPv4 address")
    return str(address)


def _canonical_ipv4_prefix(text: str) -> str:
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(f"{text!r} is not an IPv4 network prefix") from exc
    if not isinstance(network, ipaddress.IPv4Network):
        raise ValueError(
            f"{text!r} is IPv6; route destinations require an IPv4 prefix")
    return str(network)


def _hop_address(value, ctx) -> str | None:
    """IP behind a next-hop value, whether it names an individual or is the IP."""
    if not value:
        return None
    resolved = ctx.address_value(value)
    if resolved:
        try:
            return _canonical_ipv4_address(resolved)
        except ValueError as exc:
            # `address_value` falls back to rdfs:label, which on an individual that is
            # not an address is a display name. Interpolating it produced `ip route
            # replace ... via <whatever the label said>` and the device took the line
            # as far as parsing it, so the value is parsed rather than shape-matched.
            raise ValueError(
                f"{value} names {resolved!r} as a next hop, which is not an address: "
                f"{exc}") from exc
    text = str(value).rsplit("#", 1)[-1].lstrip(":")
    return _canonical_ipv4_address(text)


def _observed_group(ctx, device: str, group: str | None) -> bool:
    """Whether structured running/state evidence already owns this whole group."""
    return bool(group and getattr(ctx, "has_structured_next_hop_inventory", False)
                and group in ctx.observed_next_hop_groups(device))


class RouteEmitter:
    #: Routes come after the interfaces and addresses they rest on.
    order = ROUTING

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        # The previous state is resolved through its own graph. A :Route keeps its IRI
        # while `:routeNextHop` or `:routeTargetSubnet` point somewhere new, so reading
        # `change.before` through the target graph yields the *new* address or prefix and
        # the retraction then names a route that was never installed.
        bctx = before_ctx or ctx
        subject = change.subject
        device = ctx.device_of(subject.iri)
        if device is None:
            raise ValueError(f"no device owns {subject.iri}")

        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        # Only a static route is a command. A "local" (connected) route is a
        # consequence of an interface carrying an address: it vanishes when the port
        # goes down and reappears when it comes up, and SR Linux would reject an
        # attempt to install one. Diffing a port-down capture against a healthy one
        # surfaces exactly those routes as ADDED, and refusing the plan over them
        # would block the one command (interface admin-state enable) that actually
        # brings them back.
        protocol = subject.value(PROTOCOL)
        if protocol and str(protocol).lower() != "static":
            return []

        if change.kind is ChangeKind.REMOVED:
            return self._remove(change, bctx, device, backend)
        return self._install(change, ctx, bctx, device, backend)

    # A removed route and an added one are the same command with the sides swapped, so
    # both directions are built from the same two helpers and rollback comes for free.
    def _install(self, change: Change, ctx, bctx, device: str, backend) -> list[Command]:
        after = change.after
        assert after is not None
        prefix = self._prefix(after, ctx)
        discard = _is_true(after.value(DISCARD))
        next_hop = self._next_hop(after, ctx)

        commands: list[Command] = []
        group = None
        if discard:
            # A platform that has no inline discard expresses it as a route into a
            # blackhole group, which must exist before the route names it. The group is
            # shared and namespaced, so it is defined idempotently and never rolled
            # back: deleting it would break any other discard route still riding it.
            special = backend.discard_group() if hasattr(backend, "discard_group") else None
            if special is not None:
                default_group, define = special
                resolver = getattr(ctx, "route_blackhole_group_name", None)
                group = (resolver(device, prefix)
                         if resolver is not None else default_group)
                if group == default_group and not _observed_group(
                        ctx, device, group):
                    commands.append(Command(
                        target=device, command=define, rollback=None,
                        reason=f"blackhole group for {prefix}", order=NEXT_HOP_GROUP,
                    ))
        siblings = self._sibling_hops(after, ctx) if not discard else ()
        if len(siblings) > 1 and backend.next_hop_group(
                group="probe", index=1, address=siblings[0]) is not None:
            # Several paths to one destination. The graph models each as its own
            # :Route, but the platform reaches them through ONE group holding every
            # hop: a group named after a single hop, defined once per leg, ends with
            # the route pointing at whichever leg was rendered last, and the rest of
            # the paths are gone. The group is named after the destination because no
            # single peer names it, and namespaced so it cannot collide with a group
            # an operator made.
            group = self._group_name(ctx, device, prefix, siblings)
            if not _observed_group(ctx, device, group):
                for index, hop in enumerate(siblings, start=1):
                    commands.append(Command(
                        target=device,
                        command=backend.next_hop_group(group=group, index=index,
                                                       address=hop),
                        rollback=self._ecmp_group_undo(backend, after, bctx, prefix,
                                                       group, index),
                        reason=f"path {index} of {len(siblings)} to {prefix}",
                        order=NEXT_HOP_GROUP,
                    ))
        elif next_hop and not discard:
            group = self._group_name(ctx, device, prefix, (next_hop,))
            # The index orders next hops within a group; a graph modelling several gives
            # them a position, and 1 is the fallback for the single-hop case the shipped
            # states use. Hardcoding it would silently collapse a multi-hop group.
            index = ctx.next_hop_index(after.iri, next_hop)
            define = backend.next_hop_group(group=group, index=index, address=next_hop)
            if define and not _observed_group(ctx, device, group):
                commands.append(Command(
                    target=device, command=define,
                    rollback=self._group_undo(change, ctx, bctx, device, backend,
                                              group=group, next_hop=next_hop),
                    reason=f"next-hop group for {prefix}", order=NEXT_HOP_GROUP,
                ))

        forward_line = self._paths_line(backend, after, ctx, prefix) or backend.static_route(
            prefix=prefix, next_hop=next_hop, discard=discard, group=group)

        # A route is replaced, not patched: a blackhole that becomes a next-hop route
        # would otherwise keep its blackhole disposition on a platform that treats them
        # as separate leaves. What has to come off is the route as the PREVIOUS graph
        # describes it: keying the clear on `prefix` (taken from `after`) left a route
        # whose destination changed installed under its old prefix forever.
        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            old_prefix = self._prefix(change.before, bctx)
            old_hop = self._next_hop(change.before, bctx)
            old_discard = _is_true(change.before.value(DISCARD))
            commands.append(Command(
                target=device,
                command=backend.delete_static_route(
                    prefix=old_prefix, next_hop=old_hop, discard=old_discard),
                # `Plan.to_ani` reverses the compensations within a target, so the two
                # entries below are attached in the order that reverses into
                # [delete the new route, restore the old one]. The opposite pairing
                # restored the old route and then deleted it again on any platform where
                # both dispositions share a prefix.
                rollback=self._restore(change.before, bctx, device, backend),
                reason=f"clearing the previous route to {old_prefix}", order=self.order,
            ))
            rollback = self._paths_line(backend, after, bctx, prefix) or \
                backend.delete_static_route(
                    prefix=prefix, next_hop=next_hop, discard=discard)
        else:
            # The previous graph's set of paths, so a rollback restores the siblings
            # this install replaced rather than deleting the destination outright.
            rollback = self._paths_line(backend, after, bctx, prefix) or \
                backend.delete_static_route(
                    prefix=prefix, next_hop=next_hop, discard=discard)

        commands.append(Command(
            target=device, command=forward_line, rollback=rollback,
            reason=self._reason(change, prefix), order=self.order,
        ))
        return commands

    @staticmethod
    def _group_undo(change: Change, ctx, bctx, device: str, backend, *,
                    group: str, next_hop: str) -> str | None:
        """What undoes the group line above.

        Three cases, and conflating them is how a rollback left the device in a state
        neither graph describes. If the device already carried this group, the forward
        only re-asserted a hop it already had, so there is nothing to undo -- and
        deleting the group would take every other route riding it down too. If we minted
        it, it has to go, or it outlives the route it was created for. If the previous
        state named a different group, restoring that one is the compensation.
        """
        previous = RouteEmitter._previous_group(change, bctx, device, backend)
        if previous:
            return previous
        if getattr(ctx, "next_hop_group_is_ours", None) and not ctx.next_hop_group_is_ours(device, next_hop):
            return None
        return backend.delete_next_hop_group(group=group)

    @staticmethod
    def _previous_group(change: Change, ctx, device: str, backend) -> str | None:
        """The group the previous state referenced, so a rollback restores it."""
        if change.kind is not ChangeKind.MODIFIED or change.before is None:
            return None
        address = _hop_address(change.before.value(NEXT_HOP), ctx)
        if not address or _is_true(change.before.value(DISCARD)):
            return None
        prefix = RouteEmitter._prefix(change.before, ctx)
        siblings = RouteEmitter._sibling_hops(change.before, ctx) or (address,)
        group = RouteEmitter._group_name(
            ctx, device, prefix, siblings)
        return backend.next_hop_group(
            group=group, index=ctx.next_hop_index(change.before.iri, address),
            address=address)

    def _remove(self, change: Change, ctx, device: str, backend) -> list[Command]:
        before = change.before
        assert before is not None
        prefix = self._prefix(before, ctx)
        self._refuse_partial_withdrawal(backend, before, ctx, prefix)
        return [Command(
            target=device,
            command=backend.delete_static_route(
                prefix=prefix, next_hop=self._next_hop(before, ctx),
                discard=_is_true(before.value(DISCARD))),
            rollback=self._restore(before, ctx, device, backend),
            reason=f"route to {prefix} is absent from the target graph",
            order=self.order,
        )]

    def _restore(self, individual, ctx, device: str, backend) -> str:
        prefix = self._prefix(individual, ctx)
        discard = _is_true(individual.value(DISCARD))
        next_hop = self._next_hop(individual, ctx)
        if discard and backend.discard_group() is not None:
            resolver = getattr(ctx, "route_blackhole_group_name", None)
            group = resolver(device, prefix) if resolver is not None else None
        else:
            siblings = self._sibling_hops(individual, ctx) if not discard else ()
            group = (self._group_name(
                ctx, device, prefix, siblings or (next_hop,))
                     if next_hop and not discard else None)
        return self._paths_line(backend, individual, ctx, prefix) or backend.static_route(
            prefix=prefix, next_hop=next_hop, discard=discard, group=group)

    def _refuse_partial_withdrawal(self, backend, individual, ctx,
                                   prefix: str) -> None:
        """Refuse to withdraw one path of a destination the platform keys whole.

        Linux and SR Linux both delete a destination rather than a path: on Linux
        `ip route del <prefix> via <hop>` removes the multipath route entirely
        (verified on the lab), and the SR Linux command names only the prefix. So
        a plan that meant to drop one leg would drop them all and report success.
        Which platforms these are is asked rather than listed: a backend whose
        delete ignores the next hop renders the same line with and without it.
        """
        hops = self._sibling_hops(individual, ctx)
        if len(hops) < 2:
            return
        if not getattr(backend, "path_selective_delete", True):
            raise ValueError(
                f"{individual.iri} is one of {len(hops)} paths to {prefix}, and this "
                f"platform withdraws a destination rather than a path; removing it "
                f"would take the others with it")

    @staticmethod
    def _paths_line(backend, individual, ctx, prefix: str) -> str | None:
        """The destination rendered with every path `ctx`'s graph gives it.

        None on a platform that names each path separately, which is every platform
        but Linux here, and None for a destination this graph gives no static path
        (a discard route, or a route whose table or subnet the graph does not state)
        so the caller falls back to the single-path rendering.

        A removal is deliberately NOT routed through here: the target graph is not
        available on that path, so the remaining paths cannot be known, and a delete
        that names one leg fails loudly rather than guessing at a new set.
        """
        render = getattr(backend, "multipath_route", None)
        if render is None:
            return None
        hops = RouteEmitter._sibling_hops(individual, ctx)
        return render(prefix=prefix, next_hops=hops) if hops else None

    @staticmethod
    def _ecmp_group(prefix: str) -> str:
        """Group name for a destination reached over several paths."""
        return "ecmp-" + prefix.replace(".", "-").replace("/", "-")

    @staticmethod
    def _group_name(ctx, device: str, prefix: str,
                    next_hops: tuple[str, ...]) -> str:
        """Use route-seat evidence when available, retaining old context support."""
        resolver = getattr(ctx, "route_next_hop_group_name", None)
        if resolver is not None:
            return resolver(device, prefix, next_hops)
        if len(next_hops) > 1:
            return RouteEmitter._ecmp_group(prefix)
        return ctx.next_hop_group_name(device, next_hops[0])

    @staticmethod
    def _ecmp_group_undo(backend, individual, bctx, prefix: str, group: str,
                         index: int) -> str | None:
        """What restores this slot of the group as the previous graph had it."""
        previous = RouteEmitter._sibling_hops(individual, bctx)
        if index <= len(previous):
            return backend.next_hop_group(group=group, index=index,
                                          address=previous[index - 1])
        # The previous graph had fewer paths, so this slot was created here. Deleting
        # the whole group is the only handle the backends expose, and it is right
        # exactly when the group is one this compiler minted for the destination.
        return backend.delete_next_hop_group(group=group) if index == 1 else None

    @staticmethod
    def _sibling_hops(individual, ctx) -> tuple[str, ...]:
        """Every static path `ctx`'s graph gives this route's destination."""
        reader = getattr(ctx, "route_sibling_hops", None)
        table = individual.value(PART_OF_TABLE)
        subnet = individual.value(TARGET_SUBNET)
        if reader is None or not table or not subnet:
            return ()
        return reader(table=table, subnet=subnet)

    @staticmethod
    def _prefix(individual, ctx) -> str:
        target = individual.value(TARGET_SUBNET)
        prefix = ctx.subnet_value(target) if target else None
        if not prefix and target:
            # Same tolerance as _hop_address: an agent that writes the destination as
            # a literal prefix has said exactly what it means.
            text = str(target).rsplit("#", 1)[-1].lstrip(":")
            prefix = text
        if not prefix:
            raise ValueError(f"{individual.iri} has no resolvable destination prefix")
        try:
            return _canonical_ipv4_prefix(prefix)
        except ValueError as exc:
            raise ValueError(
                f"{individual.iri} destination {prefix!r} is not a supported IPv4 "
                f"prefix: {exc}") from exc

    @staticmethod
    def _next_hop(individual, ctx) -> str | None:
        """The single next hop this route names.

        A route carrying several is refused rather than compiled as if it had one:
        `Individual.value` would answer with the first of a sorted tuple, the remaining
        paths would never be installed, and the result would look like a clean repair
        that quietly halved the route's redundancy.
        """
        if _is_true(individual.value(DISCARD)):
            # A discard route has no path, whatever `:routeNextHop` the graph still
            # carries from before the flip. Passing the stale hop on made the
            # compensation delete a next-hop leaf instead of the blackhole it had
            # just installed, so a rollback left the destination black-holed.
            return None
        hops = individual.values(NEXT_HOP) if hasattr(individual, "values") else None
        if hops is None:
            return _hop_address(individual.value(NEXT_HOP), ctx)
        if len(hops) > 1:
            raise ValueError(
                f"{individual.iri} names {len(hops)} next hops; this compiler emits one "
                f"path per route and would drop the rest")
        return _hop_address(hops[0], ctx) if hops else None

    @staticmethod
    def _reason(change: Change, prefix: str) -> str:
        if change.kind is ChangeKind.ADDED:
            return f"route to {prefix} is present in the target graph and missing here"
        changed = ", ".join(sorted(p.lstrip(":") for p in change.changed_predicates))
        return f"route to {prefix} differs from the target graph ({changed})"


register(CLASS, RouteEmitter())
