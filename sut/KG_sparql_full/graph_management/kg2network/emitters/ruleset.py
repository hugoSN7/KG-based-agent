""":FirewallRuleset -> the named ruleset itself: its existence and its default action.

Rules are the FirewallRuleEmitter's job; this covers the container they live in. The
default action is policy that reaches the device -- a ruleset whose default flips from
accept to drop changes what every unmatched packet does -- which is why the class was
kept out of STRUCTURAL and sat in the uncovered set until this emitter existed. It also
fires on whole-ruleset lifecycles: the drop-traffic fault family installs a guard
ruleset, so the repair the graph describes is that ruleset's removal.

Only VyOS expresses it. The security parsers are VyOS-only, so an SR Linux or Linux
:FirewallRuleset in a graph is a generator surprise, and those backends raise rather
than guess -- the change surfaces as Unrepresentable.

A VyOS base chain (`firewall ipv4 forward filter`) is a :FirewallRuleset too: the
one a rankless :HookPolicy of the same name applies. It is never this emitter's.
Its default action is the application reconciler's (`VyOSBaseChainSeat`), the
rules written straight into it are seated below the chain by the firewall
reconciler, and the jumps it holds are :HookPolicy individuals of their own.
"""
from __future__ import annotations

from ..backends import backend_for
from ..model import Change, ChangeKind, Command
from ..order import FILTERING, FILTERING_CONTAINER, RULESET_RELEASE
from . import register

CLASS = ":FirewallRuleset"

DEFAULT_ACTION = ":rulesetDefaultAction"
DEFAULT_ACTIONS = frozenset({"accept", "drop", "reject", "return"})


class FirewallRulesetEmitter:
    order = FILTERING

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        bctx = before_ctx or ctx
        subject = change.subject
        device = ctx.device_of(subject.iri)
        if device is None:
            raise ValueError(f"no device owns {subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")
        name = self._name(subject, ctx)

        if change.kind is ChangeKind.REMOVED:
            # Deleting the name node takes any remaining rules with it. The rules' own
            # removals sort first in the delta (`:FirewallRule_` < `:FirewallRuleset_`),
            # so by the time this runs the ruleset is already empty.
            old = self._optional_action(subject)
            return [Command(
                target=device,
                command=backend.delete_firewall_ruleset(ruleset=name),
                # Without a recorded default the recreation would have to invent one,
                # so the honest rollback is none at all; the rules restore themselves.
                rollback=(backend.firewall_ruleset(ruleset=name,
                                                   default_action=old)
                          if old else None),
                reason=f"ruleset {name} is absent from the target graph",
                order=RULESET_RELEASE,
            )]

        forward = backend.firewall_ruleset(ruleset=name,
                                           default_action=self._action(subject))

        old_name = None
        old_action = None
        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            # The previous state resolves through ITS graph: the label is the
            # device-facing name, and reading it through the target graph would hide
            # the very rename this branch exists to handle.
            old_name = self._name(change.before, bctx)
            old_action = self._optional_action(change.before)

        if old_name is not None and old_name != name:
            # A label edit under a stable IRI is a RENAME: the new-name ruleset is
            # created and the old-name one must come off the device, exactly as a
            # re-destined route sheds its old prefix. Rollback pairing counts on
            # to_ani's within-target reversal: [undo-create, recreate-old] replays as
            # [recreate the old name, delete the new one].
            return [
                Command(
                    target=device, command=forward,
                    rollback=backend.delete_firewall_ruleset(ruleset=name),
                    reason=f"ruleset renamed from {old_name} to {name}",
                    order=FILTERING_CONTAINER,
                ),
                Command(
                    target=device,
                    command=backend.delete_firewall_ruleset(ruleset=old_name),
                    rollback=(backend.firewall_ruleset(ruleset=old_name,
                                                       default_action=old_action)
                              if old_action else None),
                    reason=f"the old-name ruleset {old_name} must come off the device",
                    order=RULESET_RELEASE,
                ),
            ]

        if change.kind is ChangeKind.MODIFIED:
            # Same name, so only the default action moved. A before side that never
            # stated one gets no rollback rather than an invented value.
            rollback = (backend.firewall_ruleset(ruleset=name,
                                                 default_action=old_action)
                        if old_action else None)
            order = self.order
        else:
            rollback = backend.delete_firewall_ruleset(ruleset=name)
            # The container sorts one notch before its rules (see order.py): the
            # reversed compensation then deletes the children before the parent.
            order = FILTERING_CONTAINER
        return [Command(target=device, command=forward, rollback=rollback,
                        reason=self._reason(change, name), order=order)]

    @staticmethod
    def _name(individual, ctx) -> str:
        # The label is authoritative; the IRI fallback takes the LAST segment because
        # the IRIs are `:FirewallRuleset_<device>_<name>` (same rule as the
        # FirewallRuleEmitter's placement).
        return ctx.interface_label(individual.iri) or individual.iri.rsplit("_", 1)[-1]

    @staticmethod
    def _action(individual) -> str:
        """The default action, refusing to invent one.

        Defaulting to drop would write a policy the graph never states, and on a
        permissive ruleset that silently blocks traffic.
        """
        action = FirewallRulesetEmitter._optional_action(individual)
        if action is None:
            raise ValueError(
                f"{individual.iri} has no {DEFAULT_ACTION}; its default is undefined")
        return action

    @staticmethod
    def _optional_action(individual) -> str | None:
        values = individual.values(DEFAULT_ACTION)
        if len(values) > 1:
            raise ValueError(
                f"{individual.iri} states {len(values)} {DEFAULT_ACTION} values; "
                "one native ruleset has one default action")
        if not values:
            return None
        action = str(values[0])
        if action not in DEFAULT_ACTIONS:
            raise ValueError(
                f"{individual.iri} carries unsupported {DEFAULT_ACTION} {action!r}; "
                f"expected {', '.join(sorted(DEFAULT_ACTIONS))}")
        return action

    @staticmethod
    def _reason(change: Change, name: str) -> str:
        if change.kind is ChangeKind.ADDED:
            return f"ruleset {name} is present in the target graph and missing here"
        return f"ruleset {name} default action differs from the target graph"


register(CLASS, FirewallRulesetEmitter())
