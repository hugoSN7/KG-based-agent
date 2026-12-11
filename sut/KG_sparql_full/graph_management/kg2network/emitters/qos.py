""":QoSRule -> one traffic class of an HTB shaping policy, classifier included.

The rule's own label is the tc classid ("1:10"): that is what the cos parser records as
`scheduler_name`, and no other property carries the position. Its guarantees live in
value objects the rule points at -- :TransmitRate (rate), :Priority (prio) -- and
`:enforceShapingRate` names the circuit's :ShapingRate, which doubles as the class
ceiling: the ontology has no ceil property, and HTB borrowing is capped by the line
rate, which is exactly what the circuit object states. The value objects are read
through the rule that names them (the `:PortObject` situation), so a swapped guarantee
reaches this emitter as a MODIFIED rule through the diff's one-hop closure even though
the rule's own triples never moved.

The classifier travels WITH the class, through `:applyTo` -> :Discriminant ->
`:disc_source_prefix`. A class without its u32 filter still exists and still reports
every `tc class` command as successful, while the traffic it was supposed to guarantee
keeps falling into the qdisc default -- the shaping_policy_removed fault demonstrated
exactly that as a plan that claimed success and repaired nothing. Emitting the filter
here rather than in a Discriminant emitter of its own also fixes the order for free:
installs run class-then-filter, removals run filter-then-class, which the kernel
requires ("HTB class in use" refuses to delete a class a filter still steers into).

The graph does not model the class hierarchy. The parent is derived as `{major}:1`
because every shipped policy is a two-level HTB tree whose root class is `:1`; a policy
with intermediate classes needs the hierarchy modelled before this derivation can
become a graph read. The qdisc and root class themselves have no emitter either: on a
device whose circuit is gone (greenfield), the class build fails LOUDLY at the device,
which is the intended reading -- designing a policy from nothing is the
assured_bandwidth task, not a graph repair.

A class is replaced, never patched: `tc class replace` resets every parameter to what
the message carries, so the render always states rate, ceil and prio together, and the
compensation for a modification is the previous full line, not a delete -- deleting a
live class drops its traffic into the qdisc default, which no rollback should do. One
caveat is inherited from the ontology: a fault that narrowed a LEAF ceiling (the
starve fault does) rolls back to ceil = circuit rate, not to the narrowed value,
because no graph carries a leaf ceiling to restore.
"""
from __future__ import annotations

import re

from ..backends import backend_for
from ..model import Change, ChangeKind, Command
from ..order import QOS
from . import register

CLASS = ":QoSRule"

ACTIVATED_L2 = ":activatedOnL2"
ACTIVATED_L3 = ":activatedOnL3"
TRANSMIT_RATE = ":setTransmitRate"
PRIORITY = ":setPriority"
CIRCUIT = ":enforceShapingRate"
#: What this class may borrow up to. Until the ontology carried it, the circuit's own
#: rate stood in, which is right only when a class may borrow the whole link. Hugo's
#: e092b2d separates the two, and reading the circuit rate for a class that states its
#: own ceiling wrote a contract the graph does not make: a class capped at 8Mbit on a
#: 10Mbit circuit went out uncapped at 10.
CLASS_CEILING = ":enforceClassCeiling"
#: The circuit's own ceiling, one level up. This legacy full-render emitter remains
#: leaf-only; the two-context reconciler reduces sibling claims to one root seat and,
#: with complete native evidence, replaces an existing root class with its exact
#: observed line as compensation. Root qdisc/class creation and deletion remain outside
#: graph ownership rather than being guessed from one leaf rule.
CIRCUIT_CEILING = ":enforceCircuitCeiling"
DISCRIMINANT = ":applyTo"

#: tc spells a classid `major:minor` in hex; anything else is not a class position.
_CLASSID = re.compile(r"^[0-9a-fA-F]+:[0-9a-fA-F]+$")

#: What an agent-written literal must look like to be taken as a value. The write
#: tools let an agent point `:setTransmitRate` at a plain string, and every agent
#: observed so far writes the VALUE there ("2Mbit") rather than re-labelling the
#: value individual. The literal is accepted only when it spells what the predicate
#: carries; anything else stays a refusal, not a guess.
_RATE_LITERAL = re.compile(r"^\d+(\.\d+)?[KMGTkmgt]?[Bb]it$")
_PRIORITY_LITERAL = re.compile(r"^\d+$")


class QoSRuleEmitter:
    order = QOS

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        # The previous guarantees resolve through the previous graph: the rule keeps
        # its IRI while the value objects behind it change their labels.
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
            forward = self._uninstall(backend, fields, bctx)
            undo = self._install(backend, fields)
            reason = (f"traffic class {fields['classid']} on {fields['interface']} "
                      f"is absent from the target graph")
            return self._pair(device, forward, undo, reason)

        fields = self._fields(change.after, ctx)

        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            old = self._fields(change.before, bctx)
            old_device = bctx.device_of(subject.iri)
            if old_device is not None and old_device != device:
                # A rule that moved devices: the old device's cleanup is compile's
                # business (it replays a removal against the previous graph, on the
                # previous target); firing the old slot's delete from HERE would aim
                # it at the new device.
                forward = self._install(backend, fields)
                undo = self._uninstall(backend, fields)
            elif (old["interface"], old["classid"]) != (fields["interface"],
                                                        fields["classid"]):
                # Moved position or interface on the same device: the old slot keeps
                # shaping traffic unless it is cleared, filter before class as always.
                forward = self._uninstall(backend, old, bctx) + self._install(backend, fields)
                undo = self._uninstall(backend, fields) + self._install(backend, old)
            else:
                forward = [backend.qos_class(**self._class_fields(fields))]
                forward += self._filter_delta(backend, old, fields, bctx)
                undo = [backend.qos_class(**self._class_fields(old))]
                undo += self._filter_delta(backend, fields, old, ctx)
            reason = (f"traffic class {fields['classid']} on {fields['interface']} "
                      f"differs from the target graph")
        else:
            forward = self._install(backend, fields)
            undo = self._uninstall(backend, fields)
            reason = (f"traffic class {fields['classid']} on {fields['interface']} "
                      f"is present in the target graph and missing here")

        return self._pair(device, forward, undo, reason)

    # -- rendering --------------------------------------------------------------
    def _install(self, backend, fields: dict) -> list[str]:
        lines = [backend.qos_class(**self._class_fields(fields))]
        if fields["prefix"]:
            lines.append(backend.qos_filter(**self._filter_fields(fields)))
        return lines

    @staticmethod
    def _refuse_shared_band(ctx, fields: dict) -> None:
        """Refuse to clear a classifier whose priority band holds another class.

        `tc filter del ... prio N u32` takes the whole band, so removing one
        classifier out of a shared band takes the sibling's with it and the plan
        reports success while its traffic falls into the qdisc default.
        """
        reader = getattr(ctx, "qos_classifier_band", None)
        if reader is None or not fields["prefix"] or not fields["interface_iri"]:
            return
        band = reader(interface=fields["interface_iri"], priority=fields["priority"])
        if len(band) > 1:
            raise ValueError(
                f"the classifier for {fields['classid']} shares priority "
                f"{fields['priority']} with {', '.join(b for b in band if b != fields['classid'])}"
                f"; a u32 filter is deleted by its priority band and the siblings "
                f"would go with it")

    def _uninstall(self, backend, fields: dict, ctx=None) -> list[str]:
        lines = []
        if fields["prefix"]:
            if ctx is not None:
                self._refuse_shared_band(ctx, fields)
            lines.append(backend.delete_qos_filter(
                interface=fields["interface"], handle=fields["handle"],
                priority=fields["priority"], classid=fields["classid"]))
        lines.append(backend.delete_qos_class(
            interface=fields["interface"], classid=fields["classid"]))
        return lines

    def _filter_delta(self, backend, old: dict, new: dict, ctx=None) -> list[str]:
        """Filter commands turning `old`'s classifier into `new`'s.

        The class line is rendered unconditionally by the caller (replace is
        idempotent); the filter is not, so only a genuine difference emits, and a
        changed match clears the old filter before installing the new one.

        That clearing is the same whole-band delete the uninstall path already refuses
        to issue on a shared band, and it was reachable from here without the guard: a
        classifier whose prefix an agent edited took its siblings' filters down with it
        and the plan reported success while their traffic fell into the qdisc default.
        """
        old_key = self._filter_key(old)
        new_key = self._filter_key(new)
        if old_key == new_key:
            return []
        lines = []
        if old_key is not None:
            if ctx is not None:
                self._refuse_shared_band(ctx, old)
            lines.append(backend.delete_qos_filter(
                interface=old["interface"], handle=old["handle"],
                priority=old["priority"], classid=old["classid"]))
        if new_key is not None:
            lines.append(backend.qos_filter(**self._filter_fields(new)))
        return lines

    @staticmethod
    def _filter_key(fields: dict) -> tuple | None:
        if not fields["prefix"]:
            return None
        return (fields["interface"], fields["handle"], fields["priority"],
                fields["prefix"], fields["classid"])

    @staticmethod
    def _class_fields(fields: dict) -> dict:
        return {key: fields[key] for key in
                ("interface", "classid", "parent", "rate", "ceil", "priority")}

    @staticmethod
    def _filter_fields(fields: dict) -> dict:
        return {"interface": fields["interface"], "handle": fields["handle"],
                "priority": fields["priority"], "prefix": fields["prefix"],
                "classid": fields["classid"]}

    @staticmethod
    def _pair(device: str, forward: list[str], undo: list[str],
              reason: str) -> list[Command]:
        # Same alignment as the FirewallRule emitter: one Command per forward line,
        # compensations attached in reverse so Plan.to_ani's reversal restores the
        # intended order, surplus compensation lines on None forward entries.
        reversed_undo = list(reversed(undo))
        out: list[Command] = []
        for index, command in enumerate(forward):
            out.append(Command(
                target=device, command=command,
                rollback=reversed_undo[index] if index < len(reversed_undo) else None,
                reason=reason, order=QOS))
        for extra in reversed_undo[len(forward):]:
            out.append(Command(target=device, command=None, rollback=extra,
                               reason=reason, order=QOS))
        return out

    # -- graph reads ------------------------------------------------------------
    def _fields(self, individual, ctx) -> dict:
        classid = self._classid(individual, ctx)
        handle = classid.split(":", 1)[0]
        priority = self._resolve(self._single(individual, PRIORITY), ctx,
                                 _PRIORITY_LITERAL, "priority")
        prefix = self._prefix(individual, ctx)
        if prefix and not priority:
            # The u32 filter is installed AT a priority; inventing one would place
            # the classifier at a precedence the graph never stated.
            raise ValueError(
                f"{individual.iri} classifies {prefix} but states no priority "
                f"to install the filter at")
        interface_iri = self._interface_iri(individual)
        return {
            "interface": self._interface(individual, ctx),
            "interface_iri": interface_iri,
            "classid": classid,
            # Two-level HTB assumption documented above: the root class is `:1`.
            "parent": f"{handle}:1",
            "handle": handle,
            "rate": self._rate(individual, ctx),
            "ceil": self._ceiling(individual, ctx),
            "priority": priority,
            "prefix": prefix,
        }

    def _ceiling(self, individual, ctx) -> str | None:
        """What this class may borrow up to.

        Absent and unresolvable are different answers and must not share a branch. A
        rule that states no class ceiling is a graph written before the term, and the
        circuit's own rate is the reading it was written under. A rule that states one
        and points it at something with no readable value is a rule whose cap cannot be
        honoured, and falling back there widens the class the graph explicitly capped.
        """
        stated = self._single(individual, CLASS_CEILING)
        if stated is None:
            return self._resolve(self._single(individual, CIRCUIT), ctx,
                                 _RATE_LITERAL, "circuit rate")
        ceiling = self._resolve(stated, ctx, _RATE_LITERAL, "class ceiling")
        if not ceiling:
            raise ValueError(
                f"{individual.iri} caps its class at {stated}, which carries no "
                f"readable rate; the circuit rate is not a substitute for a cap the "
                f"graph states")
        return ceiling

    def _prefix(self, individual, ctx) -> str | None:
        target = self._single(individual, DISCRIMINANT)
        if not target:
            return None
        return ctx.discriminant_prefix(target)

    @staticmethod
    def _single(individual, predicate: str) -> str | None:
        """The predicate's one value, refusing a fork.

        The generator keys QoS rows on (device, scheduler_name), so two interfaces
        carrying the same classid collapse into ONE rule individual with two values
        per predicate. Rendering whichever sorts first would rewrite the wrong
        interface's guarantees; a fork is the generator's collision surfacing, and it
        is refused, not resolved.
        """
        targets = individual.values(predicate)
        if len(targets) > 1:
            raise ValueError(
                f"{individual.iri} carries {len(targets)} values for {predicate}; "
                f"the graph does not say which applies")
        return targets[0] if targets else None

    @staticmethod
    def _classid(individual, ctx) -> str:
        # The rule's own label is a tc classid, `1:10`, not an interface name; the
        # regex below is what constrains it.
        label = ctx.interface_label(individual.iri)
        if not label or not _CLASSID.match(label):
            # The IRI mangles the colon out of the classid (`QoSRule_wan1_1_10`), so
            # reconstructing it from the IRI would guess where the split was.
            raise ValueError(
                f"{individual.iri} carries no classid label; its position is undefined")
        return label

    def _interface_iri(self, individual) -> str | None:
        """The interface individual this rule shapes, as the graph names it."""
        for predicate in (ACTIVATED_L2, ACTIVATED_L3):
            target = self._single(individual, predicate)
            if target and (target.startswith(":") or target.startswith("http")):
                return target
        return None

    def _interface(self, individual, ctx) -> str:
        for predicate in (ACTIVATED_L2, ACTIVATED_L3):
            target = self._single(individual, predicate)
            if target:
                label = ctx.interface_name(target)
                if label:
                    return label
        raise ValueError(f"{individual.iri} names no interface to shape")

    def _rate(self, individual, ctx) -> str:
        """The guaranteed rate, refusing to invent one.

        Defaulting an unstated rate would write a bandwidth contract the graph never
        made; on a starved class that silently re-starves it.
        """
        rate = self._resolve(self._single(individual, TRANSMIT_RATE), ctx,
                             _RATE_LITERAL, "rate")
        if not rate:
            raise ValueError(
                f"{individual.iri} has no {TRANSMIT_RATE}; its guarantee is undefined")
        return rate

    @staticmethod
    def _resolve(target: str | None, ctx, literal: re.Pattern, what: str) -> str | None:
        """Value behind a reference OR an agent-written literal, refusing garbage.

        The generated graphs point these predicates at value individuals; the agents'
        write tools also let them state the value as a plain string in place of the
        reference. The literal path is validated against the shape the predicate
        carries, so a stray label cannot become a rate.
        """
        if not target:
            return None
        if target.startswith(":") or target.startswith("http"):
            value = ctx.qos_value(target)
            if value is None:
                return None
            if not literal.match(value):
                # The reference path used to skip this check, so a value node carrying
                # `:rateValue "friendly cap"` reached tc verbatim. A value is validated
                # by what it is, not by how the graph pointed at it.
                raise ValueError(
                    f"{target} carries {value!r} as its {what}, which is not a value "
                    f"this platform accepts")
            return value
        if target.upper() == "N/A":
            return None
        if literal.match(target):
            return target
        raise ValueError(
            f"{target!r} is neither a value individual nor a recognisable {what}")


register(CLASS, QoSRuleEmitter())
