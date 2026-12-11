""":SecurityZone -> the zone's own terminal action.

The class was structural until the ontology gave a zone something of its own to say.
Everything else about a zone still lives on its members: an interface's
`:interfacePartOfZone` puts it in, a pair's binding steers traffic through a ruleset,
and VyOS creates the zone node as a side effect of the first member. So a zone that
states no default action still compiles to nothing, exactly as before.

`:zoneDefaultAction` is different. It says what happens to traffic arriving at this
zone that no pair covers, which is a decision the device holds and no member states.
A zone defaulting to drop and one defaulting to accept are the same graph without it.
"""
from __future__ import annotations

from ..model import Change, ChangeKind, Command
from ..order import ZONE_DEFAULT
from ..backends import backend_for
from . import register

CLASS = ":SecurityZone"

DEFAULT_ACTION = ":zoneDefaultAction"
ON_DEVICE = ":zoneOnDevice"

#: What the zone model terminates with. `accept` belongs to a ruleset's default, not a
#: zone's: a zone default that accepted everything no pair named would empty the zone
#: model of meaning, and the VyOS 1.5 zone command does not take it. Kept narrow on
#: purpose -- the risk is not symmetric. Emitting an action the device rejects puts a
#: bad line on a box; refusing one it would have taken is a visible refusal a person can
#: answer. (Taken from the VyOS 1.5 zone documentation via review; not verifiable from
#: this repository, whose lab states carry no zone default-action at all.)
ACTIONS = ("drop", "reject")


class SecurityZoneEmitter:
    order = ZONE_DEFAULT

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        bctx = before_ctx or ctx
        after = self._action(change.after) if change.after is not None else None
        before = self._action(change.before) if change.before is not None else None
        if after is None and before is None:
            # A zone that states no terminal action configures nothing, which is the
            # reading this class had before the property existed. Returned empty rather
            # than raised: the MODIFIED path renders each side as an addition and
            # compares the two lists, so a side that configures nothing has to answer
            # with nothing. Raising there aborted the comparison before the real
            # MODIFIED render, and removing a zone's default action compiled to
            # silence.
            return []

        device = ctx.device_of(change.subject.iri) or bctx.device_of(change.subject.iri)
        if device is None:
            raise ValueError(f"no device owns {change.subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        zone = ctx.interface_label(change.subject.iri) or bctx.interface_label(change.subject.iri)
        if not zone:
            raise ValueError(f"{change.subject.iri} has no name")

        if after is None:
            return [Command(
                target=device,
                command=backend.delete_zone_default_action(zone=zone),
                rollback=backend.zone_default_action(zone=zone, action=before),
                reason=f"{zone} states no default action in the target graph",
                order=ZONE_DEFAULT,
            )]
        return [Command(
            target=device,
            command=backend.zone_default_action(zone=zone, action=after),
            rollback=(backend.zone_default_action(zone=zone, action=before) if before
                      else backend.delete_zone_default_action(zone=zone)),
            reason=f"{zone} terminates with {after} in the target graph",
            order=ZONE_DEFAULT,
        )]

    @staticmethod
    def _action(individual) -> str | None:
        values = individual.values(DEFAULT_ACTION)
        if not values:
            return None
        if len(values) > 1:
            raise ValueError(
                f"{individual.iri} states {len(values)} default actions; the graph does "
                f"not say which one terminates the zone")
        action = str(values[0]).lower()
        if action not in ACTIONS:
            raise ValueError(
                f"{individual.iri} terminates with {values[0]!r}, which is not one of "
                f"{', '.join(ACTIONS)}; the action decides whether traffic nobody "
                f"named is delivered")
        return action


register(CLASS, SecurityZoneEmitter())
