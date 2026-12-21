"""Turn a graph delta into a plan of native commands.

The only place that knows both halves. Everything specific to a class lives in an
emitter, everything specific to a platform lives in a backend, and this walks the delta,
dispatches, and records what nothing could express.

Two contexts, not one. A removed individual has to be resolved against the graph that
still describes it and an added one against the graph that introduces it, and a modified
one against **both**: rendering it through a union of the two makes `rdflib.Graph.value`
return whichever conflicting object was inserted first, so repairing a next hop from .2
to .6 re-emits .2 and reports success. Rendering each side through its own context is
also what decides whether a change is real at all, which is how a referrer dragged in by
the reference closure gets dropped again when the referent's change does not reach it.
"""
from __future__ import annotations

from dataclasses import replace

from .address_reconcile import (AddressNativeEvidence,
                                compose_address_route_work,
                                reconcile_addresses)
from .application_reconcile import (ApplicationNativeEvidence,
                                    reconcile_applications)
from .registry import (DERIVED, METADATA, RDFS_LABEL, REMOVAL_COMPLETE, REPRESENTED,
                       SEAT_INPUTS, role_of, seat_input)
from .context import GraphContext
from .emitters import emitter_for, is_structural
from .firewall_reconcile import FirewallNativeEvidence, reconcile_firewall
from .routing_instance_reconcile import (RoutingInstanceNativeEvidence,
                                         reconcile_routing_instances)
from .dhcp_reconcile import DHCPNativeEvidence, reconcile_dhcp
from .interface_reconcile import (AdminNativeEvidence,
                                  MtuNativeEvidence,
                                  ZoneMembershipNativeEvidence,
                                  reconcile_interfaces)
from .model import (Change, ChangeKind, Command, CompilePurpose, Delta,
                    NativeCommit, NativeMutation, NotConfiguration, Plan,
                    Unrepresentable)
from .qos_reconcile import QoSNativeEvidence, reconcile_qos
from .vlan_reconcile import VlanMembershipNativeEvidence, reconcile_vlans
from .diff import BASE_IRI
from .route_reconcile import (INTERFACE_DERIVED_PROTOCOLS, STATIC_ROUTE_DEFAULTS,
                              RouteNativeEvidence,
                              reconcile_routes)

from rdflib import RDF, RDFS, URIRef

_ROUTE = ":Route"
_ROUTE_NEXT_HOP = ":routeNextHop"


def _emit(change: Change, ctx: GraphContext,
          before_ctx: GraphContext | None = None) -> list[Command]:
    match = emitter_for(change.subject.classes)
    if match is None:
        raise LookupError("no emitter registered for this class")
    _cls, emitter = match
    # Provenance is stamped here rather than in each emitter: every command an emitter
    # returns realises the individual it was handed, and nothing downstream can recover
    # that association from the command text.
    iri = change.subject.iri
    return [replace(command, iri=iri) for command in emitter.emit(change, ctx, before_ctx)]


def _lines(commands: list[Command]) -> tuple[tuple[str, str], ...]:
    """(device, command) pairs. The device is part of the identity: a route that moved
    between two devices renders to the same text on both, and comparing text alone would
    call that no change while the network moved."""
    return tuple((c.target, c.command) for c in commands if c.command is not None)


def _unchanged_referrer(change: Change) -> bool:
    """Whether this change is a closure by-product rather than a difference.

    `diff` pulls in the referrers of a changed individual so an emitter can see
    that its neighbourhood moved. A referrer whose own properties are identical on
    both sides carries no difference of its own.
    """
    return (change.kind is ChangeKind.MODIFIED
            and change.before is not None and change.after is not None
            and change.before.properties == change.after.properties)


def _short_reference(value: str) -> str:
    return ":" + value.rsplit("#", 1)[1] if "#" in value else value


def _withhold_routes_for_failed_addresses(
        delta: Delta, addresses, routes,
        ctx_before: GraphContext, ctx_after: GraphContext
        ) -> list[Unrepresentable]:
    """Keep an address preflight failure from leaking dependent route payload.

    Candidate composition treats address and route work on one target as one native
    transaction.  If address projection fails, emitting only that target's route half
    would violate the same boundary.  A route explicitly naming a failed address is
    withheld as well, even if malformed ownership prevented the address target from
    being resolved.
    """
    failed = {item.iri for item in addresses.unrepresentable}
    if not failed:
        return []
    failed_targets: set[str] = set()
    for iri in failed:
        for ctx in (ctx_before, ctx_after):
            try:
                target = ctx.device_of(iri)
            except Exception:
                target = None
            if target is not None:
                failed_targets.add(target)

    change_by_iri = {change.subject.iri: change for change in delta.changes}
    dependent: set[str] = set()
    for change in delta.changes:
        if _ROUTE not in change.subject.classes:
            continue
        references = {
            _short_reference(value)
            for individual in (change.before, change.after)
            if individual is not None
            for value in individual.values(_ROUTE_NEXT_HOP)
        }
        if references & failed:
            dependent.add(change.subject.iri)

    dropped_owners: set[str] = set()
    kept_mutations = []
    for mutation in routes.mutations:
        if mutation.target in failed_targets or mutation.provenance & dependent:
            dropped_owners.update(mutation.provenance)
        else:
            kept_mutations.append(mutation)
    kept_commits = []
    for commit in routes.commits:
        provenance = frozenset(
            owner for mutation in commit.mutations
            for owner in mutation.provenance)
        if commit.target in failed_targets or provenance & dependent:
            dropped_owners.update(provenance)
        else:
            kept_commits.append(commit)
    routes.mutations[:] = kept_mutations
    routes.commits[:] = kept_commits

    diagnostics = []
    already = {item.iri for item in routes.unrepresentable}
    roots = ", ".join(sorted(failed))
    for owner in sorted(dropped_owners - already):
        change = change_by_iri.get(owner)
        diagnostics.append(Unrepresentable(
            iri=owner,
            classes=tuple(sorted(change.subject.classes)) if change else (_ROUTE,),
            kind=change.kind.value if change else "modified",
            why=(f"route transaction is withheld because attached address preflight "
                 f"failed for {roots}"),
        ))
    return diagnostics


def _compose_application_lifecycles(interfaces, firewall, applications
                                    ) -> list[NativeCommit]:
    """Seal same-target prerequisites, bindings and retirements in one candidate."""
    application_by_target: dict[str, list[NativeMutation]] = {}
    for mutation in applications.mutations:
        application_by_target.setdefault(mutation.target, []).append(mutation)
    for commit in applications.commits:
        application_by_target.setdefault(commit.target, []).extend(commit.mutations)
    if not application_by_target:
        return []

    targets = set(application_by_target)
    membership_by_target: dict[str, list[NativeMutation]] = {}
    kept_interface_mutations: list[NativeMutation] = []
    for mutation in interfaces.mutations:
        if mutation.target in targets and mutation.seat.kind == "zone-membership":
            membership_by_target.setdefault(mutation.target, []).append(mutation)
        else:
            kept_interface_mutations.append(mutation)
    kept_interface_commits: list[NativeCommit] = []
    for commit in interfaces.commits:
        if (commit.target in targets
                and all(mutation.seat.kind == "zone-membership"
                        for mutation in commit.mutations)):
            membership_by_target.setdefault(commit.target, []).extend(
                commit.mutations)
        else:
            kept_interface_commits.append(commit)
    interfaces.mutations[:] = kept_interface_mutations
    interfaces.commits[:] = kept_interface_commits

    firewall_by_target: dict[str, list[NativeMutation]] = {}
    kept_firewall: list[NativeMutation] = []
    for mutation in firewall.mutations:
        if mutation.target in targets:
            firewall_by_target.setdefault(mutation.target, []).append(mutation)
        else:
            kept_firewall.append(mutation)
    firewall.mutations[:] = kept_firewall

    commits: list[NativeCommit] = []
    for target in sorted(targets):
        prepare: list[NativeMutation] = []
        retire: list[NativeMutation] = []
        for mutation in membership_by_target.get(target, []):
            (retire if all(line.startswith("delete ") for line in mutation.forward)
             else prepare).append(mutation)
        for mutation in firewall_by_target.get(target, []):
            (retire if all(line.startswith("delete ") for line in mutation.forward)
             else prepare).append(mutation)
        prepare.sort(key=lambda item: (item.order, item.seat.kind, item.seat.key))
        retire.sort(key=lambda item: (item.order, item.seat.kind, item.seat.key))
        ordered = tuple(
            prepare + application_by_target[target] + retire)
        commits.append(NativeCommit(
            target=target,
            mutations=ordered,
            reason=("atomically prepare, switch, and retire native ruleset "
                    "application dependencies"),
            order=min(mutation.order for mutation in ordered),
        ))
    return commits


def _couple_application_preflight(
        interfaces, firewall, applications, ctx_before: GraphContext,
        ctx_after: GraphContext) -> None:
    """Do not emit either half when a same-target security lifecycle fails.

    A failed binding must not leave a ruleset rename that the old binding still names;
    a failed ruleset must not leave a binding pointing at a container never created.
    Target scoping preserves independent work where ownership is provable.  An
    unresolved failing owner is global uncertainty and closes every mixed lifecycle.
    """
    if not (applications.handled or applications.mutations
            or applications.commits or applications.unrepresentable):
        return
    failures = (list(interfaces.unrepresentable)
                + list(firewall.unrepresentable)
                + list(applications.unrepresentable))
    if not failures:
        return
    failed_targets: set[str] = set()
    unresolved = False
    for failure in failures:
        targets: set[str] = set()
        for ctx in (ctx_before, ctx_after):
            try:
                target = ctx.device_of(failure.iri)
            except ValueError:
                target = None
            if target is not None:
                targets.add(target)
        if targets:
            failed_targets.update(targets)
        else:
            unresolved = True
    work_targets = (
        {mutation.target for mutation in firewall.mutations}
        | {mutation.target for mutation in applications.mutations}
        | {commit.target for commit in applications.commits}
        | {mutation.target for mutation in interfaces.mutations
           if mutation.seat.kind == "zone-membership"}
        | {commit.target for commit in interfaces.commits
           if all(mutation.seat.kind == "zone-membership"
                  for mutation in commit.mutations)}
    )
    blocked = work_targets if unresolved else failed_targets
    firewall.mutations[:] = [
        mutation for mutation in firewall.mutations
        if mutation.target not in blocked]
    applications.mutations[:] = [
        mutation for mutation in applications.mutations
        if mutation.target not in blocked]
    applications.commits[:] = [
        commit for commit in applications.commits
        if commit.target not in blocked]
    interfaces.mutations[:] = [
        mutation for mutation in interfaces.mutations
        if not (mutation.target in blocked
                and mutation.seat.kind == "zone-membership")]
    interfaces.commits[:] = [
        commit for commit in interfaces.commits
        if not (commit.target in blocked
                and all(mutation.seat.kind == "zone-membership"
                        for mutation in commit.mutations))]


def _refuse_boundary(plan: Plan, delta: Delta) -> None:
    """Subjects the diff could not judge symmetrically: a factKind flip, a node
    losing its types, a class transition. The rest of the delta must not
    dispatch while these evaporate."""
    for issue in getattr(delta, "boundary", ()) or ():
        plan.unrepresentable.append(Unrepresentable(
            iri=issue.iri, classes=(), kind="modified",
            why=(f"the comparison could not judge this subject: {issue.detail}"
                 f" -- a {issue.kind} transition is not a change this compiler"
                 " expresses, and applying the rest would leave the network in"
                 " a state neither graph describes")))


def audit_facts(delta: Delta, ctx_after: GraphContext) -> list[Unrepresentable]:
    """What a delta-apply compilation refuses of `delta` before it reads any device:
    the subjects the diff could not judge (`_refuse_boundary`) and the changed facts
    the registry does not account for (`_refuse_unrepresented_facts`), the very two
    audits `compile_delta` runs. KG_sparql_full asks it at each write of the graph
    (`graph_management/write_compiler.py`), so that a fact the apply would refuse is
    refused when it is written. A subject a reconciler refuses for a reason of its own
    is named here by the registry's reason, or not at all; what needs the devices (a
    seat, a preimage) is judged by `compile_delta` alone."""
    plan = Plan(purpose=CompilePurpose.DELTA_APPLY, ignored=list(delta.ignored))
    _refuse_boundary(plan, delta)
    _refuse_unrepresented_facts(plan, delta, ctx_after)
    return list(plan.unrepresentable)


def compile_delta(delta: Delta, ctx_before: GraphContext,
                  ctx_after: GraphContext | None = None,
                  *, application_evidence: ApplicationNativeEvidence | None = None,
                  firewall_evidence: FirewallNativeEvidence | None = None,
                  admin_evidence: AdminNativeEvidence | None = None,
                  mtu_evidence: MtuNativeEvidence | None = None,
                  address_evidence: AddressNativeEvidence | None = None,
                  zone_membership_evidence: ZoneMembershipNativeEvidence | None = None,
                  route_evidence: RouteNativeEvidence | None = None,
                  qos_evidence: QoSNativeEvidence | None = None,
                  vlan_membership_evidence: VlanMembershipNativeEvidence | None = None,
                  routing_instance_evidence: RoutingInstanceNativeEvidence | None = None,
                  dhcp_evidence: DHCPNativeEvidence | None = None,
                  purpose: CompilePurpose = CompilePurpose.DELTA_APPLY,
                  ) -> Plan:
    """Commands realising a delta. `ctx_after` defaults to `ctx_before` for a render.

    ``purpose`` is stated by the caller, never inferred: a DELTA_APPLY plan is a
    mutation authority and passes the exactness audits below; a FULL_RENDER plan
    is a coverage/projection artifact that legitimately walks past descriptive
    facts, and the apply path refuses to prepare it."""
    ctx_after = ctx_after or ctx_before
    plan = Plan(purpose=purpose, ignored=list(delta.ignored))

    if purpose is CompilePurpose.DELTA_APPLY:
        _refuse_boundary(plan, delta)

    # Firewall resources are identified by native ruleset/rule seats rather than RDF
    # individual identity. Project both complete graphs first so aliases, unchanged
    # occupants, swaps and exact multi-line compensation are decided once for the
    # native object. Full rendering (one context) deliberately remains on the legacy
    # emitter path until it too has an explicit empty-source projection.
    interfaces = reconcile_interfaces(
        delta, ctx_before, ctx_after,
        admin_evidence=admin_evidence,
        membership_evidence=zone_membership_evidence,
        mtu_evidence=mtu_evidence)
    plan.unrepresentable.extend(interfaces.unrepresentable)

    # A routing instance's admin state is the table's own fact, judged like an
    # interface's on fresh evidence; it goes ahead of the routes the plan may add.
    instances = reconcile_routing_instances(
        delta, ctx_before, ctx_after, evidence=routing_instance_evidence)
    plan.unrepresentable.extend(instances.unrepresentable)
    plan.mutations.extend(instances.mutations)

    # VLAN membership lives on the :VLANid individual; its seat is a port's bridged
    # subinterface inside the VLAN's mac-vrf (or a vif), judged on live evidence.
    vlans = reconcile_vlans(
        delta, ctx_before, ctx_after, evidence=vlan_membership_evidence)
    plan.unrepresentable.extend(vlans.unrepresentable)
    plan.mutations.extend(vlans.mutations)

    firewall = reconcile_firewall(
        delta, ctx_before, ctx_after, evidence=firewall_evidence)
    plan.unrepresentable.extend(firewall.unrepresentable)

    # Graph-only callers have no proof that an application seat is vacant or that a
    # destructive rollback can rebuild its complete preimage.  They still go through
    # the native reconciler: an empty evidence object means "unknown", not permission
    # to fall through to the legacy per-individual emitters.
    applications = reconcile_applications(
        delta, ctx_before, ctx_after, evidence=application_evidence)
    plan.unrepresentable.extend(applications.unrepresentable)

    _couple_application_preflight(
        interfaces, firewall, applications, ctx_before, ctx_after)

    lifecycle_commits = _compose_application_lifecycles(
        interfaces, firewall, applications)
    plan.mutations.extend(interfaces.mutations)
    plan.commits.extend(interfaces.commits)
    plan.mutations.extend(firewall.mutations)
    plan.commits.extend(lifecycle_commits)

    addresses = reconcile_addresses(
        delta, ctx_before, ctx_after, evidence=address_evidence)
    plan.unrepresentable.extend(addresses.unrepresentable)

    routes = reconcile_routes(
        delta, ctx_before, ctx_after, evidence=route_evidence)
    plan.unrepresentable.extend(routes.unrepresentable)
    plan.unrepresentable.extend(_withhold_routes_for_failed_addresses(
        delta, addresses, routes, ctx_before, ctx_after))
    native_work = compose_address_route_work(
        addresses, routes.mutations, routes.commits, ctx_before, ctx_after)
    plan.mutations.extend(native_work.mutations)
    plan.commits.extend(native_work.commits)

    qos = reconcile_qos(
        delta, ctx_before, ctx_after, evidence=qos_evidence)
    plan.mutations.extend(qos.mutations)
    plan.commits.extend(qos.commits)
    plan.unrepresentable.extend(qos.unrepresentable)

    # DHCP pools are VyOS subnet nodes judged on fresh evidence; the derived
    # service individuals are claimed beside them.
    dhcp = reconcile_dhcp(delta, ctx_before, ctx_after, evidence=dhcp_evidence)
    plan.mutations.extend(dhcp.mutations)
    plan.commits.extend(dhcp.commits)
    plan.unrepresentable.extend(dhcp.unrepresentable)

    for change in delta.changes:
        subject = change.subject
        if (subject.iri in interfaces.handled
                or subject.iri in instances.handled
                or subject.iri in vlans.handled
                or subject.iri in firewall.handled
                or subject.iri in applications.handled
                or subject.iri in addresses.handled
                or subject.iri in routes.handled
                or subject.iri in qos.handled
                or subject.iri in dhcp.handled):
            continue
        if emitter_for(subject.classes) is None:
            if is_structural(subject.classes):
                plan.structural.append(subject.iri)
            elif _unchanged_referrer(change):
                # Pulled in by the diff's one-hop closure and identical on both sides.
                # The same reasoning the MODIFIED path applies further down -- render
                # both sides and drop the change when they match -- but that path is
                # never reached for a class with no emitter, so a DHCP pool nobody
                # touched vetoed an address repair beside it. A class this compiler
                # cannot express is still a real gap; it is only not a gap HERE,
                # where nothing about it moved.
                plan.ignored.append(subject.iri)
            else:
                plan.unrepresentable.append(Unrepresentable(
                    iri=subject.iri, classes=tuple(sorted(subject.classes)),
                    kind=change.kind.value,
                    why="no emitter registered for this class"))
            continue

        try:
            if change.kind is ChangeKind.REMOVED:
                plan.commands.extend(_emit(change, ctx_before))
                continue
            if change.kind is ChangeKind.ADDED:
                # The previous graph is handed over even though the individual is not
                # in it: a compensation sometimes has to restore the state around the
                # addition rather than just undo it. Restoring one leg of an ECMP
                # route is the case -- the rollback has to name the legs that were
                # there before, and deleting by one leg takes the whole destination.
                plan.commands.extend(_emit(change, ctx_after, ctx_before))
                continue

            # MODIFIED. Render the individual as each side describes it. Identical output
            # means the change does not reach this individual's configuration, which is
            # the common case for a referrer pulled in by the closure, and emitting for it
            # would install commands the target graph never asked for.
            as_added = Change(ChangeKind.ADDED, None, change.after)
            as_removed = Change(ChangeKind.ADDED, None, change.before)
            after_commands = _emit(as_added, ctx_after)
            try:
                before_commands = _emit(as_removed, ctx_before)
            except Exception:
                # A before side that cannot render cannot prove the change a no-op --
                # and it must not veto a forward that needs only after-side data (a
                # ruleset whose default action is STATED for the first time). The
                # forward render below still decides representability.
                before_commands = None
            if before_commands is not None and \
                    _lines(after_commands) == _lines(before_commands):
                continue

            # The emitter renders the forward against the target graph and its own
            # retraction against the previous one. It is the only thing that knows which
            # command undoes which, so its `rollback` is kept as it computed it: an
            # earlier version rebuilt the compensation here out of `before_commands`,
            # which is an install-shaped rendering and by construction contains no step
            # clearing what the forward had just installed. That made every rollback of a
            # MODIFIED individual additive -- the previous state came back *beside* the
            # new one instead of replacing it.
            forward = _emit(change, ctx_after, ctx_before)

            # A move leaves the old device carrying the individual. The previous
            # rendering is what has to come off it, and only the emitter that produced it
            # knows how, so it is replayed as a removal against the graph that still
            # describes it. This runs before anything is committed: an emitter that
            # raises here must not leave the forward half of a move in the plan.
            # Two questions the command list alone cannot tell apart, because an
            # empty forward is produced by both of them:
            #
            #   - the change needs no command. Two interfaces swapping labels inside
            #     one zone move no membership -- the zone holds names and its member
            #     set is unchanged -- and reading that as "the individual left this
            #     device" replayed a removal the emitter refuses, reporting a rename
            #     as "removing an interface is not a change this compiler expresses".
            #   - the individual really did move, to a device that needs no command.
            #     An interface managed by another OS after the change, with no admin
            #     status stated there, is the case: nothing to install on the new
            #     device, and the old one still carries the state.
            #
            # So ownership decides when the projection is empty, and the command
            # targets decide when it is not. Ownership alone would be wrong the other
            # way: an emitter may resolve a literal reference through another individual
            # and emits to a device that `device_of` cannot name from the address.
            before_targets = {c.target for c in before_commands or ()}
            after_targets = {c.target for c in forward}
            owner_changed = (ctx_before.device_of(change.before.iri)
                             != ctx_after.device_of(change.after.iri))
            moved_from = (before_targets - after_targets
                          if before_commands is not None
                          and (after_targets or owner_changed) else set())
            removals: list[Command] = []
            if moved_from:
                removal = Change(ChangeKind.REMOVED, change.before, None)
                removals = [c for c in _emit(removal, ctx_before)
                            if c.target in moved_from]

            plan.commands.extend(forward)
            plan.commands.extend(removals)

        except NotConfiguration:
            plan.ignored.append(subject.iri)
        except LookupError as exc:
            plan.unrepresentable.append(Unrepresentable(
                iri=subject.iri, classes=tuple(sorted(subject.classes)),
                kind=change.kind.value, why=str(exc)))
        except Exception as exc:  # an emitter that recognises but cannot express
            plan.unrepresentable.append(Unrepresentable(
                iri=subject.iri, classes=tuple(sorted(subject.classes)),
                kind=change.kind.value, why=f"{type(exc).__name__}: {exc}"))

    _vacate_contested_paths(plan)
    _refuse_ambiguous_compensation(plan, delta)
    if purpose is CompilePurpose.DELTA_APPLY:
        _refuse_unrepresented_facts(plan, delta, ctx_after)
    targets = ({command.target for command in plan.commands}
               | {mutation.target for mutation in plan.mutations}
               | {commit.target for commit in plan.commits})
    for target in sorted(targets):
        kind = ctx_after.kind_of(target)
        plan.target_kinds[target] = (
            kind if kind != "unknown" else ctx_before.kind_of(target))
    return plan


def _path(command: str) -> tuple[str, ...] | None:
    """The configuration path a declarative line addresses, or None.

    `set`/`delete` lines name a path into the device's configuration tree, and the
    verb is the only difference between installing at one and clearing it. A backend
    whose commands are imperative rather than declarative -- `ip` and `tc` on Linux --
    has no such path and is not covered by the ordering below. That is a real gap and
    not a spelling detail: the right shape is a native seat each emitter names for
    itself, so the compiler reasons about one mutation per seat rather than about
    command text. This does what can be done without that.
    """
    head, _, rest = command.partition(" ")
    if head not in ("set", "delete") or not rest:
        return None
    return tuple(rest.split())


def _lines_of(command: Command) -> list[str]:
    if not command.command:
        return []
    return ([command.command] if isinstance(command.command, str)
            else list(command.command))


def _under(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Whether two paths address one place, one possibly inside the other."""
    shorter, longer = sorted((one, other), key=len)
    return longer[:len(shorter)] == shorter


def _vacate_contested_paths(plan: Plan) -> None:
    """Clear a place before another individual installs at it.

    Every emitter renders ONE individual, and each rendering is correct on its own.
    What no emitter can see is another individual moving into the place this one is
    vacating, so the plan composes two locally-correct sequences into a corrupting
    one:

        delete 10.0.0.1/24     <- IP_A leaving the value
        set 10.0.0.2/24        <- IP_A arriving at the other one
        delete 10.0.0.2/24     <- IP_B leaving the value A just took
        set 10.0.0.1/24        <- IP_B arriving

    The interface ends up holding one address where the target graph describes two.
    Two firewall rules exchanging positions is the same cycle, and so is an agent
    replacing a rule with an individual of its own naming, which is a removal and an
    addition at one position.

    None of these is unrepresentable. What they need is the clearing to happen before
    the installing, which is what this does: within one band on one device, a removal
    at a contested place sorts ahead of everything else and nothing else moves.
    Refusing them instead cost the rename, where one individual clears a position and
    another installs at the same one while the target graph holds exactly one
    occupant.

    Only contested commands move, so an emitter that ordered its own two steps
    deliberately keeps that order. Zone membership is the case: it installs before it
    releases, because the device will not commit an empty zone, and its seats are
    never contested because a zone seat holds a name no other individual is taking.
    """
    installs: list[tuple[str | None, str, tuple[str, ...], int]] = []
    removes: list[tuple[str | None, str, tuple[str, ...], int, str]] = []
    for command in plan.commands:
        for line in _lines_of(command):
            path = _path(line)
            if path is None:
                continue
            if line.startswith("delete "):
                removes.append((command.iri, command.target, path, command.order, line))
            else:
                installs.append((command.iri, command.target, path, command.order))

    contested: set[tuple[str | None, str, int, str]] = set()
    for iri, target, removed, order, line in removes:
        for other_iri, other_target, installed, other_order in installs:
            if other_iri == iri or other_target != target or other_order != order:
                continue
            if _under(removed, installed):
                contested.add((iri, target, order, line))
                break

    if not contested:
        return

    def rank(command: Command) -> int:
        return 0 if any((command.iri, command.target, command.order, line) in contested
                        for line in _lines_of(command)) else 1

    # Stable, so everything not contested keeps the order its emitter chose.
    plan.commands.sort(key=lambda c: (c.order, c.target, rank(c)))


def _refuse_ambiguous_compensation(plan: Plan, delta: Delta) -> None:
    """Refuse one line whose undo two individuals disagree about.

    The ontology carries an interface's admin state at L1 and at L2 because a bundle
    can be shut over live members, and on a plain port the two nodes ARE one leaf and
    render to one line. `to_ani` drops the repeated forward and keeps both
    compensations, which is right when they undo different things -- a hook that
    moved installs two lines withdrawn by one delete -- and wrong when they undo the
    SAME leaf differently:

        forward   set / interface ethernet-1/1 admin-state enable
        undo A    set / interface ethernet-1/1 admin-state disable
        undo B    set / interface ethernet-1/1 admin-state enable

    Composed, the rollback sets the leaf twice and the last one wins, so which prior
    state comes back depends on the order the two individuals were compiled in. There
    is no canonical answer to pick either: one leaf had one prior state and the graph
    describes it two ways.

    A layer that states NOTHING is not one of the two ways. Its compensation is a
    fallback the emitter chose rather than a fact it read, `rollback_inferred` says
    so, and weighing it against a real previous value refused a repair the graph
    describes perfectly well. Only two asserted and different compensations are a
    contradiction.

    Scoped to a band and a device, which is exactly `to_ani`'s run: it sorts by
    (order, target), so commands sharing both are contiguous and land in one group.
    """
    groups: dict[tuple[int, str], dict[str, list[tuple[str | None, str]]]] = {}
    for command in plan.commands:
        if not command.rollback or command.rollback_inferred:
            continue
        for line in _lines_of(command):
            groups.setdefault((command.order, command.target), {}) \
                  .setdefault(line, []).append((command.iri, command.rollback))

    ambiguous: dict[str, str] = {}
    for (_, target), lines in groups.items():
        for line, undos in lines.items():
            for index, (holder, first) in enumerate(undos):
                for taker, second in undos[index + 1:]:
                    if (first == second or holder == taker
                            or holder is None or taker is None):
                        continue
                    here, there = _path(first), _path(second)
                    if here is None or there is None:
                        continue
                    if not (_under(here, there) or here[:-1] == there[:-1]):
                        # Different places on the device: the two compensations undo
                        # different things and compose correctly. Two shapes count as
                        # one place -- a path and a path under it, and two writes to
                        # one leaf differing only in the value they restore.
                        continue
                    why = (f"{holder} and {taker} render {line!r} on {target} and undo "
                           f"it differently ({first!r} against {second!r}); one leaf "
                           f"had one previous state and the graph states two")
                    ambiguous.setdefault(holder, why)
                    ambiguous.setdefault(taker, why)
    if not ambiguous:
        return

    classes = {change.subject.iri: (tuple(sorted(change.subject.classes)),
                                    change.kind.value)
               for change in delta.changes}
    plan.commands = [command for command in plan.commands
                     if command.iri not in ambiguous]
    for iri, why in sorted(ambiguous.items()):
        known, kind = classes.get(iri, ((), "modified"))
        plan.unrepresentable.append(Unrepresentable(
            iri=iri, classes=known, kind=kind, why=why))


#: The predicates registry.py grants DERIVED on :Route. Named here only to decide
#: whether that grant holds for a given route, never to build a command: no
#: backend spells an interface, a metric or a preference on a route (see
#: consumed.VALIDATION_ONLY_PREDICATES).
_EXIT_INTERFACE = ":routeExitInterface"
_INSTALLED_ROUTE_ATTRIBUTES = (":routeMetric", ":routePreference")


def _exit_interface_restates_next_hop(change) -> bool:
    """Whether a route's exit interface restates a next-hop this compiler emits.

    The interface a route leaves through is not an independent fact: it is what
    the device resolves the next-hop to, and the command that ships carries that
    next-hop (`ip route replace <prefix> via <hop>`, and its VyOS and SR Linux
    equivalents), so the device redoes the resolution and lands on the same port.
    A stated interface is therefore a restatement, and rewriting it beside a
    reroute -- which every generated graph does, the exit interface following the
    next-hop it was derived from -- must not veto the reroute.

    The grant is conditional because one shape of route is NOT a restatement: an
    interface-scoped route (`ip route add <prefix> dev <if>`, VyOS `route <p>
    interface <if>`) states an interface and NO next-hop. There the interface is
    the whole instruction, no emitted command carries it, and honouring it
    silently would ship a route the device resolves differently. That one is owed
    by name.

    Judged on the AFTER side, and only there: a REMOVED route takes its whole
    seat with it, which _refuse_unrepresented_facts already handles before
    reaching here.
    """
    side = change.after
    return side is not None and bool(side.values(":routeNextHop"))


def _route_metrics_are_device_installed(change, ctx_after: GraphContext) -> bool:
    """Whether a route's metric and preference are values the device assigns itself.

    A connected, local or host route is not authored: the device installs it from
    its own interface state and picks the metric and preference as it does so,
    and the generator restates both on every such route it reads back. Counting
    them as edits refused the route -- and, through the fail-closed transaction,
    the interface repair it was dragged in beside -- for restating what the
    device was about to do anyway.

    The grant is conditional on the protocol because on every other route the
    two ARE authored claims: a static route's metric is a preference the operator
    chose, a dhcp or bgp route's is one the daemon chose, and no emitted command
    carries either (`ip route replace <prefix> via <hop>` and its VyOS and SR
    Linux equivalents spell no metric), so honouring one silently would ship a
    route the device ranks differently. Those stay owed by name, with one
    measured exception: a static route whose metric and preference are exactly
    what its platform gives a static route installed without either
    (STATIC_ROUTE_DEFAULTS) restates the outcome of the very command the seat
    emits. The generator reads those two back on every static route, so without
    this an instance brought back up refused every static route the device
    reinstalled for saying 1 and 5. That exception is about a rank the route
    already had: the AFTER side alone cannot tell a restatement from a rank that
    MOVED onto the default, and a move is an authored edit no emitted command
    performs, since `set ... static-routes route <p> next-hop-group <g>` resets
    neither. Certifying one produced no command and no refusal at once, so a
    static route whose granted fact differs from what the source graph already
    stated stays owed by name. Judged on the AFTER side otherwise: a REMOVED
    route takes its whole seat with it, which _refuse_unrepresented_facts
    already handles before reaching here.
    """
    side = change.after
    if side is None:
        return False
    protocol = side.value(":routeProtocol")
    if protocol is None:
        return False
    if str(protocol).lower() in INTERFACE_DERIVED_PROTOCOLS:
        return True
    if str(protocol).lower() != "static":
        return False
    try:
        device = ctx_after.device_of(side.iri)
    except ValueError:
        return False
    defaults = STATIC_ROUTE_DEFAULTS.get(ctx_after.kind_of(device)) if device else None
    if not defaults:
        return False
    if not all(side.value(key) == value for key, value in defaults.items()
               if side.value(key) is not None):
        return False
    source = change.before
    if source is None:
        return True
    # The source graph is what the device was read back as.  A granted fact that
    # already said the same thing there is the generator restating it; one that
    # said something else is a rank the graph author moved, and the seat emits
    # nothing that would move it on the device.
    return not any(source.value(key) is not None
                   and source.value(key) != side.value(key)
                   for key in defaults)


def _node(individual) -> URIRef:
    iri = individual.iri
    return URIRef(BASE_IRI + iri[1:]) if iri.startswith(":") else URIRef(iri)


_RATE_REFERRERS = ("enforceShapingRate", "setTransmitRate",
                   "enforceClassCeiling", "enforceCircuitCeiling")


def _rate_value_referenced(change: Change, ctx_after: GraphContext) -> bool:
    """A rate node's edit is derived only while some QoSRule still points at it.

    The rate seats are rendered through the rule that references them; an orphan
    value object has no owning projector in the delta, so its edit would ride an
    unrelated repair and vanish."""
    subject = change.after or change.before
    node = _node(subject)
    graph = ctx_after.graph
    return any(True for pred in _RATE_REFERRERS
               for _ in graph.subjects(URIRef(BASE_IRI + pred), node))


_ADDRESS_REFERRERS = ("fwSourceAddress", "fwDestinationAddress")


def _address_object_referenced(change: Change, ctx_after: GraphContext) -> bool:
    """An address object's prefix edit is derived only while some rule points at it.

    The prefix is rendered through the firewall rule that references it
    (context.address_object_value into the rule's source/destination address
    leaf); the object itself has no seat. An orphan object has no owning
    projector in the delta, so its edit would ride an unrelated repair and
    vanish, exactly as an orphan rate node's would."""
    subject = change.after or change.before
    node = _node(subject)
    graph = ctx_after.graph
    return any(True for pred in _ADDRESS_REFERRERS
               for _ in graph.subjects(URIRef(BASE_IRI + pred), node))


_MANAGES_POOL = ":managesPool"
_HAS_ADDRESS = ":interfaceAddress"
_IN_SUBNET = ":interfaceInSubnet"


def _subnet_restates_address(change: Change, ctx_after: GraphContext) -> bool:
    """Whether every subnet an interface states is the network of an address it states.

    `:interfaceInSubnet` is not configurable: the device has no subnet leaf, only the
    address, whose network the subnet restates. The address reconciler compiles the
    address; this certifies that the subnet beside it says nothing else. A subnet whose
    prefix is no stated address's network is an authored claim no command carries.
    """
    import ipaddress
    side = change.after
    if side is None:
        return True
    networks = set()
    for value in side.values(_HAS_ADDRESS):
        try:
            networks.add(ipaddress.ip_interface(str(value)).network)
        except ValueError:
            return False
    for subnet in side.values(_IN_SUBNET):
        try:
            prefix = ctx_after.subnet_value(_short_reference(subnet))
            if prefix is None or ipaddress.ip_network(prefix, strict=False) not in networks:
                return False
        except ValueError:
            return False
    return True


_ON_VLAN = ":onVlan"
_BOUND_TO_L2 = ":boundToL2"
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


def _vif_restates_its_name(change: Change, ctx_after: GraphContext,
                           keys: list[str]) -> tuple[list[str], str | None]:
    """(the keys still owed, why the VLAN or parent port says something the name does
    not): ([], None) when both restate it.

    Neither is configurable: VyOS spells a VLAN subinterface `eth8 vif 200` and nothing
    else, so `eth8.200` carries VLAN 200 on eth8, and a port's own L3 side (`eth8`)
    sits on that port. The vif itself is compiled as its port's VLAN membership
    (vlan_reconcile), its address and zone by their reconcilers; these two facts only
    restate the name. The VLAN is certified on VyOS alone, where the vif number is the
    tag; the parent port wherever the name has the `port.index` shape. A REMOVED
    individual never reaches here: its derived facts go with it.
    """
    side = change.after
    if side is None:
        return [], None
    subject = change.subject.iri
    labels = side.values(RDFS_LABEL)
    device = ctx_after.device_of(subject)
    if len(labels) != 1 or device is None:
        return list(keys), None
    name = str(labels[0])
    port, dot, index = name.rpartition(".")
    if not dot:
        port, index = name, ""
    graph = ctx_after.graph
    if _ON_VLAN in keys:
        if ctx_after.kind_of(device) not in _VYOS_KINDS or not index.isdigit():
            # Anywhere but a VyOS vif the VLAN is a fact of its own, which nothing writes.
            return [_ON_VLAN], None
        vlans = side.values(_ON_VLAN)
        named = sorted(_short_reference(vlan) for vlan in vlans)
        numbers = {str(value).strip() for vlan in vlans for value in graph.objects(
            URIRef(BASE_IRI + _short_reference(vlan)[1:]), URIRef(BASE_IRI + "vlanNumber"))}
        if len(vlans) != 1 or numbers != {str(int(index))}:
            return [], (f"{subject} states {_ON_VLAN} {', '.join(named)}, but {name} on "
                        f"{device} is vif {int(index)}: a vif's VLAN is its number")
    if _BOUND_TO_L2 in keys:
        ports = side.values(_BOUND_TO_L2)
        named = sorted(_short_reference(value) for value in ports)
        node = URIRef(BASE_IRI + named[0][1:]) if len(named) == 1 else None
        if (node is None
                or (node, RDF.type, URIRef(BASE_IRI + "L2Interface")) not in graph
                or ctx_after.device_of(named[0]) != device
                or {str(label) for label in graph.objects(node, RDFS.label)} != {port}):
            return [], (f"{subject} states {_BOUND_TO_L2} {', '.join(named)}, but {name} on "
                        f"{device} sits on port {port}: an interface is bound to the L2 "
                        f"interface of the port its name names")
    return [], None


def _managed_pools_ride_their_own_change(change: Change, delta: Delta) -> bool:
    """A service's pool list is derived only while the pools it moved are in the delta.

    `("^:managesPool", "^:runsNetworkService")` is an OWNERSHIP_PATHS entry
    (context.py), so this link is not provenance: it is the hop that names a
    DHCP pool's device, hence its PoolSeat.target. What discharges a change to
    it is the pool's OWN compilation -- reconcile_dhcp visits a pool's seats on
    both sides exactly when the pool (or one of its reservations) is a subject
    of the delta, and then either emits the transition or refuses it by name.
    A link that moves under a pool nobody else touched reaches no projector at
    all: the diff follows referrers, and a pool is the service's referent, so it
    never enters the delta and the seat is lost in silence. That change stays
    owed.
    """
    def listed(individual) -> set[str]:
        if individual is None:
            return set()
        return {_short_reference(value)
                for value in individual.values(_MANAGES_POOL)}

    moved = listed(change.before) ^ listed(change.after)
    return moved <= {other.subject.iri for other in delta.changes}


def _refuse_unrepresented_facts(
        plan: Plan, delta: Delta, ctx_after: GraphContext) -> None:
    """Veto every changed fact this compiler cannot account for, by name.

    The static form of the review's receipt rule: a delta-apply compilation owes
    an account of every changed fact, and the per-(class, predicate) registry is
    what discharges it -- a projector that REPRESENTS the change, a validator
    that certifies a DERIVED restatement in this concrete graph (`:rateValue`
    against the QoSRule that actually references it), or a class-specific
    METADATA rationale. Anything else is refused with the fact named, because
    dispatching the supported half would leave the network in a state neither
    graph describes.

    Obligations per change kind: MODIFIED owes its differing predicates; ADDED
    owes every after-side fact -- less those a REMOVED partner of the same class
    carried with identical values, the generator's IRI re-key shape, where the
    decorative facts are preserved rather than authored; REMOVED owes every
    before-side fact unless the class's projector performs whole-seat deletion
    (REMOVAL_COMPLETE), in which case the seat's unread source fields die with
    it. A DERIVED fact on a REMOVED subject is discharged outright: the
    annotation disappears with the rule and asserts nothing.

    Subjects already unrepresentable keep their own why; subjects the compiler
    ignored (NotConfiguration, unchanged referrers) configure nothing and stay
    exempt. Structural subjects are NOT exempt: "no emitter for this class"
    never meant "its changed facts are harmless". Full rendering never reaches
    this audit -- compile_delta gates it on DELTA_APPLY.
    """
    reported = (set(plan.ignored)
                | {entry.iri for entry in plan.unrepresentable})
    for change in delta.changes:
        subject = change.subject
        if subject.iri in reported:
            continue
        if change.kind is ChangeKind.MODIFIED:
            obligations = sorted(change.changed_predicates)
        elif change.kind is ChangeKind.ADDED:
            # Presence on an added individual is discharged by the CLASS-SCOPED
            # seat-input declaration, never by a global consumed set: :rateValue
            # is consumed for a ShapingRate but an authored claim on a Priority.
            # A multi-valued :routePartOfTable is not discharged even there --
            # the projector resolves exactly one table and would silently pick
            # one of two claims (corpus scn_7e4394 carries two).
            obligations = sorted(
                key for key in change.after.properties
                if not (seat_input(subject.classes, key)
                        and not (key == ":routePartOfTable"
                                 and len(change.after.properties[key]) > 1)))
        else:
            if subject.classes & REMOVAL_COMPLETE:
                continue
            obligations = sorted(
                key for key in change.before.properties
                if not seat_input(subject.classes, key))
        owed: list[str] = []
        derived: list[str] = []
        for key in obligations:
            role = role_of(subject.classes, key)
            if role in (REPRESENTED, METADATA):
                continue
            if role == DERIVED:
                if change.kind is not ChangeKind.REMOVED:
                    derived.append(key)
                continue
            owed.append(key)
        if derived:
            rate_keys = [key for key in derived if key == ":rateValue"]
            if rate_keys and not _rate_value_referenced(change, ctx_after):
                owed.extend(rate_keys)
            exit_keys = [key for key in derived if key == _EXIT_INTERFACE]
            if exit_keys and not _exit_interface_restates_next_hop(change):
                owed.extend(exit_keys)
            installed_keys = [key for key in derived
                              if key in _INSTALLED_ROUTE_ATTRIBUTES]
            if installed_keys and not _route_metrics_are_device_installed(change, ctx_after):
                owed.extend(installed_keys)
            prefix_keys = [key for key in derived if key == ":addr_prefix"]
            if prefix_keys and not _address_object_referenced(change, ctx_after):
                owed.extend(prefix_keys)
            subnet_keys = [key for key in derived if key == _IN_SUBNET]
            if subnet_keys and not _subnet_restates_address(change, ctx_after):
                owed.extend(subnet_keys)
            vif_keys = [key for key in derived if key in (_ON_VLAN, _BOUND_TO_L2)]
            vif_owed, vif_why = (_vif_restates_its_name(change, ctx_after, vif_keys)
                                 if vif_keys else ([], None))
            owed.extend(vif_owed)
            if vif_why:
                # Its own reason: the fact is read, and says what the name does not.
                plan.unrepresentable.append(Unrepresentable(
                    iri=subject.iri, classes=tuple(sorted(subject.classes)),
                    kind=change.kind.value, why=vif_why))
            pool_keys = [key for key in derived if key == _MANAGES_POOL]
            if pool_keys and not _managed_pools_ride_their_own_change(change, delta):
                owed.extend(pool_keys)
        if owed and change.kind is ChangeKind.ADDED:
            owed = _rekey_preserved(change, delta, owed)
        if not owed:
            continue
        owed = sorted(owed)
        names = ", ".join(owed)
        if change.kind is ChangeKind.MODIFIED:
            mixed = any(role_of(subject.classes, key) == REPRESENTED
                        for key in change.changed_predicates)
            if mixed:
                why = (f"predicate(s) {names} changed alongside supported "
                       "properties but are not represented by this compiler; "
                       "dispatching only the supported half would leave the "
                       "network in a state neither graph describes")
            else:
                why = (f"predicate(s) {names} changed in the graph but are not "
                       "represented by this compiler; revert those edits or "
                       "express the repair through a predicate this compiler "
                       "reads")
        elif change.kind is ChangeKind.ADDED:
            why = (f"fact(s) {names} on this added individual are not "
                   "represented by this compiler and no removed partner "
                   "carried them unchanged; the compiled seat would silently "
                   "omit them")
        else:
            why = (f"fact(s) {names} on this removed individual are not "
                   "represented by this compiler and its class does not "
                   "certify whole-seat deletion; removing the rest would "
                   "leave the network in a state neither graph describes")
        plan.unrepresentable.append(Unrepresentable(
            iri=subject.iri, classes=tuple(sorted(subject.classes)),
            kind=change.kind.value, why=why))


def _rekey_preserved(change: Change, delta: Delta, keys: list[str]) -> list[str]:
    """Keys still owed after discharging generator re-key riders.

    The generator embeds identity in the IRI (a route's next hop), so a repair
    re-keys the individual: one REMOVED plus one ADDED of the same underlying
    resource. The added side legitimately carries unsupported decorative facts
    (`:routeMetric` on every re-added route) whose values it PRESERVED from the
    removed side. The pairing is strict (review 2026-08-31): partners must share
    the exact PROJECT class set -- `owl:NamedIndividual` is on everything and
    certifies nothing -- and ONE partner must preserve every claimed fact; mixing
    donors would let two unrelated removals launder one addition. A changed or
    partnerless value stays owed: an agent authoring a metric it believes will
    be applied must hear that it will not be.
    """
    def project(classes):
        return frozenset(cls for cls in classes if cls.startswith(":"))

    added_classes = project(change.after.classes)
    seat_keys = {key for cls in added_classes
                 for key in SEAT_INPUTS.get(cls, frozenset())}
    must_match = set(keys) | seat_keys
    partners = [other.before for other in delta.changes
                if other.kind is ChangeKind.REMOVED and other.before is not None
                and project(other.before.classes) == added_classes]
    for partner in partners:
        # The partner must be the SAME seat, not merely the same class: agreeing
        # on the seat inputs (a route's table and target prefix) is what stops a
        # removal elsewhere from laundering an addition here.
        if all(partner.properties.get(key) == change.after.properties.get(key)
               for key in must_match):
            return []
    return keys
