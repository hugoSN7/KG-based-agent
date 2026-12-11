""":HookPolicy -> the base-chain jump or ACL binding that consults a ruleset.

Sibling of zone_pair.py. Both classes are :RulesetApplication and both state the same
fact -- this ruleset is consulted here -- but they name the place differently: a zone
pair names an ordered pair of zones, a hook names the traversal point directly. The
second is not derivable from the first. A VyOS base chain can jump into a ruleset no
zone pair covers, and SR Linux has no zone model at all, so its ACL bindings are the
only application form it has.

What the graph does not carry is the VyOS table. `:hookChain` says `forward`, but the
rules live one level below it (`forward filter`, `prerouting raw`) and the two tables
of a chain are two distinct attachment points. The generator keeps the table only in
the hook's label, so it is recovered from there and refused when it cannot be, rather
than defaulting to `filter` and writing the jump into the wrong table.
"""
from __future__ import annotations

from rdflib import RDF

from ..context import _expand
from ..model import Change, ChangeKind, Command
from ..order import HOOK_BINDING, HOOK_RELEASE
from ..backends import backend_for
from ..backends.srlinux import SRLinuxBackend, srl_filter_identity
from . import register

CLASS = ":HookPolicy"

RULESET = ":policyUsesRuleset"
APPLIES_AT = ":policyAppliesAt"
CHAIN = ":hookChain"
#: The classification space below the chain -- the netfilter table on VyOS, the ACL
#: family on SR Linux. Stated by the graph since Hugo's b1540fe; before that the only
#: place it appeared was inside the hook's own name, which is an identity and not a
#: format, so this compiler recovered it by splitting the label. That still runs, for
#: graphs generated before the property existed and only for them.
TABLE = ":hookTable"
ORDER = ":hookOrder"


class HookPolicyEmitter:
    order = HOOK_BINDING

    def emit(self, change: Change, ctx, before_ctx=None) -> list[Command]:
        bctx = before_ctx or ctx
        device = ctx.device_of(change.subject.iri)
        was_on = bctx.device_of(change.subject.iri) if change.before is not None else None
        if device is None:
            device = was_on
        if device is None:
            raise ValueError(f"no device owns {change.subject.iri}")
        backend = backend_for(ctx.kind_of(device))
        if backend is None:
            raise ValueError(f"no backend for platform {ctx.kind_of(device)!r}")

        if change.kind is ChangeKind.REMOVED:
            # One delete withdraws the whole jump rule, but restoring it takes
            # every leaf back. The repeated forward is dropped on the way to ANI
            # and the distinct compensations are kept, so the rollback rebuilds
            # the hook rather than half of it.
            fields = self._native(backend, self._fields(change.before, bctx))
            return [Command(
                target=device,
                command=backend.delete_hook_binding(**fields),
                rollback=line,
                reason=(f"the {fields['chain']} hook applying {fields['ruleset']} is "
                        f"absent from the target graph"),
                order=HOOK_RELEASE,
            ) for line in backend.hook_binding(**fields)]

        fields = self._native(backend, self._fields(change.after, ctx))
        previous = None
        if change.kind is ChangeKind.MODIFIED and change.before is not None:
            try:
                previous = self._native(backend, self._fields(change.before, bctx))
            except ValueError:
                # A before side this emitter cannot render must not veto the forward.
                previous = None

        if previous is not None and was_on is not None and was_on != device:
            # The hook changed device. compile.py already asks the emitter for the
            # before side against the before device, which is what withdraws the old
            # binding there. Issuing that withdrawal again from here would aim it at
            # the new device, which never carried it, and the rollback would install a
            # binding there that never existed.
            previous = None

        if previous is not None and (backend.hook_binding_key(**previous)
                                     != backend.hook_binding_key(**fields)):
            # The hook moved to another seat on the same device. What counts as a seat
            # is the backend's to say: a VyOS base chain keys its jumps by rank and
            # rewrites one in place when only the target changes, while an SR Linux
            # binding is keyed by interface, direction and filter, so naming another
            # filter is a different binding and the old one keeps applying. A
            # generated hook spells all of them into its IRI, so a move arrives as a
            # removal and an addition. An agent names its individuals however it likes,
            # and one that edits the rank in place leaves the old jump standing: the
            # device then carries two jumps where the graph states one, and undoing the
            # plan restores the old one without withdrawing the new.
            return [Command(
                target=device,
                command=backend.delete_hook_binding(**previous),
                rollback=line,
                reason=(f"the hook moved off {self._where(previous)} and the binding "
                        f"it left there is absent from the target graph"),
                order=HOOK_RELEASE,
            ) for line in backend.hook_binding(**previous)] + [Command(
                target=device,
                command=line,
                rollback=backend.delete_hook_binding(**fields),
                reason=(f"the hook sits at {self._where(fields)} in the target graph "
                        f"and is not bound there here"),
                order=HOOK_BINDING,
            ) for line in backend.hook_binding(**fields)]

        undo = self._undo(backend, fields, previous)
        return [Command(
            target=device,
            command=line,
            rollback=undo,
            reason=self._reason(change, fields),
            order=HOOK_BINDING,
        ) for line in backend.hook_binding(**fields)]

    @staticmethod
    def _where(fields: dict) -> str:
        if fields["interface"]:
            return f"{fields['interface']} {fields['chain']}"
        table = f" {fields['table']}" if fields["table"] else ""
        rank = f" rule {fields['order']}" if fields["order"] is not None else ""
        return f"{fields['chain']}{table}{rank}"

    @staticmethod
    def _undo(backend, fields: dict, previous: dict | None) -> str:
        """Compensation for an install that kept its seat and its device.

        Putting back what the hook used to apply is right only when it is the same
        binding, so the caller passes the before side and passes None once it has ruled
        out a change of seat or of device. Recomputing it here instead is what left a
        cross-device move restoring the old interface on the new device, where nothing
        had ever been bound.
        """
        if previous is not None:
            return backend.hook_binding(**previous)[-1]
        return backend.delete_hook_binding(**fields)

    def _fields(self, individual, ctx) -> dict:
        chain = self._literal(individual, CHAIN)
        if not chain:
            raise ValueError(
                f"{individual.iri} states no chain; a hook that names no traversal "
                f"point applies its ruleset nowhere")
        ruleset = self._ruleset(individual, ctx)
        order = self._order(individual)
        attach = self._single(individual, APPLIES_AT)
        interface = self._interface(attach, ctx)
        label = ctx.interface_label(individual.iri) or ""
        table = self._literal(individual, TABLE)
        if table is not None and not str(table).strip():
            # Presence and not truthiness decides. An empty literal is a graph
            # saying "the table is the empty string", which is not the same claim
            # as saying nothing, and falling back on it would answer a stated
            # question with a guess.
            raise ValueError(
                f"{individual.iri} states an empty {TABLE}; a hook either names its "
                f"table or does not carry the property")
        return {
            "chain": chain,
            # Stated wins over recovered without comparing the two. They disagree
            # exactly when the label is not chain-table-rank, which is when the
            # recovery is wrong -- so a mismatch is not evidence against the
            # property, and refusing on one would reject the graphs this reads.
            "table": str(table) if table is not None
                     else self._table(label, chain, order),
            "order": order,
            "ruleset": ruleset,
            "interface": interface,
        }

    @staticmethod
    def _native(backend, fields: dict) -> dict:
        """Replace the graph's ruleset name by the one the device binds.

        The SR Linux security parser spells a ruleset `<name>-<type>` while the
        binding is `acl-filter <name> type <type>`; the delta path splits the
        label the same way (application_reconcile) and the ruleset emitter now
        creates the filter under the native name, so a full render that bound the
        label verbatim would reference a filter it never created. The family the
        label carries must be the one the hook states, or the hook is applying a
        ruleset of another family.
        """
        if not isinstance(backend, SRLinuxBackend):
            return fields
        name, family = srl_filter_identity(fields["ruleset"])
        table = fields.get("table") or SRLinuxBackend._DEFAULT_FAMILY
        if family != table:
            raise ValueError(
                f"hook applies ruleset {fields['ruleset']!r} of family {family} on "
                f"the {table} table; an ACL binding takes a filter of its own family")
        return {**fields, "ruleset": name}

    @staticmethod
    def _table(label: str, chain: str, order: int | None) -> str | None:
        """Table recovered from a hook's label, which the generator builds as
        chain-table-rank.

        The fallback for a graph carrying no `:hookTable`, which is every graph
        generated before that property existed. Returns None when the label does not
        have that shape, which the VyOS backend turns into a refusal. An SR Linux
        label is built from the interface and the direction instead and never
        matches, which is correct: that platform has no table and its backend
        ignores this.
        """
        parts = [p for p in label.split("-") if p]
        if len(parts) < 2 or parts[0] != chain:
            return None
        rest = parts[1:]
        if order is not None and rest[-1] == str(order):
            rest = rest[:-1]
        return "-".join(rest) or None

    def _order(self, individual) -> int | None:
        raw = self._literal(individual, ORDER)
        if raw is None or raw == "":
            return None
        try:
            return int(str(raw))
        except (TypeError, ValueError):
            raise ValueError(
                f"{individual.iri} states a rank of {raw!r}, which is not a rule "
                f"number; first match wins, so an unreadable rank is not a position")

    def _ruleset(self, individual, ctx) -> str:
        target = self._single(individual, RULESET)
        if not target:
            raise ValueError(
                f"{individual.iri} applies no ruleset; a hook consulting nothing is "
                f"not a state the device can hold")
        label = self._name(target, ctx, ctx.ruleset_iri_by_label)
        if not label:
            raise ValueError(
                f"{individual.iri} applies {target}, which resolves to no ruleset")
        return label

    def _interface(self, target: str | None, ctx) -> str | None:
        """Interface name when the hook attaches to one, None when it does not.

        `:policyAppliesAt` deliberately carries no range: a VyOS base chain attaches
        at the device and an SR Linux ACL binding at an interface. Which one it is
        decides what the backend can build, so this answers only for the interface
        case and lets the device case fall through as None.
        """
        if not target:
            return None
        if target.startswith(":") or target.startswith("http"):
            # The device names no interface. Its label is the device name
            # (`firewall`), which would otherwise pass for an interface name.
            if (_expand(target), RDF.type, _expand(":Device")) in ctx.graph:
                return None
            # A reference names one individual, and that individual names its own
            # device, so the label needs no further disambiguation. Requiring it to be
            # unique across the graph refused every interface whose name also exists on
            # another chassis, which is most of them -- `ethernet-1/1.0` on two leaves
            # is the ordinary case, not a conflict.
            return ctx.interface_name(target)
        # A bare name has no owner, so it is accepted only when exactly one interface
        # in the graph answers to it.
        if not ctx.is_interface_name(target):
            return None
        return target if ctx.interface_iri_by_label(target) is not None else None

    @staticmethod
    def _name(target: str, ctx, resolve):
        if target.startswith(":") or target.startswith("http"):
            return ctx.interface_label(target)
        return target if resolve(target) is not None else None

    @staticmethod
    def _literal(individual, predicate: str):
        values = individual.values(predicate)
        if len(values) > 1:
            raise ValueError(
                f"{individual.iri} carries {len(values)} values for {predicate}; "
                f"the graph does not say which applies")
        return values[0] if values else None

    @staticmethod
    def _single(individual, predicate: str) -> str | None:
        return HookPolicyEmitter._literal(individual, predicate)

    @staticmethod
    def _reason(change: Change, fields: dict) -> str:
        where = fields["interface"] or fields["chain"]
        if change.kind is ChangeKind.MODIFIED:
            return (f"the hook at {where} applies {fields['ruleset']} in the target "
                    f"graph and something else here")
        return (f"the hook at {where} applying {fields['ruleset']} is present in the "
                f"target graph and missing here")


register(CLASS, HookPolicyEmitter())
