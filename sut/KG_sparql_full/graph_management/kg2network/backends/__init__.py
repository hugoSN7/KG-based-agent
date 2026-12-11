"""Per-platform command dialects.

An emitter decides *what* must change; a backend decides *how that sentence is
written* on a given platform. Supporting a new vendor is one module here plus one
`register` call, and touches no emitter.

The device kind is the same string the topology descriptor and the ANI use
(`nokia_srlinux`, `arista_ceos`, `linux`), so no translation table is needed between layers.
"""
from __future__ import annotations

from .base import Backend

_BACKENDS: dict[str, Backend] = {}


def register(kind: str, backend: Backend) -> None:
    _BACKENDS[kind] = backend


def backend_for(kind: str) -> Backend | None:
    """The dialect for a device kind, or None when the platform is unsupported.

    Returning None rather than raising lets the caller record an Unrepresentable and
    keep going: one unsupported device must not discard the plan for the others.
    """
    return _BACKENDS.get(kind)


def supported_kinds() -> tuple[str, ...]:
    return tuple(sorted(_BACKENDS))


from . import srlinux as _srlinux  # noqa: E402  (registers on import)
from . import linux as _linux  # noqa: E402
from . import vyos as _vyos  # noqa: E402
from . import arista as _arista  # noqa: E402
