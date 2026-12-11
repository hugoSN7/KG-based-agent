""":FirewallRule -> a rule at a position in an ordered ruleset.

Filtering is the one place where a set-shaped diff is not enough. A ruleset is matched
first-hit in ascending order, so the *position* is part of the policy: two rules that
exchange numbers exchange precedence, and a differ reporting "both rules still present"
would call that no change. `fw_order` is therefore identifying, not an attribute that
may drift.

A rule is replaced, never patched. A configuration leaf can be overwritten, but a match
condition that the new version *drops* would survive an overwrite: setting the action and
the protocol says nothing about the source address the old rule carried. Both directions
therefore delete the rule first and rebuild it, so the resulting policy is exactly what
the graph describes and nothing that merely used to be there.

This is also the class kgfv reasons about (shadowing, first-match conflicts), which is
why the reason strings name the position: a plan that renumbers rules should read next to
a verifier report saying which rule was shadowed.
"""
from __future__ import annotations

import re

from rdflib import RDF, RDFS

from ..backends import backend_for
from ..backends.base import firewall_group
from ..context import _expand
from ..model import Change, ChangeKind, Command
from ..order import FILTERING
from . import register

CLASS = ":FirewallRule"

#: What the graph carries for a matcher that constrains nothing, on the address side.
#: The generator mints one `:AddressObject_any` with this prefix, and the port side
#: already pins its own sentinel (`GraphContext.ANY_PORT_SPEC`). Rendering it would
#: put `source address 0.0.0.0/0` on every rule, which no shipped state spells.
ANY_PREFIX = "0.0.0.0/0"

#: Spellings an agent uses for "this matcher constrains nothing". The graph has its
#: own sentinels per side (`0-65535`, `0.0.0.0/0`), and these are the words a model
#: reaches for instead. Read as no constraint rather than refused: refusing them
#: turned repairs that were perfectly clear into unrepresentable diffs, 18 times in
#: one observed episode.
UNCONSTRAINED = {"any", "all", "*", "0.0.0.0/0", "0-65535"}

#: An agent writes a matcher as a plain string where the ontology asks for a
#: reference, the same tolerance the address and route emitters already grant. A
#: literal is read only when it is shaped like the thing it stands for, so a stray
#: label can never be mistaken for "no constraint" and widen the rule.
_PORT_SPEC = re.compile(r"^\d{1,5}(?:-\d{1,5})?$")
_PREFIX_LITERAL = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?$")

#: Predicate names as the ontology declares them (ontologyMultiLayers.ttl). `:fw_flow`
#: carries the protocol as a literal; the destination port is an individual reached
#: through `:fwDestinationPort`. There is no `:fw_protocol` and no
#: `:flowDestinationPort` on a rule.
ORDER = ":fw_order"
ACTION = ":fw_action"
FLOW = ":fw_flow"
ACTION_ALIASES = {
    "accept": "accept",
    "permit": "accept",
    "deny": "drop",
    "drop": "drop",
    "reject": "reject",
}
PROTOCOLS = frozenset({"tcp", "udp", "tcp_udp", "icmp", "gre", "esp", "ah"})
PORT_PROTOCOLS = frozenset({"tcp", "udp", "tcp_udp"})
PORT = ":fwDestinationPort"
IN_RULESET = ":ruleInRuleset"
SOURCE = ":fwSourceAddress"
DESTINATION = ":fwDestinationAddress"
#: The connection states the rule matches on, multi-valued and optional. Added to the
#: ontology after the rest of this list, and the reason it is not just another matcher:
#: on the shipped firewall it is the ONLY condition rule 10 carries, so a rule rendered
#: without it says "accept anything from anywhere" at the top of a ruleset that defaults
#: to drop, and first match wins.
STATE = ":fw_state"

#: What netfilter tracks, which is what VyOS passes through. Closed here as it is in
#: SHACL: a value outside this set is a parser fault, and it would be interpolated into
#: a device path rather than caught.
STATES = ("established", "invalid", "new", "related")


class FirewallRuleEmitter:
    order = FILTERING

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        # A rule keeps its IRI while `:fw_flow`, `:fwDestinationPort` or `:ruleInRuleset` point at
        # different individuals, so the previous rule is rendered through the previous
        # graph. Resolving it through the target graph produced a retraction naming the
        # new rule's fields, which clears nothing.
        bctx = before_ctx or ctx
        subject = change.subject
        device = ctx.device_of(subject.iri)
        if device is None:
            raise ValueError(f"no device owns {subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        if change.kind is ChangeKind.REMOVED:
            ruleset, position = self._placement(change.before, bctx)
            forward = backend.delete_firewall_rule(ruleset=ruleset, order=position)
            undo = backend.firewall_rule(**self._fields(change.before, bctx))
            reason = f"rule {position} of {ruleset} is absent from the target graph"
            return self._pair(device, forward, undo, reason)

        fields = self._fields(change.after, ctx)
        shared = ctx.rule_slot_occupants(change.after.value(IN_RULESET),
                                         fields["order"], exclude=change.after.iri)
        if shared:
            # One position, one rule on the device. Rendering the second individual
            # over the first is silent, and its rollback deletes the position rather
            # than restoring the occupant -- so a plan that moved a rule onto a
            # position an untouched rule already held lost that rule for good.
            raise ValueError(
                f"rule {fields['order']} of {fields['ruleset']} is also described by "
                f"{', '.join(sorted(shared))}; a position holds one rule")
        clear = backend.delete_firewall_rule(
            ruleset=fields["ruleset"], order=fields["order"])
        build = backend.firewall_rule(**fields)

        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            old = self._fields(change.before, bctx)
            was_on = bctx.device_of(change.before.iri)
            if was_on is not None and was_on != device:
                # The rule moved to another device. Its old position is not on THIS
                # one, so deleting it here addresses a ruleset the device never had,
                # and the rollback rebuilds the old rule on the new device beside the
                # one it was meant to remove. `compile_delta` replays the previous
                # rendering as a removal on the device that is losing it, which is
                # the only place that removal belongs -- the same split HookPolicy
                # makes. So this side installs, and undoes only its own install.
                forward = build
                undo = clear
            elif (old["ruleset"], old["order"]) != (fields["ruleset"], fields["order"]):
                # The rule moved to another number or ruleset. The old slot is being
                # vacated entirely, so deleting it whole is right, and the new slot
                # holds nothing this compiler could be destroying.
                forward = backend.delete_firewall_rule(
                    ruleset=old["ruleset"], order=old["order"]) + build
                undo = clear + backend.firewall_rule(**old)
            else:
                # Same slot: overwrite the leaves the graph states and clear only the
                # matchers it dropped. Deleting the rule to rebuild it would take every
                # matcher with it and put back only the ones this compiler renders, so
                # the narrower edit stays even now that `:fw_state` closed the gap that
                # first motivated it -- `description` and the NAT leaves are still
                # unmodelled, and they sit on the same rules.
                forward = self._retract(backend, old, fields) + build
                undo = self._retract(backend, fields, old) + backend.firewall_rule(**old)
            changed = ", ".join(sorted(p.lstrip(":") for p in change.changed_predicates))
            reason = (f"rule {fields['order']} of {fields['ruleset']} differs from the "
                      f"target graph ({changed})")
        else:
            forward = build
            undo = clear
            reason = (f"rule {fields['order']} of {fields['ruleset']} is present in the "
                      f"target graph and missing here")

        return self._pair(device, forward, undo, reason)

    #: The fields a rule matches on. `action` is not among them: every rule has one,
    #: so it is overwritten rather than cleared.
    MATCHERS = ("protocol", "destination_port", "source", "destination", "state")

    #: The matchers whose device node holds SEVERAL values. A `set` on one of these
    #: adds to what is there instead of replacing it, so narrowing the condition --
    #: `established, related` down to `related` -- has to clear the node first. The
    #: single-valued ones are overwritten by their own `set` and clearing them would
    #: only widen the rule for the moment between the two commands.
    MULTI_VALUED = ("state",)

    def _retract(self, backend, old: dict, new: dict) -> list[str]:
        """Commands clearing what `old` stated and `new` does not restate.

        For a single-valued matcher that is "old had one, new has none". For a
        multi-valued one it is "the two sets differ", because the build that
        follows can only add: without the clear, dropping `established` from
        `established, related` leaves the device matching both, which is a wider
        rule than the graph describes and the opposite of the edit asked for.
        """
        out = []
        for matcher in self.MATCHERS:
            was, now = old.get(matcher), new.get(matcher)
            if not was:
                continue
            # A group and an address are two different leaves of the same side, so
            # moving between them clears the old one: the `set` of the new one would
            # otherwise leave both, and the device refuses a side holding both.
            same_leaf = self._leaf_of(was) == self._leaf_of(now)
            if now and same_leaf and not (matcher in self.MULTI_VALUED and was != now):
                continue
            out.append(backend.delete_firewall_rule_matcher(
                ruleset=new["ruleset"], order=new["order"], matcher=matcher,
                value=was if isinstance(was, str) else None))
        return out

    @staticmethod
    def _leaf_of(value) -> str | None:
        """Which leaf of a side a matcher value lives at: its group family or address."""
        group = firewall_group(value) if isinstance(value, str) else None
        return group[0] if group else "address"

    @staticmethod
    def _pair(device: str, forward: list[str], undo: list[str],
              reason: str) -> list[Command]:
        """One Command per forward line, carrying a compensation that survives reversal.

        ANI takes one native command per entry, so a rule is several Commands, and
        `Plan.to_ani` reverses the collected compensations within a target. Attaching the
        undo in reverse here means that reversal restores the intended order.

        The two lists rarely match in length. Surplus compensation lines are attached to
        `None` forward entries rather than to a repeated copy of the last command:
        repeating it would execute that command again on apply, and dropping the lines
        would record a compensation that restores a rule's action and none of its match
        conditions, which reads as a successful rollback while leaving the policy open.
        """
        reversed_undo = list(reversed(undo))
        out: list[Command] = []
        for index, command in enumerate(forward):
            out.append(Command(
                target=device, command=command,
                rollback=reversed_undo[index] if index < len(reversed_undo) else None,
                reason=reason, order=FILTERING))
        for extra in reversed_undo[len(forward):]:
            out.append(Command(target=device, command=None, rollback=extra,
                               reason=reason, order=FILTERING))
        return out

    def _fields(self, individual, ctx) -> dict:
        ruleset, position = self._placement(individual, ctx)
        protocol = self._flow_protocol(individual, ctx)
        destination_port = self._port(individual, ctx)
        if destination_port is not None and protocol not in PORT_PROTOCOLS:
            stated = protocol or "any"
            raise ValueError(
                f"{individual.iri} constrains destination port {destination_port!r} "
                f"but protocol {stated!r} has no transport-port matcher; state tcp, "
                "udp or tcp_udp explicitly")
        return {
            "ruleset": ruleset,
            "order": position,
            "action": self._action(individual),
            "protocol": protocol,
            "destination_port": destination_port,
            "source": self._address(individual.value(SOURCE), ctx),
            "destination": self._address(individual.value(DESTINATION), ctx),
            "state": self._states(individual),
        }

    @staticmethod
    def _ruleset_reference(individual, ctx) -> str:
        """The IRI of the one ruleset the rule belongs to (a label resolved on the
        rule's own device)."""
        references = individual.values(IN_RULESET)
        if len(references) != 1:
            raise ValueError(
                f"{individual.iri} states {len(references)} {IN_RULESET} values; "
                f"a native rule belongs to exactly one ruleset")
        ruleset_iri = references[0]
        if not ruleset_iri.startswith(":") and not ruleset_iri.startswith("http"):
            resolved = ctx.ruleset_iri_by_label(
                ruleset_iri, device=ctx.device_of(individual.iri))
            if resolved is None:
                raise ValueError(
                    f"{individual.iri} names ruleset {ruleset_iri!r}, which resolves "
                    f"to no single :FirewallRuleset")
            ruleset_iri = resolved
        return ruleset_iri

    @staticmethod
    def _placement(individual, ctx) -> tuple[str, int]:
        ruleset_iri = FirewallRuleEmitter._ruleset_reference(individual, ctx)
        resource = _expand(ruleset_iri)
        if (resource, RDF.type, _expand(":FirewallRuleset")) not in ctx.graph:
            raise ValueError(
                f"{individual.iri} points {IN_RULESET} at {ruleset_iri}, which is not "
                f"a :FirewallRuleset")
        labels = tuple(ctx.graph.objects(resource, RDFS.label))
        if len(labels) != 1:
            raise ValueError(
                f"{ruleset_iri} states {len(labels)} labels; its native ruleset name "
                f"is ambiguous")
        ruleset = str(labels[0])

        orders = individual.values(ORDER)
        if len(orders) != 1:
            raise ValueError(
                f"{individual.iri} states {len(orders)} {ORDER} values; a native rule "
                f"has exactly one position")
        try:
            position = int(orders[0])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{individual.iri} carries non-integer {ORDER} {orders[0]!r}") from exc
        if not 1 <= position <= 999999:
            raise ValueError(
                f"{individual.iri} has {ORDER} {position}; native rule ids are "
                f"bounded to 1..999999")
        return ruleset, position

    #: `:fw_flow` is an owl:DatatypeProperty with range xsd:string, so the protocol is
    #: a literal on the rule and is read straight off it. Resolving it as an IRI, as an
    #: earlier version did, silently returned None and every rule lost its protocol.
    @staticmethod
    def _flow_protocol(individual, ctx) -> str | None:
        protocols = individual.values(FLOW)
        if len(protocols) > 1:
            raise ValueError(
                f"{individual.iri} states {len(protocols)} {FLOW} values; one native "
                "rule has at most one protocol matcher")
        protocol = str(protocols[0]) if protocols else None
        # The parser writes "any" for a rule that matches every protocol; VyOS has no
        # `protocol any` node, so the unconstrained matcher is the ABSENCE of the
        # protocol line -- the same reading the port side gives `0-65535`. Only the
        # sentinel maps to None: a stated protocol still always emits (see note above).
        if protocol == "any":
            return None
        if protocol is not None and protocol not in PROTOCOLS:
            raise ValueError(
                f"{individual.iri} carries unsupported {FLOW} {protocol!r}; "
                f"modelled protocols are {', '.join(sorted(PROTOCOLS | {'any'}))}")
        return protocol

    #: The port is NOT a literal: `:fwDestinationPort` points at a :PortObject, the same
    #: shape `:fwDestinationAddress` has on the address side. It replaced a `:fw_port`
    #: literal, and the indirection is the point -- an absent literal read the same as a
    #: rule matching every port, whereas PortObject_any states that case outright.
    #: `port_object_value` maps it back to None, which is what tells the backend to emit
    #: no port line at all.
    #:
    #: A rule may name SEVERAL ports (the generator writes one row per port), so every
    #: value is read, not the first sorted one -- which silently dropped the rest. An
    #: unconstrained matcher among them means the rule matches every port, so None
    #: dominates -- but only a matcher that EXISTS may read that way: a reference that
    #: resolves to nothing is refused, like an unresolvable destination on a route.
    #: The survivors join into one comma list; whether that spelling is expressible is
    #: the backend's call (VyOS takes it, SR Linux refuses a non-single port).
    @staticmethod
    def _port(individual, ctx) -> str | None:
        specs: list[str] = []
        for iri in individual.properties.get(PORT) or ():
            if not iri.startswith(":") and not iri.startswith("http"):
                if iri.strip().lower() in UNCONSTRAINED:
                    # The graph spells the unconstrained matcher `0-65535`, but an
                    # agent writes what it means. Both read as "emit no port line",
                    # which is what the sentinel already meant.
                    return None
                if not _PORT_SPEC.match(iri):
                    raise ValueError(
                        f"{individual.iri} carries {iri!r} as a destination port, "
                        f"which is neither a :PortObject nor a port span")
                if iri == ctx.ANY_PORT_SPEC:
                    return None
                specs.append(iri)
                continue
            spec = ctx.port_object_value(iri)
            if spec is None:
                if not ctx.port_object_is_present(iri):
                    raise ValueError(
                        f"{individual.iri} names {iri}, which resolves to no PortObject")
                return None
            specs.append(spec)
        if not specs:
            return None
        return ",".join(sorted(set(specs), key=lambda spec: (len(spec), spec)))

    @staticmethod
    def _action(individual) -> str:
        """The rule's action, refusing to invent one.

        Defaulting an unspecified action to drop would write a policy the graph never
        states, and on a permissive ruleset that silently blocks traffic.
        """
        actions = individual.values(ACTION)
        if len(actions) != 1:
            raise ValueError(
                f"{individual.iri} states {len(actions)} {ACTION} values; a native "
                f"rule has exactly one action")
        action = str(actions[0])
        if action not in ACTION_ALIASES:
            raise ValueError(
                f"{individual.iri} carries unsupported {ACTION} {action!r}; "
                f"expected {', '.join(ACTION_ALIASES)}")
        return ACTION_ALIASES[action]

    @staticmethod
    def _states(individual) -> tuple[str, ...]:
        """The connection states the rule matches on, sorted, or empty.

        Empty means the rule constrains no state, which is the graph saying it
        matches every state -- an absent triple, not a sentinel. Sorted so the
        rendered command list is stable, since the plan is compared line by line
        to decide whether a MODIFIED rule changed at all.
        """
        # Match SHACL's case-sensitive closed vocabulary. Normalising here alone would
        # accept a graph validation rejects, making validity depend on which entry point
        # happened to process it.
        values = sorted({str(value) for value in individual.values(STATE)})
        unknown = [value for value in values if value not in STATES]
        if unknown:
            raise ValueError(
                f"{individual.iri} matches on connection state "
                f"{', '.join(unknown)}, which netfilter does not track")
        return tuple(values)

    @staticmethod
    def _address(iri: str | None, ctx) -> str | None:
        """The prefix a matcher constrains to, or None when it constrains nothing.

        A reference that resolves to nothing is refused rather than read as None:
        the two look alike here and mean opposite things, and taking a dangling
        reference for "no constraint" installs an accept rule open to everything.
        """
        if not iri:
            return None
        if not iri.startswith(":") and not iri.startswith("http"):
            if iri.strip().lower() in UNCONSTRAINED:
                return None
            if not _PREFIX_LITERAL.match(iri):
                raise ValueError(
                    f"{iri!r} is neither an address individual nor a prefix")
            return None if iri == ANY_PREFIX else iri
        group = ctx.firewall_group(iri)
        if group is not None:
            return group
        value = ctx.address_object_value(iri)
        if value is None:
            if not ctx.port_object_is_present(iri):
                raise ValueError(
                    f"{iri} resolves to no address individual in this graph")
            return None
        return None if value == ANY_PREFIX else value


register(CLASS, FirewallRuleEmitter())
