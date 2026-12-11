"""What an emitter must provide."""
from __future__ import annotations

from typing import Protocol

from ..model import Change, Command


class EmitterContext(Protocol):
    """What an emitter may ask about the world outside the individual it is given."""

    def device_of(self, iri: str) -> str | None:
        """Device that owns an individual, or None when it cannot be resolved."""

    def kind_of(self, device: str) -> str:
        """Platform of a device, as the topology and the ANI name it."""

    def address_value(self, iri: str) -> str | None:
        """Value behind an address individual (a :MACAddress's `:hasMacValue`)."""

    def subnet_value(self, iri: str) -> str | None:
        """Prefix behind a :Subnet individual."""

    def interface_label(self, iri: str) -> str | None:
        """Name the platform uses for an interface, or a ruleset."""

    def interface_name(self, iri: str) -> str | None:
        """Interface name behind an IRI, refusing anything a device would not accept."""

    def is_interface_name(self, text: str) -> bool:
        """Whether a bare string is spelled like an interface name."""

    def address_object_value(self, iri: str) -> str | None:
        """Prefix or address behind an :AddressObject or a :Subnet."""

    def next_hop_group_name(self, device: str, next_hop: str) -> str:
        """Group name for a next hop, following the topology's template."""


class Emitter(Protocol):
    #: Ordering band; see order.py. Lower runs first.
    order: int

    def next_hop_index(self, route_iri: str, address: str) -> int:
        """Position of a next hop inside its group."""

    def emit(self, change: Change, ctx: EmitterContext,
             before_ctx: EmitterContext | None = None) -> list[Command]:
        """Commands realising one change, or [] when this change needs none.

        `ctx` resolves the target state; `before_ctx` resolves the previous one and
        defaults to `ctx` for a plain render. They are separate because a MODIFIED
        individual keeps its IRI while its referents change value: resolving
        `change.before` through the target graph returns the *new* literal and the
        retraction then names something that was never installed.

        Raising is reserved for a change the emitter recognises but cannot express;
        the caller turns that into an Unrepresentable entry.
        """
