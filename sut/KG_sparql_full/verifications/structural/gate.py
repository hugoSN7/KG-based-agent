"""The structural gate of a graph write: a write may not break a rule of the shapes that held before it.

The graph a build gives is not always conforming: a pipeline's gap, or the injected fault itself, can break a shape.
Those violations are not the model's to answer for. So the gate is differential: the graph before the write is
validated once (`prime`, in a thread, as soon as the graph is loaded), the graph after it each time (`judge`), and the
write is refused when the second has a violation the first did not (`Verdict.new`). The violations the write removed
come back too (`Verdict.fixed`). Once a write is kept (`accept`), its graph's violations are the next write's
baseline: no graph is validated twice.

Off (`enabled=False`, `KG_SPARQL_FULL_SHACL=off`), the gate checks nothing and says so (`Verdict.checked`). A
validation that fails (pyshacl's own error) checks nothing either, and says why (`Verdict.error`): the write is not
refused for the validator's fault.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from rdflib import Graph

from . import shacl


@dataclass(frozen=True)
class Verdict:
    """What the gate says of one graph: the violations it adds to the baseline, those it removes, how many it has."""

    checked: bool
    new: tuple[shacl.Violation, ...] = ()
    fixed: tuple[shacl.Violation, ...] = ()
    remaining: int = 0
    seconds: float = 0.0
    report: shacl.Report | None = field(default=None, repr=False)
    #: Why nothing was checked although the gate is on: the baseline or the graph could not be validated.
    error: str | None = None

    @property
    def blocked(self) -> bool:
        return any(violation.blocking for violation in self.new)


class StructuralGate:
    """The baseline of the graph the writes start from, and the verdict on each graph a write would leave."""

    def __init__(self, enabled: bool = True, *,
                 validate: Callable[[Graph], shacl.Report] | None = None) -> None:
        self.enabled = enabled
        self._validate = validate or (lambda graph: shacl.validate(graph))
        self._baseline: shacl.Report | None = None
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def prime(self, graph: Graph, *, background: bool = True) -> None:
        """Validate the graph the writes start from: in a thread, so that the first write rarely waits for it."""
        if not self.enabled:
            return
        snapshot = Graph()
        snapshot += graph

        def run() -> None:
            try:
                self._baseline = self._validate(snapshot)
            except BaseException as exc:  # noqa: BLE001 - said when a write needs the baseline
                self._error = exc

        with self._lock:
            self._baseline, self._error = None, None
            if background:
                self._thread = threading.Thread(target=run, name="shacl-baseline", daemon=True)
                self._thread.start()
            else:
                self._thread = None
                run()

    def baseline(self) -> shacl.Report:
        """The baseline's violations, waiting for `prime` if it still runs."""
        thread = self._thread
        if thread is not None:
            thread.join()
        if self._error is not None:
            raise RuntimeError(f"the graph's baseline could not be validated: {self._error}") from self._error
        if self._baseline is None:
            raise RuntimeError("the graph's baseline was never validated (prime)")
        return self._baseline

    @property
    def baseline_ready(self) -> bool:
        return self._baseline is not None

    def judge(self, after: Graph) -> Verdict:
        """The violations of `after` that the baseline does not have, and those of the baseline it does not have."""
        if not self.enabled:
            return Verdict(checked=False)
        try:
            before = self.baseline()
            report = self._validate(after)
        except Exception as exc:  # noqa: BLE001 - a validator that fails checks nothing, and the verdict says why
            return Verdict(checked=False, error=f"{type(exc).__name__}: {exc}"[:300])
        known, now = before.keys(), report.keys()
        new = tuple(violation for violation in report.violations if violation.key() not in known)
        fixed = tuple(violation for violation in before.violations if violation.key() not in now)
        return Verdict(True, new, fixed, len(report.violations), report.seconds, report)

    def accept(self, verdict: Verdict) -> None:
        """A kept write: its graph's violations are the next baseline."""
        if verdict.checked and verdict.report is not None:
            with self._lock:
                self._thread, self._baseline, self._error = None, verdict.report, None

    def state(self) -> dict[str, Any]:
        """What the record says of the gate."""
        baseline = self._baseline
        return {"enabled": self.enabled,
                "baseline_violations": len(baseline.violations) if baseline is not None else None,
                "baseline_seconds": baseline.seconds if baseline is not None else None,
                "error": f"{type(self._error).__name__}: {self._error}"[:300] if self._error else None}
