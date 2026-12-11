"""Explicit native QoS evidence for legacy positive compiler fixtures.

These tests predate running-state extraction. Their declared fixture contract is that
the before graph is the complete native class source, newly introduced seats are
vacant, and no opaque qdisc/filter depends on a class. Production code must never infer
any of those facts from RDF alone.
"""
from __future__ import annotations

from collections import defaultdict

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import (
    QoSClassNativeValue,
    QoSInterfaceNativeValue,
    QoSInterfaceSeat,
    QoSNativeEvidence,
    QoSQdiscNativeValue,
    RootValue,
    _project,
)


def _native(record, ordinal: int) -> QoSClassNativeValue:
    value = record.value
    options = ["rate", value.rate, "ceil", value.ceil]
    if value.priority is not None:
        options.extend(("prio", value.priority))
    return QoSClassNativeValue(
        classid=record.seat.classid,
        kind="htb",
        parent=value.parent,
        value=value,
        effective_options=tuple(options),
        carried_options=(),
        exact=True,
        raw=(f"class htb {record.seat.classid} parent {value.parent} "
             + " ".join(options)),
        ordinal=ordinal,
    )


def _native_root(record, ordinal: int) -> QoSClassNativeValue:
    value = record.root_value
    effective = RootValue(value.rate, value.ceiling or value.rate)
    options = ("rate", effective.rate, "ceil", effective.ceiling or effective.rate)
    return QoSClassNativeValue(
        classid=record.root_seat.classid,
        kind="htb",
        parent=None,
        value=None,
        root_value=effective,
        effective_options=options,
        carried_options=(),
        exact=True,
        raw=(f"class htb {record.root_seat.classid} root "
             + " ".join(options)),
        ordinal=ordinal,
    )


def fixture_qos_evidence(
        before: GraphContext, after: GraphContext) -> QoSNativeEvidence:
    old = _project(before).records
    new = _project(after).records
    candidate_seats = {record.seat for record in old.values()}
    candidate_seats.update(record.seat for record in new.values())
    candidate_roots = {record.root_seat for record in old.values()}
    candidate_roots.update(record.root_seat for record in new.values())

    rows_by_interface: dict[QoSInterfaceSeat, list[QoSClassNativeValue]] = \
        defaultdict(list)
    qdiscs_by_interface: dict[QoSInterfaceSeat, list[QoSQdiscNativeValue]] = \
        defaultdict(list)
    occupant_by_seat = {}
    root_occupant_by_seat = {}
    root_records = {}
    for record in sorted(old.values(), key=lambda item: (item.root_seat, item.owner)):
        root_records.setdefault(record.root_seat, record)
    # Positive legacy fixtures model a pre-provisioned qdisc/root hierarchy. An
    # after-only root therefore exists natively even though its first graph leaf is
    # new; only the new leaf seat itself is vacant.
    for record in sorted(new.values(), key=lambda item: (item.root_seat, item.owner)):
        root_records.setdefault(record.root_seat, record)
    for ordinal, (root_seat, record) in enumerate(sorted(root_records.items())):
        native = _native_root(record, ordinal)
        root_occupant_by_seat[root_seat] = native
        interface = QoSInterfaceSeat(root_seat.target, root_seat.interface)
        rows_by_interface[interface].append(native)
        handle = root_seat.classid.split(":", 1)[0] + ":"
        qdiscs_by_interface[interface].append(QoSQdiscNativeValue(
            kind="htb", handle=handle, parent=None, default_classid=None,
            effective_options=("root",), raw=f"qdisc htb {handle} root",
            ordinal=ordinal))

    offset = len(root_records)
    for ordinal, record in enumerate(sorted(
            old.values(), key=lambda item: (item.seat, item.owner))):
        if record.seat in occupant_by_seat:
            continue
        native = _native(record, offset + ordinal)
        occupant_by_seat[record.seat] = native
        rows_by_interface[
            QoSInterfaceSeat(record.seat.target, record.seat.interface)
        ].append(native)

    interfaces = {}
    for seat in candidate_seats:
        interface = QoSInterfaceSeat(seat.target, seat.interface)
        rows_by_interface.setdefault(interface, [])
    for root_seat in candidate_roots:
        interface = QoSInterfaceSeat(root_seat.target, root_seat.interface)
        rows_by_interface.setdefault(interface, [])
    for interface, rows in rows_by_interface.items():
        interfaces[interface] = QoSInterfaceNativeValue(
            qdiscs=tuple(qdiscs_by_interface[interface]),
            classes=tuple(rows), filters=())

    return QoSNativeEvidence(
        classes={seat: occupant_by_seat.get(seat)
                 for seat in candidate_seats},
        roots={seat: root_occupant_by_seat.get(seat)
               for seat in candidate_roots},
        interfaces=interfaces,
    )


__all__ = ["fixture_qos_evidence"]
