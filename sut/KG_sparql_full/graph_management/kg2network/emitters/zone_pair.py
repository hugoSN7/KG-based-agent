""":ZonePairPolicy -> the binding that steers one zone's traffic through a ruleset.

The individual is a Relator: it exists to hold `:policyFromZone`, `:policyToZone` and
`:policyUsesRuleset` together, and the one device command it corresponds to is the
binding line -- the zones and the ruleset it names are other emitters' business. The
zone_pair_ruleset_detached fault is exactly this individual going missing while the
ruleset stays behind, so an ADDED pair in a repair graph compiles to the re-binding.

Order is what makes the binding safe. Installing references a ruleset, so it sorts
after the filtering cluster (ZONE_BINDING); releasing must come before a ruleset's
deletion, because the device refuses to delete a ruleset a zone pair still names, so
removals sort before the whole cluster (ZONE_RELEASE). `Plan.to_ani`'s reversal then
gives rollbacks the same discipline for free.

The ruleset name is read from the graph, never assembled: the shipped states name a
pair's ruleset `{from}-TO-{to}`, but that is the generator's convention, and a
compiler that rebuilt it from the zone labels would silently bind the wrong ruleset
the day the convention moves. A pair that names no ruleset is refused -- binding a
zone pair to nothing is not a state VyOS can hold.
"""
from __future__ import annotations

from ..backends import backend_for
from ..model import Change, ChangeKind, Command
from ..order import ZONE_BINDING, ZONE_RELEASE
from . import register

CLASS = ":ZonePairPolicy"

FROM_ZONE = ":policyFromZone"
TO_ZONE = ":policyToZone"
RULESET = ":policyUsesRuleset"


class ZonePairPolicyEmitter:
    order = ZONE_BINDING

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        bctx = before_ctx or ctx
        subject = change.subject
        device = ctx.device_of(subject.iri)
        if device is None:
            raise ValueError(f"no device owns {subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        if change.kind is ChangeKind.REMOVED:
            fields = self._fields(change.before, bctx)
            return [Command(
                target=device,
                command=backend.delete_zone_pair_binding(
                    to_zone=fields["to_zone"], from_zone=fields["from_zone"]),
                rollback=backend.zone_pair_binding(**fields),
                reason=(f"the {fields['from_zone']}->{fields['to_zone']} binding is "
                        f"absent from the target graph"),
                order=ZONE_RELEASE,
            )]

        fields = self._fields(change.after, ctx)
        build = backend.zone_pair_binding(**fields)

        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            try:
                old = self._fields(change.before, bctx)
            except ValueError:
                # A before side this emitter cannot render (a pair that bound
                # nothing) must not veto the forward: the binding the target graph
                # asks for still installs, compensated by its removal.
                old = None
            if old is None:
                return [Command(
                    target=device, command=build,
                    rollback=backend.delete_zone_pair_binding(
                        to_zone=fields["to_zone"], from_zone=fields["from_zone"]),
                    reason=self._reason(change, fields), order=ZONE_BINDING)]
            if (old["from_zone"], old["to_zone"]) != (fields["from_zone"],
                                                      fields["to_zone"]):
                # The pair moved between zones under a stable IRI: the old binding
                # keeps steering traffic unless it is released first.
                return [
                    Command(target=device,
                            command=backend.delete_zone_pair_binding(
                                to_zone=old["to_zone"], from_zone=old["from_zone"]),
                            rollback=backend.zone_pair_binding(**old),
                            reason=(f"the binding moved from "
                                    f"{old['from_zone']}->{old['to_zone']}"),
                            order=ZONE_RELEASE),
                    Command(target=device, command=build,
                            rollback=backend.delete_zone_pair_binding(
                                to_zone=fields["to_zone"],
                                from_zone=fields["from_zone"]),
                            reason=self._reason(change, fields),
                            order=ZONE_BINDING),
                ]
            # Same pair, different ruleset: the binding node is functional, so a
            # re-issued set overwrites it, and the compensation re-issues the old one.
            rollback = backend.zone_pair_binding(**old) if old["ruleset"] else None
            return [Command(target=device, command=build, rollback=rollback,
                            reason=self._reason(change, fields), order=ZONE_BINDING)]

        return [Command(
            target=device, command=build,
            rollback=backend.delete_zone_pair_binding(
                to_zone=fields["to_zone"], from_zone=fields["from_zone"]),
            reason=self._reason(change, fields),
            order=ZONE_BINDING,
        )]

    def _fields(self, individual, ctx) -> dict:
        return {
            "from_zone": self._zone(individual, FROM_ZONE, ctx),
            "to_zone": self._zone(individual, TO_ZONE, ctx),
            "ruleset": self._ruleset(individual, ctx),
        }

    def _zone(self, individual, predicate: str, ctx) -> str:
        target = self._single(individual, predicate)
        label = self._label_or_literal(target, ctx, ctx.zone_iri_by_label)
        if not label:
            raise ValueError(f"{individual.iri} names no zone through {predicate}")
        return label

    def _ruleset(self, individual, ctx) -> str:
        target = self._single(individual, RULESET)
        label = self._label_or_literal(target, ctx, ctx.ruleset_iri_by_label)
        if not label:
            raise ValueError(
                f"{individual.iri} binds no ruleset; a zone pair steering traffic "
                f"into nothing is not a state the device can hold")
        return label

    @staticmethod
    def _label_or_literal(target: str | None, ctx, resolve) -> str | None:
        """Name behind a reference OR an agent-written name literal.

        The literal path is the same tolerance the address and QoS emitters grant:
        accepted only when the name resolves to precisely one individual of the
        right class, so a stray string cannot bind a zone to nothing.
        """
        if not target:
            return None
        if target.startswith(":") or target.startswith("http"):
            return ctx.interface_label(target)
        return target if resolve(target) is not None else None

    @staticmethod
    def _single(individual, predicate: str) -> str | None:
        targets = individual.values(predicate)
        if len(targets) > 1:
            raise ValueError(
                f"{individual.iri} carries {len(targets)} values for {predicate}; "
                f"the graph does not say which applies")
        return targets[0] if targets else None

    @staticmethod
    def _reason(change: Change, fields: dict) -> str:
        if change.kind is ChangeKind.MODIFIED:
            return (f"the {fields['from_zone']}->{fields['to_zone']} binding differs "
                    f"from the target graph")
        return (f"the {fields['from_zone']}->{fields['to_zone']} binding is present "
                f"in the target graph and missing here")


register(CLASS, ZonePairPolicyEmitter())
