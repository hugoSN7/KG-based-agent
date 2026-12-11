"""Data carried between the diff, the emitters and the ANI adapter.

Nothing here is specific to a vendor, a device kind or an ontology class. The diff
produces `Individual` and `Delta`; an emitter turns a `Change` into `Command`s; the
adapter groups them per target. Adding a class or a vendor never touches this file.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class NotConfiguration(Exception):
    """An individual an emitter recognises but that configures no device.

    Distinct from a coverage gap: an address no interface carries, or a marker that
    exists for something else to point at, is not a repair anyone can make. Reporting
    it as Unrepresentable vetoed plans that had nothing to do with it, and returning
    no commands silently hid it. The compiler records it as ignored.
    """


class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"


@dataclass(frozen=True)
class Individual:
    """One node of the graph, with its class and its outgoing properties.

    An emitted command corresponds to an individual, not to a triple: a static route
    is one `set ... static-routes route ...` line even though it carries five
    properties. Diffing at the triple level would split that command into fragments
    that cannot be reassembled without re-reading the graph.
    """

    iri: str
    classes: frozenset[str]
    properties: dict[str, tuple[str, ...]]  # predicate -> sorted values
    device: str | None = None  # resolved owner, when one can be determined

    def value(self, predicate: str) -> str | None:
        """First value, for a predicate the caller knows is single-valued.

        Use `values` where a second object would change the command; answering with
        `values[0]` there compiles a multi-valued fact as if it were single and drops
        the rest without saying so.
        """
        values = self.properties.get(predicate)
        return values[0] if values else None

    def values(self, predicate: str) -> tuple[str, ...]:
        """Every value, sorted. Empty when the predicate is absent."""
        return self.properties.get(predicate, ())


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    before: Individual | None
    after: Individual | None

    @property
    def subject(self) -> Individual:
        """The individual the change is about: the surviving side."""
        return self.after or self.before  # type: ignore[return-value]

    @property
    def changed_predicates(self) -> frozenset[str]:
        if self.kind is not ChangeKind.MODIFIED or not (self.before and self.after):
            return frozenset()
        keys = set(self.before.properties) | set(self.after.properties)
        return frozenset(
            k for k in keys
            if self.before.properties.get(k) != self.after.properties.get(k)
        )


@dataclass(frozen=True)
class Command:
    """One native command for one device, with the command that undoes it.

    `rollback` is not optional by convention: ANI records it at submission time, and a
    transaction with no compensating command cannot be rolled back later.
    """

    target: str
    #: None when this entry exists only to carry a compensating line that has no forward
    #: counterpart, which happens when undoing a change needs more steps than making it.
    command: str | None
    rollback: str | None
    reason: str
    order: int  # lower runs first; see order.py
    #: IRI of the individual this command realises. Stamped by `compile_delta`, so an
    #: emitter never has to carry it. `changes_between` needs it to tell a real
    #: configuration difference from a coverage gap: an individual that renders on one
    #: side and raises on the other produces a pure add or a pure remove that looks
    #: exactly like a change the network actually made.
    iri: str | None = None
    #: True when `rollback` restores a state the previous graph did not state, which
    #: an emitter may choose rather than leaving a command uncompensated. It is a
    #: safe default and not an assertion about the device, so an audit comparing two
    #: compensations must not read it as a claim that contradicts one.
    rollback_inferred: bool = False


@dataclass(frozen=True)
class NativeSeat:
    """Semantic identity of one place in a device's native configuration.

    ``kind`` names the resource family and ``key`` names the place inside that
    family.  Neither is derived from rendered command text: a Linux ``ip`` line and
    an SR Linux YANG line can therefore identify the same kind of resource without a
    command parser, while two equal-looking lines may still address distinct seats.
    The device is deliberately not part of the key because :class:`NativeMutation`
    already carries its target.
    """

    kind: str
    key: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.kind:
            raise ValueError("a native seat requires a kind")
        object.__setattr__(self, "key", tuple(self.key))


@dataclass(frozen=True)
class NativeMutation:
    """One indivisible transition of a semantic native seat.

    ``forward`` and ``rollback`` are complete command blocks in their executable
    order.  The rollback block is independently rendered; it is not line-paired with
    ``forward`` and must never be reversed internally.  This is the migration target
    for emitters whose state transition spans several native commands.  Legacy
    :class:`Command` remains supported alongside it while emitters migrate.
    """

    target: str
    seat: NativeSeat
    forward: tuple[str, ...]
    rollback: tuple[str, ...]
    reason: str
    order: int
    provenance: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "forward", tuple(self.forward))
        object.__setattr__(self, "rollback", tuple(self.rollback))
        object.__setattr__(self, "provenance", frozenset(self.provenance))
        if not self.target:
            raise ValueError("a native mutation requires a target")
        if not self.forward:
            raise ValueError("a native mutation requires at least one forward command")
        if any(not line for line in self.forward):
            raise ValueError("a native mutation carries an empty forward command")
        if not self.rollback:
            raise ValueError("a native mutation requires an exact rollback block")
        if any(not line for line in self.rollback):
            raise ValueError("a native mutation carries an empty rollback command")


@dataclass(frozen=True)
class NativeCommit:
    """Mutations which must share one backend candidate and commit boundary.

    Ordering bands arrange independent commits; they cannot express that two changes
    are valid only when the device validates their combined final candidate.  This
    wrapper is that stronger contract.  Its mutations execute in the declared order,
    their rollback blocks execute in reverse mutation order, and no unrelated target
    can split the resulting ANI change.
    """

    target: str
    mutations: tuple[NativeMutation, ...]
    reason: str
    order: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "mutations", tuple(self.mutations))
        if not self.target:
            raise ValueError("a native commit requires a target")
        if not self.mutations:
            raise ValueError("a native commit requires at least one mutation")
        wrong_targets = sorted({mutation.target for mutation in self.mutations
                                if mutation.target != self.target})
        if wrong_targets:
            raise ValueError(
                f"one native commit cannot span targets {self.target!r} and "
                f"{', '.join(wrong_targets)!r}")
        seats = [mutation.seat for mutation in self.mutations]
        if len(set(seats)) != len(seats):
            raise ValueError("one native commit mutates a semantic seat more than once")


@dataclass
class Unrepresentable:
    """A difference no registered emitter could turn into a command.

    Reported rather than dropped: a silent skip makes "the graph changed but nothing
    was applied" look like success.
    """

    iri: str
    classes: tuple[str, ...]
    kind: str
    why: str


class CompilePurpose(str, Enum):
    """What the compiled plan is FOR, stated by the caller and never inferred.

    A full render is a coverage/projection artifact: it treats every individual
    as ADDED and legitimately walks past descriptive facts no backend expresses.
    A delta apply is a mutation authority: every authored difference must either
    compile or refuse by name. Inferring the purpose from context identity made
    the exactness audit depend on an accident of plumbing.
    """

    DELTA_APPLY = "delta-apply"
    FULL_RENDER = "full-render"


@dataclass(frozen=True)
class BoundaryIssue:
    """A subject the comparison could not judge symmetrically.

    The diff compares individuals it can see on both sides under one
    disposition. A subject whose disposition changes between the graphs
    (a `factKind` flip, a node losing every rdf:type) or whose asserted class
    set changed is outside that contract: dropping it silently lets the rest of
    the delta dispatch while this edit evaporates. The diff records the fact;
    a delta-apply compilation turns it into a named refusal.
    """

    iri: str
    kind: str  # "disposition" | "class"
    detail: str


@dataclass
class Delta:
    changes: list[Change] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # observed / deployment-default
    #: Subjects the comparison could not judge symmetrically; see BoundaryIssue.
    boundary: list[BoundaryIssue] = field(default_factory=list)

    def by_class(self, cls: str) -> list[Change]:
        return [c for c in self.changes if cls in c.subject.classes]


@dataclass
class Plan:
    #: What this plan was compiled FOR. Only a DELTA_APPLY plan may become a
    #: prepared payload; a FULL_RENDER plan is a projection artifact.
    purpose: "CompilePurpose" = None  # type: ignore[assignment]  # set by compile_delta
    commands: list[Command] = field(default_factory=list)
    unrepresentable: list[Unrepresentable] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    #: Individuals of a class that configures nothing; see emitters.STRUCTURAL.
    structural: list[str] = field(default_factory=list)
    #: Seat-aware, atomic transitions.  Kept separate from `commands` so the legacy
    #: text de-duplication cannot split or swallow a structured mutation while the
    #: emitters migrate one family at a time.
    mutations: list[NativeMutation] = field(default_factory=list)
    #: Explicit backend commit boundaries. Unlike adjacent mutations, these never
    #: merge with or split around another target's globally ordered work.
    commits: list[NativeCommit] = field(default_factory=list)
    #: Device families captured from the compilation context. Linux lacks a native
    #: candidate transaction, so its entries must remain one command per ANI change;
    #: candidate-based platforms may retain a multi-line native mutation.
    target_kinds: dict[str, str] = field(default_factory=dict)

    def to_ani(self) -> dict[str, Any]:
        """Group into the ANI payload without opening an atomic mutation.

        Legacy :class:`Command` entries retain their exact text-level de-duplication
        behaviour.  A :class:`NativeMutation`, by contrast, is already reconciled by
        semantic seat: all of its forward lines are retained as one block, even when
        they repeat another line, and its independently rendered rollback block stays
        in executable order.  Mixing the two forms is supported; legacy entries sort
        before mutations only when both have the same order and target, because two
        separate input lists carry no cross-list insertion order.
        """
        # One group per contiguous run of the globally sorted stream, not one per
        # target. Collapsing a target's commands into a single group destroyed the
        # ordering the bands exist to state: a plan that enables an interface on leaf2
        # (10), releases a hook on leaf1 (36) and binds it on leaf2 (42) came out as
        # `leaf2 [enable, bind]` then `leaf1 [release]`, so the bind was issued before
        # the release and the rollback restored the old binding before removing the new
        # one. `ContainerLabANI` applies groups in list order and reverses them to roll
        # back, so repeating a target across runs is what keeps the order it was sorted
        # into.
        # The source rank supplies the only deterministic answer for an equal-key
        # mixed plan.  It has no effect on an all-legacy or all-mutation plan, whose
        # insertion order remains stable under the sort.
        stream: list[
            tuple[int, str, int, int, Command | NativeMutation | NativeCommit]
        ] = [
            (command.order, command.target, 0, index, command)
            for index, command in enumerate(self.commands)
        ]
        stream.extend(
            (mutation.order, mutation.target, 1, index, mutation)
            for index, mutation in enumerate(self.mutations)
        )
        stream.extend(
            (commit.order, commit.target, 2, index, commit)
            for index, commit in enumerate(self.commits)
        )

        runs: list[dict[str, Any]] = []
        for _, target, _, _, item in sorted(stream, key=lambda entry: entry[:4]):
            linux_target = self.target_kinds.get(target) == "linux"
            if isinstance(item, NativeCommit):
                if linux_target and (sum(len(mutation.forward)
                                         for mutation in item.mutations) != 1
                                     or sum(len(mutation.rollback)
                                            for mutation in item.mutations) != 1):
                    raise ValueError(
                        f"Linux target {target} cannot execute a multi-command "
                        "NativeCommit atomically")
                entry = {
                    "target": target,
                    "commands": [],
                    "rollback_blocks": [],
                    "reason": [],
                    "legacy_commands": [],
                    "legacy_rollbacks": [],
                    "sealed": True,
                }
                if item.reason:
                    entry["reason"].append(item.reason)
                for mutation in item.mutations:
                    entry["commands"].extend(mutation.forward)
                    entry["rollback_blocks"].append(mutation.rollback)
                    if mutation.reason not in entry["reason"]:
                        entry["reason"].append(mutation.reason)
                runs.append(entry)
                continue

            if isinstance(item, NativeMutation) and linux_target \
                    and (len(item.forward) != 1 or len(item.rollback) != 1):
                raise ValueError(
                    f"Linux native seat {item.seat.kind}/{item.seat.key} must have "
                    "one forward command and one compensation")
            if (not runs or runs[-1]["target"] != target
                    or runs[-1]["sealed"] or linux_target):
                runs.append({
                    "target": target,
                    "commands": [],
                    # Blocks are reversed as units at the end.  A legacy block has
                    # one line; a native mutation block may have several lines whose
                    # internal order is already the order the backend must execute.
                    "rollback_blocks": [],
                    "reason": [],
                    "legacy_commands": [],
                    "legacy_rollbacks": [],
                    "sealed": linux_target,
                })
            entry = runs[-1]

            if isinstance(item, NativeMutation):
                # No command-text identity rule applies here.  The projector/planner
                # owns semantic de-duplication by `seat`, and opening this block would
                # reintroduce the line-pairing bug this representation removes.
                entry["commands"].extend(item.forward)
                if item.rollback:
                    entry["rollback_blocks"].append(item.rollback)
                if item.reason not in entry["reason"]:
                    entry["reason"].append(item.reason)
                continue

            cmd = item
            # A duplicate forward drops its rollback with it: keeping the compensation
            # of a command that is no longer in the list would undo the surviving copy
            # twice, which on a `delete`-shaped compensation is not idempotent. Scoped
            # to the run rather than the target: two individuals rendering one line in
            # ONE band are the case this exists for, while the same line arriving in two
            # different bands is the plan saying it wants that line at two points, and
            # dropping one would move the survivor.
            if cmd.command is not None:
                if cmd.command in entry["legacy_commands"]:
                    # The forward is a repeat, but its compensation need not be: two
                    # individuals rendering the same line can undo it differently, and
                    # dropping the second undo left a rollback that restored a rule and
                    # then deleted it again. Only a compensation that is ALSO already
                    # queued is dropped with the duplicate.
                    if (cmd.rollback and not cmd.rollback_inferred
                            and cmd.rollback not in entry["legacy_rollbacks"]):
                        entry["legacy_rollbacks"].append(cmd.rollback)
                        entry["rollback_blocks"].append((cmd.rollback,))
                    elif cmd.rollback_inferred:
                        # A compensation restoring a state its graph never stated
                        # adds nothing to a line that already carries one, and
                        # composed with it the leaf's restored value came down to
                        # which individual happened to compile first. The asserted
                        # one is the only claim about the device here.
                        pass
                    if cmd.reason not in entry["reason"]:
                        entry["reason"].append(cmd.reason)
                    continue
                entry["commands"].append(cmd.command)
                entry["legacy_commands"].append(cmd.command)
            # Distinct forwards can share one compensation, which is what a hook that
            # moved renders: two lines install the new binding and one delete withdraws
            # it. Queuing that delete once per line issued it twice.
            if cmd.rollback and cmd.rollback not in entry["legacy_rollbacks"]:
                entry["legacy_rollbacks"].append(cmd.rollback)
                entry["rollback_blocks"].append((cmd.rollback,))
            if cmd.reason not in entry["reason"]:
                entry["reason"].append(cmd.reason)

        changes = []
        dropped: list[str] = []
        for entry in runs:
            if not entry["commands"]:
                # Compensation with nothing to compensate. The ANI rejects an empty
                # command list, so the entry cannot be sent; recorded rather than
                # dropped silently, because the compensation it carried is now lost.
                dropped.append(entry["target"])
                continue
            # ANI reverses change groups but replays each stored list forward.  Reverse
            # mutation/legacy units here, while retaining the executable order inside
            # every structured rollback block.  With ANI's group reversal this is the
            # reverse of the whole forward mutation stream, without ever reversing a
            # mutation's component lines.
            rollback_commands = [
                line
                for block in reversed(entry["rollback_blocks"])
                for line in block
            ]
            changes.append({
                "target": entry["target"],
                "commands": entry["commands"],
                "rollback_commands": rollback_commands,
                "reason": "; ".join(entry["reason"]),
            })
        payload: dict[str, Any] = {"changes": changes}
        if dropped:
            payload["dropped_targets"] = sorted(dropped)
        return payload
