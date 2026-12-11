""":L1Interface / :L2Interface / :L3Interface -> admin state, plus zone membership.

An interface individual configures two things on its own: whether it is
administratively enabled, and -- on a zone firewall -- which security zone applies its
policy to the interface's traffic. `:interfacePartOfZone` is the one relation here
that IS configuration: the zone_interface_unassigned fault is exactly that triple
going missing, and before this emitter read it, the repair compiled to nothing.
Everything else the individual carries -- `:l2ManagedBy`, `:boundToL2`, `:onVlan`,
`:belongsTo` -- stays structure: it says where the interface sits, and no device
command follows from it changing.

Three classes rather than one because the ontology carries the state three times over,
and deliberately: an L3 interface can be shut over a live physical port ('interface Vlan10
/ shutdown'), and shutting a port does not rewrite the L3 configuration sitting on it.
Collapsing them here would emit a port shutdown for a change the graph made one layer up.

Band 10 (`order.INTERFACE`), which had no emitter until now: a route or an address
installed through an interface that is still down does not take, so this has to run first.
"""
from __future__ import annotations

from ..backends import backend_for
from ..model import Change, ChangeKind, Command
from ..order import INTERFACE, ZONE_MEMBERSHIP
from . import register

CLASSES = (":L1Interface", ":L2Interface", ":L3Interface")

ADMIN_STATUS = ":interfaceAdminStatus"
#: The configured MTU of an interface (ontologyMultiLayers.ttl). The class of the
#: individual carrying it says which MTU it is, hence LAYER_OF.
MTU = ":interfaceMtu"
LAYER_OF = {":L1Interface": "port", ":L2Interface": "l2", ":L3Interface": "ip"}
PART_OF_ZONE = ":interfacePartOfZone"

#: The vocabulary SHACL closes `:interfaceAdminStatus` to (shapes.ttl,
#: `shapes:InterfaceAdminStatusShape`). Anything else is refused rather than coerced:
#: "shutdown" or "enabled" reaching a backend as if it were "down" would emit the
#: opposite command with no warning.
UP = "up"
DOWN = "down"


class InterfaceEmitter:
    #: Physical and interface state, before addressing and routing.
    order = INTERFACE

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        # The previous state is resolved through its own graph, as in the route and
        # address emitters: an interface keeps its IRI across a modification, so reading
        # `change.before` through the target graph would answer with the *new* label and
        # the rollback would name the wrong port.
        bctx = before_ctx or ctx
        subject = change.subject

        if change.kind is ChangeKind.REMOVED:
            # An interface leaving the graph is not a command. Removing a port is
            # physical, removing a subinterface is a structural edit this compiler does
            # not express, and guessing "shut it, then" would apply an outage nobody
            # asked for. Raising surfaces it as an Unrepresentable, which is visible.
            raise ValueError(
                f"{subject.iri} is absent from the target graph; removing an interface is "
                f"not a change this compiler expresses")

        # A change that does not reach the admin state produces nothing. There is no
        # test on `changed_predicates` here, and deliberately: `compile_delta` renders a
        # MODIFIED individual against both graphs and drops it when the two render the
        # same, which already neutralises the `:onVlan` or `:l3ManagedBy` edits and the
        # referrers that `diff`'s one-hop closure pulls in. A predicate filter would
        # duplicate that and get it wrong in one direction -- the rendered command reads
        # `rdfs:label` as well as the admin state, so a renamed port needs a command that
        # a filter keyed on `:interfaceAdminStatus` alone would silently drop.
        after = change.after
        assert after is not None

        device = ctx.device_of(subject.iri)
        if device is None:
            raise ValueError(f"no device owns {subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        interface, subinterface = self._interface(subject, ctx)
        if interface is None:
            raise ValueError(f"{subject.iri} carries no interface name")

        commands: list[Command] = []
        target_state = after.value(ADMIN_STATUS)
        if target_state is not None:
            # An interface the target graph says nothing about is not an interface
            # the target graph wants shut: absent means "not stated" (the parsers
            # write "N/A" and morph-kgc drops it), so there is nothing to enforce.
            enabled = self._enabled(target_state, after.iri)
            forward_line = backend.interface_admin_state(
                interface=interface, subinterface=subinterface, enabled=enabled)
            if not self._admin_line_unchanged(change, bctx, backend, forward_line):
                commands.append(Command(
                    target=device,
                    command=forward_line,
                    rollback=self._rollback(change, bctx, backend, interface,
                                            subinterface, enabled),
                    reason=self._reason(change, interface, target_state),
                    order=self.order,
                    # An individual whose previous side states no admin status has no
                    # state to restore, and `_rollback` picks enabled as the safe
                    # reading. Saying so here keeps that choice from being weighed
                    # against another individual's actual previous value.
                    rollback_inferred=(change.before is None
                                       or change.before.value(ADMIN_STATUS) is None),
                ))
        commands.extend(self._mtu(change, bctx, backend, device, interface, subinterface))
        commands.extend(self._membership(change, ctx, bctx, backend, device))
        return commands

    def _mtu(self, change: Change, bctx, backend, device: str, interface: str,
             subinterface: str | None) -> list[Command]:
        """The MTU line of the full render (a delta goes through interface_reconcile).

        Emitted only where the target graph states a value: absence is the platform
        default, which a full render has no reason to write.
        """
        after = change.after
        value = after.value(MTU) if after is not None else None
        if value is None:
            return []
        layers = sorted(LAYER_OF[cls] for cls in change.subject.classes
                        if cls in LAYER_OF)
        if len(layers) != 1:
            raise ValueError(f"{change.subject.iri} names no single layer for its {MTU}")
        layer = layers[0]
        forward = backend.interface_mtu(interface=interface, subinterface=subinterface,
                                        layer=layer, mtu=int(str(value)))
        previous = change.before.value(MTU) if change.before is not None else None
        if change.kind is ChangeKind.MODIFIED and previous is not None:
            old_interface, old_sub = self._interface(change.before, bctx)
            if old_interface is not None and forward == backend.interface_mtu(
                    interface=old_interface, subinterface=old_sub, layer=layer,
                    mtu=int(str(previous))):
                return []
        try:
            rollback = backend.interface_mtu(
                interface=interface, subinterface=subinterface, layer=layer,
                mtu=int(str(previous)) if previous is not None else None)
            inferred = previous is None
        except ValueError:
            # A platform with no default to return to: the render states the value
            # again rather than invent one.
            rollback, inferred = forward, True
        return [Command(
            target=device, command=forward, rollback=rollback,
            reason=f"the {layer} MTU of {interface} is {value} in the target graph",
            order=self.order, rollback_inferred=inferred)]

    def _admin_line_unchanged(self, change: Change, bctx, backend,
                              forward_line: str) -> bool:
        """Whether a MODIFIED interface's admin command restates the previous graph.

        The zone-membership extension made membership-only edits reach this emitter,
        and an unchanged admin line riding along is not a repair anybody asked for.
        Compared as rendered lines rather than predicates, so a renamed port still
        emits -- exactly the case the no-predicate-filter note above protects.
        """
        if change.kind is not ChangeKind.MODIFIED or change.before is None:
            return False
        previous = change.before.value(ADMIN_STATUS)
        if previous is None:
            return False
        old_interface, old_sub = self._interface(change.before, bctx)
        if old_interface is None:
            return False
        return forward_line == backend.interface_admin_state(
            interface=old_interface, subinterface=old_sub,
            enabled=self._enabled(previous, change.before.iri))

    def _membership(self, change: Change, ctx, bctx, backend,
                    device: str) -> list[Command]:
        """Zone-membership commands, reconciled over (zone, member name) seats.

        The full dotted label addresses the zone member (`eth1.10`), never the
        base/index split the admin command uses: the zone holds the logical
        interface. Reconciling as sets keeps an interface in several zones
        round-trippable, though the shipped states use one.

        The seat, and not the zone alone, is what gets compared. A zone holds a
        NAME, so renaming the interface inside one zone -- eth1.30 -> eth2.30,
        both in FINANCE -- moves the membership even though the set of zones is
        unchanged. Compared by zone alone that reads as no change, and the two
        failures that follow are not obviously the same bug: the device keeps
        pointing the zone at a port that no longer exists, and `compile_delta`
        sees an emitter that renders the before side onto this device and the
        after side onto nothing, concludes the individual MOVED off the device,
        and replays a removal the emitter refuses -- reporting a rename as
        "removing an interface is not a change this compiler expresses".

        Each side names its seat through its own graph. The previous member is
        the label the PREVIOUS graph carries, because that is the one the device
        is holding; naming the seat with the new label deletes a member that was
        never configured and leaves the real one in place.

        Additions are emitted before removals so a rename never leaves the zone
        without a member, which the device would refuse to commit. Removing a
        zone's last member outright still refuses, and that failure stays loud.
        """
        label = ctx.interface_name(change.subject.iri)
        after_zones = self._zones(change.after, ctx)
        if change.before is None:
            before_zones, previous = {}, None
        else:
            before_zones = self._zones(change.before, bctx)
            previous = bctx.interface_name(change.before.iri)
            if before_zones and previous is None:
                # Nothing here can be guessed: the seat to release is addressed
                # by name, and the only other name in hand is the new one, which
                # names a member the device never had.
                raise ValueError(
                    f"{change.before.iri} sits in a zone but the previous graph "
                    f"gives it no name; the membership it holds cannot be addressed")

        after_seats = {(zone, label) for zone in after_zones}
        before_seats = {(zone, previous) for zone in before_zones}

        out: list[Command] = []
        for zone, member in sorted(after_seats - before_seats):
            if member in self._members(bctx, zone, before_zones.get(zone),
                                       change.subject.iri):
                # The seat is already on the device, put there by another
                # individual. Issuing it again is a no-op forward and a LOSS
                # backward: the rollback would delete a membership that was
                # there before this plan ran.
                continue
            out.append(Command(
                target=device,
                command=backend.zone_interface(zone=zone, interface=member),
                rollback=backend.delete_zone_interface(zone=zone, interface=member),
                reason=f"{member} belongs to zone {zone} in the target graph",
                order=ZONE_MEMBERSHIP))
        for zone, member in sorted(before_seats - after_seats):
            if member in self._members(ctx, zone, after_zones.get(zone),
                                       change.subject.iri):
                # Another individual holds this name in the target graph. The seat
                # is not being vacated, it is changing hands, and the device knows
                # nothing about individuals: deleting it would drop a membership
                # the target graph asks for. Two interfaces swapping labels is the
                # case -- each sees its own seat move, the zone's member set does
                # not change at all.
                continue
            # Asked of the whole zone, this individual included: what matters is
            # whether the zone still holds a member once the plan has run, and on a
            # rename this individual is the one that keeps holding it.
            if bctx.zone_members(before_zones[zone]) == (member,) \
                    and not self._members(ctx, zone, after_zones.get(zone), None):
                # The device refuses to commit an empty zone, so unassigning the
                # last member needs a zone-deletion story this compiler does not
                # have; a plan that shipped the delete anyway would fail the whole
                # batch it rides in. A rename is not this case -- the zone keeps a
                # member, under its new name, installed by the loop above.
                raise ValueError(
                    f"{member} is zone {zone}'s last member; the device cannot hold "
                    f"an empty zone")
            out.append(Command(
                target=device,
                command=backend.delete_zone_interface(zone=zone, interface=member),
                rollback=backend.zone_interface(zone=zone, interface=member),
                reason=f"{member} no longer belongs to zone {zone} in the target graph",
                order=ZONE_MEMBERSHIP))
        return out

    @staticmethod
    def _members(ctx, zone: str, iri: str | None, subject: str) -> tuple[str, ...]:
        """What the REST of one graph places in a zone, by name.

        A seat is addressed by name and the device holds names, so whether a
        membership command has any work to do is a question about the ZONE's
        member set and not about this individual alone. Reconciled per individual
        it reads two label swaps under stable IRIs as two independent moves and
        emits `set b; delete a; set a; delete b`, which leaves the zone holding
        one of the two.

        The asker is excluded from the answer. `compile_delta` renders each side
        of a MODIFIED individual as a synthetic ADDED against a single graph, so
        the "previous" member set is read out of the graph that already contains
        the individual's new membership; counting itself, every install would
        look like one somebody else had already made.

        The zone is looked up by label when the individual does not reach it,
        which is the case for a zone it is joining or leaving. A zone absent from
        that graph has no members rather than no answer.
        """
        iri = iri or ctx.zone_iri_by_label(zone)
        return ctx.zone_members(iri, exclude=subject) if iri else ()

    @staticmethod
    def _zones(individual, ctx) -> dict:
        """Zone name -> zone IRI for the zones this interface belongs to.

        The write tools also let an agent state the zone's NAME in place of the
        reference; the literal is accepted only when it names precisely one
        :SecurityZone in the graph.
        """
        zones: dict = {}
        for target in individual.values(PART_OF_ZONE):
            if target.startswith(":") or target.startswith("http"):
                # A zone name, not an interface name: the interface spelling rule does
                # not apply to it and reporting it under that rule would name the wrong
                # individual in the refusal.
                name = ctx.interface_label(target)
                if not name:
                    raise ValueError(
                        f"{individual.iri} joins a zone with no name ({target})")
                zones[name] = target
            else:
                iri = ctx.zone_iri_by_label(target)
                if iri is None:
                    raise ValueError(
                        f"{individual.iri} names zone {target!r}, which resolves to "
                        f"no single :SecurityZone")
                zones[target] = iri
        return zones

    def _rollback(self, change: Change, bctx, backend, interface: str,
                  subinterface: str | None, enabled: bool) -> str:
        """What puts the interface back the way the previous graph describes it.

        The previous *state* rather than the negation of the new one: an ADDED interface,
        or one whose admin status the previous graph did not carry, has no state to
        restore, and asserting `not enabled` there would shut a port that was up.
        Restoring the port to enabled is the safe reading of "nothing was stated" --
        never the one that takes traffic down.
        """
        previous = change.before.value(ADMIN_STATUS) if change.before is not None else None
        restore = self._enabled(previous, change.before.iri) if previous is not None else True
        # The previous label is read through the previous graph for the same reason the
        # forward one is read through the target graph; a renamed interface is not a
        # case the ontology produces, but resolving both sides consistently is what
        # keeps that true rather than assumed.
        old_interface, old_sub = (
            self._interface(change.before, bctx) if change.before is not None else (None, None))
        return backend.interface_admin_state(
            interface=old_interface or interface,
            subinterface=old_sub if old_interface else subinterface,
            enabled=restore)

    @staticmethod
    def _enabled(state: str, iri: str) -> bool:
        """`up`/`down` as a boolean, refusing anything else.

        The vocabulary is closed by SHACL, so a third value means the graph was written
        past its own shapes; mapping it onto one of the two would emit a command the
        graph never asked for. Raising makes it an Unrepresentable instead.
        """
        text = str(state).strip().lower()
        if text == UP:
            return True
        if text == DOWN:
            return False
        raise ValueError(
            f"{iri} carries :interfaceAdminStatus {state!r}; the ontology closes it to "
            f"{UP!r} or {DOWN!r}")

    @staticmethod
    def _interface(individual, ctx) -> tuple[str | None, str | None]:
        """(interface name, subinterface index) as the platform addresses them.

        The label is authoritative, exactly as in the address emitter: the IRI mangles
        dots and slashes out of the name (`:L3_leaf1_ethernet-1_10_0`), so rebuilding it
        from the IRI would have to guess where the separator was.
        """
        label = ctx.interface_name(individual.iri)
        if not label:
            return None, None
        # `ethernet-1/1.0` and `bond0.100` both name a subinterface after a dot.
        if "." in label:
            base, _, index = label.rpartition(".")
            return base, index
        return label, None

    @staticmethod
    def _reason(change: Change, interface: str, state: str) -> str:
        if change.kind is ChangeKind.ADDED:
            return (f"{interface} is present in the target graph as administratively "
                    f"{state} and is not configured here")
        return f"{interface} is administratively {state} in the target graph"


_EMITTER = InterfaceEmitter()
for _cls in CLASSES:
    register(_cls, _EMITTER)
