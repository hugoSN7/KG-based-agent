"""Submit a compiled plan through ANI v0.1.

The plan is already shaped as an `update_config` payload; this validates it against the
rules the ANI enforces and hands it over. Validating here rather than letting the ANI
reject the call keeps the failure attributable: a command this module refuses is a
kg2network bug, a command the ANI refuses after that is a contract drift worth seeing.

Why ANI and not the device's REST interface, which would carry the structured
(path, value) pair a graph delta naturally produces: the benchmark builds its scored
`actions[]` solely from ANI results (`sut/common/ani_report.py` returns [] for anything
that is not an `update_config` or `rollback_config` result). A change applied outside
the ANI is invisible to the score, and its safety check never runs, so the run would
report zero unsafe actions because nothing was inspected. The structured path stays the
right destination; it needs `update_config` to accept a structured form first.
"""
from __future__ import annotations

from typing import Any, Protocol

from .model import Plan

#: Rejected by `ContainerLabANI._validate_native_commands`. Checked here so a bad
#: command is attributed to its emitter rather than surfacing as an opaque ANI error.
FORBIDDEN_PREFIXES = ("sr_cli", "docker", "containerlab")

#: `ContainerLabANI._validate_native_commands` rejects these as the first word: the ANI
#: opens the candidate session and commits it itself. Mirrored here, and kept in step
#: with `benchmarks.platforms.containerlab.ani.SESSION_COMMANDS`, so a plan that grew one is
#: attributed to its emitter rather than surfacing as an opaque ANI error.
SESSION_VERBS = frozenset({"enter", "commit", "discard", "quit", "exit"})


class ANIError(ValueError):
    """A command this module will not submit."""


class ANI(Protocol):
    def dispatch(self, operation: str, arguments: dict[str, Any], *,
                 task: dict[str, Any]) -> dict[str, Any]: ...


def validate(payload: dict[str, Any]) -> None:
    """Reject anything the ANI would reject, before it is sent."""
    dropped = payload.get("dropped_targets")
    if dropped:
        raise ANIError(
            "compiled plan lost forward work for target(s) "
            f"{', '.join(str(target) for target in dropped)}; refusing partial apply")
    changes = payload.get("changes")
    if not isinstance(changes, list) or not changes:
        raise ANIError("update_config requires a non-empty changes list")

    for change in changes:
        if not isinstance(change, dict):
            raise ANIError("a change must be an object")
        target = change.get("target")
        if not isinstance(target, str) or not target:
            raise ANIError("a change carries no target")
        commands = change.get("commands")
        if not isinstance(commands, list) or not commands:
            raise ANIError(f"{target}: change carries no command")
        rollback_commands = change.get("rollback_commands")
        if not isinstance(rollback_commands, list) or not rollback_commands:
            raise ANIError(
                f"{target}: change carries no exact rollback command; refusing "
                "an irreversible transaction")
        for command in commands + rollback_commands:
            if not isinstance(command, str) or not command.strip():
                raise ANIError(f"{target}: change carries an invalid native command")
            if any(character in command
                   for character in ("\x00", "\r", "\n", ";")):
                raise ANIError(
                    f"{target}: ANI takes one native command per entry, got {command!r}")
            if command.lstrip().startswith(FORBIDDEN_PREFIXES):
                raise ANIError(
                    f"{target}: ANI rejects transport wrappers, got {command!r}")
            # Native CLIs recognize all whitespace separators and their verbs are
            # case-insensitive.  Match the execution boundary so spellings such as
            # `COMMIT\tNOW`, vertical-tab and form-feed cannot cross this mirror.
            words = command.split()
            verb = words[0].lower() if words else ""
            if verb in SESSION_VERBS:
                raise ANIError(
                    f"{target}: ANI opens and commits the candidate session itself; "
                    f"session control is rejected, got {command!r}")


def submit(plan: Plan, ani: ANI, *,
           task: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply a plan and return the ANI result.

    Applying half a plan leaves the network in a state neither graph describes,
    which is worse than applying none and saying so — there is deliberately no
    partial-application escape hatch. And only a DELTA_APPLY compilation is a
    mutation authority: a FULL_RENDER plan (or a hand-built plan with no stated
    purpose) is a projection artifact and refuses here, exactly as it does at the
    prepared-apply boundary.
    """
    from .model import CompilePurpose
    if getattr(plan, "purpose", None) is not CompilePurpose.DELTA_APPLY:
        raise ANIError(
            "only a delta-apply compilation may be submitted; this plan was "
            f"compiled for {getattr(plan, 'purpose', None)!r}")
    if plan.unrepresentable:
        raise ANIError(
            f"{len(plan.unrepresentable)} difference(s) could not be expressed as "
            f"commands; applying the rest would leave the network in a third state. "
            f"First: {plan.unrepresentable[0].iri} ({plan.unrepresentable[0].why})")

    payload = plan.to_ani()
    validate(payload)
    return ani.dispatch("update_config", payload, task=task or {})


def rollback(transaction_id: str, ani: ANI, *,
             task: dict[str, Any] | None = None) -> dict[str, Any]:
    """Undo a previous submission through the compensating commands ANI recorded."""
    return ani.dispatch("rollback_config", {"transaction_id": transaction_id},
                        task=task or {})
