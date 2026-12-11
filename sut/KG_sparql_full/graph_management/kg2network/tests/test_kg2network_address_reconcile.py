"""Direct contract tests for native-seat address reconciliation.

Compiler wiring is intentionally outside this file: the first migration step proves
the complete-graph projector, member provenance and exact transition blocks without
changing the legacy call path.
"""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network.address_reconcile import (ADDRESS_RELEASE, AddressReconciliation,
                                          reconcile_addresses)
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.diff import diff
from sut.KG_sparql_full.graph_management.kg2network.model import Plan
from sut.KG_sparql_full.graph_management.kg2network.order import ADDRESSING, ROUTING
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import fixture_address_evidence

from sut.KG_sparql_full.graph_management.kg2network.tests.native_state_reducer import (apply_changes, apply_line,
                                                   state_bytes)

PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""


def _key(text: str) -> str:
    return "".join(character if character.isalnum() else "_" for character in text)


def _device_key(text: str) -> str:
    # Hyphens are legal in Turtle prefixed names and GraphContext deliberately uses
    # them as device-name boundaries.  Replacing them with underscores would turn
    # ``fw-a`` into three unrelated IRI segments and make an otherwise asserted
    # ownership path look absent.
    return "".join(character if character.isalnum() or character == "-" else "_"
                   for character in text)


def _infra(device: str, *interfaces: str) -> str:
    device_key = _device_key(device)
    out = f"""
:PhysicalChassis_{device_key} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{device}" ; :factKind "configuration" .
:OS_{device_key} a :Device, owl:NamedIndividual ;
    rdfs:label "{device}_OS" ; :hostedOn :PhysicalChassis_{device_key} ;
    :factKind "configuration" .
"""
    for interface in interfaces:
        interface_key = _key(interface)
        out += f"""
:L3_{device_key}_{interface_key} a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{interface}" ; :l3ManagedBy :OS_{device_key} ;
    :factKind "configuration" .
"""
    return out


def _interface(device: str, name: str) -> str:
    return f":L3_{_device_key(device)}_{_key(name)}"


#: Prefix length of each subnet a fixture stated, keyed by its IRI, so an address
#: given without one takes its subnet's (baseV2 states the address as "a/len").
#: Seeded for the module-level parametrizations, which state addresses before any
#: test body has stated a subnet.
_SUBNET_LENGTHS: dict[str, str] = {":Subnet_a": "24", ":Subnet_b": "24"}


def _subnet(name: str, prefix: str) -> str:
    _SUBNET_LENGTHS[f":Subnet_{name}"] = prefix.rsplit("/", 1)[1]
    return f"""
:Subnet_{name} a :Subnet, owl:NamedIndividual ;
    rdfs:label "{prefix}" ; :factKind "configuration" ;
    :subnetPrefix "{prefix}" .
"""


def _address(name: str, value: str | None, attachments: tuple[str, ...] = (),
             subnets: tuple[str, ...] = ()) -> str:
    """The address stated on every interface it is attached to.

    baseV2 has no address individual: ``name`` only keeps the call sites readable,
    an address with no attachment states nothing, and the prefix length comes from
    the first subnet when the value does not carry one.
    """
    if value is None:
        return ""
    cidr = value if "/" in value or not subnets else f"{value}/{_SUBNET_LENGTHS[subnets[0]]}"
    out = ""
    for attachment in attachments:
        out += f'\n{attachment} :interfaceAddress "{cidr}"'
        if subnets:
            out += f" ;\n    :interfaceInSubnet {', '.join(subnets)}"
        out += " .\n"
    return out


def _graph(text: str) -> Graph:
    return Graph().parse(data=PREFIXES + text, format="turtle")


def _reconcile(before: str, after: str,
               kinds: dict[str, str]) -> AddressReconciliation:
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds=kinds)
    new_ctx = GraphContext(new, kinds=kinds)
    return reconcile_addresses(
        diff(old, new),
        old_ctx,
        new_ctx,
        evidence=fixture_address_evidence(old_ctx, new_ctx),
    )


def _plan(result: AddressReconciliation,
          kinds: dict[str, str]) -> Plan:
    return Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        unrepresentable=list(result.unrepresentable),
        target_kinds=dict(kinds),
    )


def _native_line(kind: str, interface: str, cidr: str, *, install: bool) -> str:
    backend = backend_for(kind)
    assert backend is not None
    if "." in interface:
        base, _, subinterface = interface.rpartition(".")
    else:
        base, subinterface = interface, None
    method = (backend.interface_address if install
              else backend.delete_interface_address)
    return method(interface=base, subinterface=subinterface, address=cidr)


def _state(*lines: tuple[str, str]) -> dict:
    state = {}
    for target, line in lines:
        apply_line(state, target, line)
    return state


def _assert_round_trip(result: AddressReconciliation, kinds: dict[str, str],
                       initial: dict, expected: dict) -> list[dict]:
    assert result.unrepresentable == [], result.unrepresentable
    payload = _plan(result, kinds).to_ani()
    assert payload.get("dropped_targets") is None, payload
    ended = apply_changes(initial, payload["changes"])
    restored = apply_changes(ended, payload["changes"], rollback=True)
    assert state_bytes(ended) == state_bytes(expected)
    assert state_bytes(restored) == state_bytes(initial)
    return payload["changes"]


@pytest.mark.parametrize("bad_after", [
    # One host address on two interfaces of the device is a target duplicate.
    _address("A", "10.0.0.1", (":L3_fw_eth1", ":L3_fw_eth2"), (":Subnet_a",)),
    # A stated subnet that is not the network of any stated address.
    _address("A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a", ":Subnet_b")),
    # The prefix length is part of the value; it is not guessed.
    '\n:L3_fw_eth1 :interfaceAddress "10.0.0.1" ; :interfaceInSubnet :Subnet_a .\n',
    # Display text is not an address.
    '\n:L3_fw_eth1 :interfaceAddress "the uplink" .\n',
])
def test_malformed_address_statement_is_refused_not_first_wins(
        bad_after: str) -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24")
            + _subnet("b", "10.0.0.0/25"))
    before = base + _address(
        "A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    result = _reconcile(before, base + bad_after, {"fw": "vyos"})
    assert result.mutations == [] and result.commits == []
    assert result.unrepresentable, "a malformed statement must not compile"
    assert {item.iri for item in result.unrepresentable} <= {":L3_fw_eth1", ":L3_fw_eth2"}


def test_two_subnets_with_one_prefix_coalesce_to_one_member() -> None:
    base = (_infra("fw", "eth1")
            + _subnet("a", "10.0.0.0/24")
            + _subnet("alias", "10.0.0.0/24"))
    after = base + _address(
        "A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a", ":Subnet_alias"))
    kinds = {"fw": "vyos"}
    result = _reconcile(base, after, kinds)
    assert len(result.mutations) == 1
    mutation = result.mutations[0]
    assert mutation.seat.key == ("ipv4", "eth1", "", "10.0.0.1/24")
    expected = _state(("fw", _native_line("vyos", "eth1", "10.0.0.1/24",
                                          install=True)))
    _assert_round_trip(result, kinds, {}, expected)


def test_new_duplicate_ip_conflict_with_unchanged_occupant_fails_closed() -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24"))
    occupant = _address("B", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    duplicate = _address("A", "10.0.0.1", (":L3_fw_eth2",), (":Subnet_a",))
    result = _reconcile(base + occupant, base + occupant + duplicate,
                        {"fw": "vyos"})
    assert result.mutations == []
    assert {item.iri for item in result.unrepresentable} == {":L3_fw_eth1", ":L3_fw_eth2"}
    assert all("duplicate-IP" in item.why for item in result.unrepresentable)


def test_source_duplicate_ip_can_be_repaired_exactly() -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24"))
    keep = _address("B", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    remove = _address("A", "10.0.0.1", (":L3_fw_eth2",), (":Subnet_a",))
    kinds = {"fw": "vyos"}
    result = _reconcile(base + keep + remove, base + keep, kinds)
    assert [mutation.forward for mutation in result.mutations] == [
        ("delete interfaces ethernet eth2 address 10.0.0.1/24",)]
    initial = _state(
        ("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"),
        ("fw", "set interfaces ethernet eth2 address 10.0.0.1/24"),
    )
    expected = _state(("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"))
    _assert_round_trip(result, kinds, initial, expected)


def test_one_owner_with_two_source_placements_can_be_repaired_exactly() -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24"))
    before = base + _address(
        "A", "10.0.0.1",
        (":L3_fw_eth1", ":L3_fw_eth2"), (":Subnet_a",))
    after = base + _address(
        "A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    kinds = {"fw": "vyos"}
    result = _reconcile(before, after, kinds)
    assert [mutation.forward for mutation in result.mutations] == [
        ("delete interfaces ethernet eth2 address 10.0.0.1/24",)]
    initial = _state(
        ("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"),
        ("fw", "set interfaces ethernet eth2 address 10.0.0.1/24"),
    )
    expected = _state(("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"))
    _assert_round_trip(result, kinds, initial, expected)


def test_same_device_move_installs_before_route_band_and_releases_after_it() -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24"))
    before = base + _address(
        "A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    after = base + _address(
        "A", "10.0.0.1", (":L3_fw_eth2",), (":Subnet_a",))
    kinds = {"fw": "vyos"}
    result = _reconcile(before, after, kinds)
    assert [mutation.order for mutation in result.mutations] == [
        ADDRESSING, ADDRESS_RELEASE]
    assert ADDRESSING < ROUTING < ADDRESS_RELEASE
    changes = _assert_round_trip(
        result, kinds,
        _state(("fw", "set interfaces ethernet eth1 address 10.0.0.1/24")),
        _state(("fw", "set interfaces ethernet eth2 address 10.0.0.1/24")),
    )
    assert changes[0]["commands"] == [
        "set interfaces ethernet eth2 address 10.0.0.1/24",
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
    ]
    assert changes[0]["rollback_commands"] == [
        "set interfaces ethernet eth1 address 10.0.0.1/24",
        "delete interfaces ethernet eth2 address 10.0.0.1/24",
    ]


@pytest.mark.parametrize(("source", "target"), [
    ("fw-a", "fw-z"),
    ("fw-z", "fw-a"),
])
def test_cross_device_move_order_and_rollback_ignore_target_lexical_order(
        source: str, target: str) -> None:
    base = (_infra("fw-a", "eth1") + _infra("fw-z", "eth1")
            + _subnet("a", "10.0.0.0/24"))
    before = base + _address(
        "A", "10.0.0.1", (_interface(source, "eth1"),), (":Subnet_a",))
    after = base + _address(
        "A", "10.0.0.1", (_interface(target, "eth1"),), (":Subnet_a",))
    kinds = {"fw-a": "vyos", "fw-z": "vyos"}
    result = _reconcile(before, after, kinds)
    changes = _assert_round_trip(
        result, kinds,
        _state((source, "set interfaces ethernet eth1 address 10.0.0.1/24")),
        _state((target, "set interfaces ethernet eth1 address 10.0.0.1/24")),
    )
    assert [change["target"] for change in changes] == [target, source]
    assert changes[0]["commands"][0].startswith("set ")
    assert changes[0]["rollback_commands"][0].startswith("delete ")
    assert changes[1]["commands"][0].startswith("delete ")


def test_linux_move_stays_one_forward_and_one_rollback_per_change() -> None:
    base = (_infra("host", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24"))
    before = base + _address(
        "A", "10.0.0.1", (":L3_host_eth1",), (":Subnet_a",))
    after = base + _address(
        "A", "10.0.0.1", (":L3_host_eth2",), (":Subnet_a",))
    kinds = {"host": "linux"}
    result = _reconcile(before, after, kinds)
    assert all(len(mutation.forward) == len(mutation.rollback) == 1
               for mutation in result.mutations)
    changes = _assert_round_trip(
        result, kinds,
        _state(("host", "ip address replace 10.0.0.1/24 dev eth1")),
        _state(("host", "ip address replace 10.0.0.1/24 dev eth2")),
    )
    assert [change["commands"] for change in changes] == [
        ["ip address replace 10.0.0.1/24 dev eth2"],
        ["ip address del 10.0.0.1/24 dev eth1"],
    ]
    assert all(len(change["commands"]) == len(change["rollback_commands"]) == 1
               for change in changes)


def test_linux_contested_seat_handoff_is_reduced_before_emission() -> None:
    """One owner may take a member another owner keeps present while moving on.

    Linux commands are not declarative ``set``/``delete`` paths, so the legacy
    ``_vacate_contested_paths`` scanner cannot order them.  Native-seat reduction must
    instead recognise that .2 stays occupied, add .3, and release only .1.
    """
    base = (_infra("host", "eth1")
            + _subnet("a", "10.0.0.0/24"))
    before = (base
              + _address("A", "10.0.0.1", (":L3_host_eth1",), (":Subnet_a",))
              + _address("B", "10.0.0.2", (":L3_host_eth1",), (":Subnet_a",)))
    after = (base
             + _address("A", "10.0.0.2", (":L3_host_eth1",), (":Subnet_a",))
             + _address("B", "10.0.0.3", (":L3_host_eth1",), (":Subnet_a",)))
    kinds = {"host": "linux"}
    result = _reconcile(before, after, kinds)

    initial = _state(
        ("host", "ip address replace 10.0.0.1/24 dev eth1"),
        ("host", "ip address replace 10.0.0.2/24 dev eth1"),
    )
    expected = _state(
        ("host", "ip address replace 10.0.0.2/24 dev eth1"),
        ("host", "ip address replace 10.0.0.3/24 dev eth1"),
    )
    changes = _assert_round_trip(result, kinds, initial, expected)
    lines = [line for change in changes
             for field in ("commands", "rollback_commands")
             for line in change[field]]
    assert not any("10.0.0.2/24" in line for line in lines)


@pytest.mark.parametrize(("kind", "device", "interface"), [
    ("vyos", "fw", "eth1"),
    ("linux", "host", "eth1"),
    ("nokia_srlinux", "leaf", "ethernet-1/1.0"),
])
@pytest.mark.parametrize("install", [True, False])
def test_single_member_add_and_remove_are_exact(
        kind: str, device: str, interface: str, install: bool) -> None:
    base = (_infra(device, interface)
            + _subnet("a", "192.0.2.0/24"))
    address = _address(
        "A", "192.0.2.1", (_interface(device, interface),), (":Subnet_a",))
    before, after = ((base, base + address) if install
                     else (base + address, base))
    kinds = {device: kind}
    result = _reconcile(before, after, kinds)
    line = _native_line(kind, interface, "192.0.2.1/24", install=True)
    initial = {} if install else _state((device, line))
    expected = _state((device, line)) if install else {}
    _assert_round_trip(result, kinds, initial, expected)
    assert len(result.mutations) == 1
    assert len(result.mutations[0].forward) == 1
    assert len(result.mutations[0].rollback) == 1


def test_srl_implicit_and_explicit_zero_are_one_native_address_seat() -> None:
    base = (_infra("leaf", "ethernet-1/1", "ethernet-1/1.0")
            + _subnet("a", "192.0.2.0/24"))
    after = base + _address(
        "A", "192.0.2.1",
        (_interface("leaf", "ethernet-1/1"),
         _interface("leaf", "ethernet-1/1.0")),
        (":Subnet_a",),
    )
    result = _reconcile(base, after, {"leaf": "nokia_srlinux"})
    assert result.unrepresentable == []
    assert len(result.mutations) == 1
    assert result.mutations[0].seat.key == (
        "ipv4", "ethernet-1/1", "0", "192.0.2.1/24")


def test_an_interface_keeps_its_unchanged_sibling_address() -> None:
    base = (_infra("fw", "eth1")
            + _subnet("a", "10.0.0.0/24"))
    first = _address("A", "10.0.0.1", (":L3_fw_eth1",), (":Subnet_a",))
    second = _address("B", "10.0.0.2", (":L3_fw_eth1",), (":Subnet_a",))
    kinds = {"fw": "vyos"}
    result = _reconcile(base + first, base + first + second, kinds)
    initial = _state(("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"))
    expected = _state(
        ("fw", "set interfaces ethernet eth1 address 10.0.0.1/24"),
        ("fw", "set interfaces ethernet eth1 address 10.0.0.2/24"),
    )
    _assert_round_trip(result, kinds, initial, expected)


def test_one_bad_owner_withholds_and_diagnoses_other_native_transitions() -> None:
    base = (_infra("fw", "eth1", "eth2")
            + _subnet("a", "10.0.0.0/24")
            + _subnet("b", "10.0.0.0/25")
            + _subnet("c", "192.0.2.0/24"))
    bad = _address(
        "BAD", "10.0.0.1", (":L3_fw_eth1",),
        (":Subnet_a", ":Subnet_b"))
    good = _address(
        "GOOD", "192.0.2.1", (":L3_fw_eth2",), (":Subnet_c",))
    result = _reconcile(base, base + bad + good, {"fw": "vyos"})
    assert result.mutations == [] and result.commits == []
    assert {item.iri for item in result.unrepresentable} == {
        ":L3_fw_eth1", ":L3_fw_eth2"}
    good_issue = next(item for item in result.unrepresentable
                      if item.iri == ":L3_fw_eth2")
    assert "withheld" in good_issue.why and ":L3_fw_eth1" in good_issue.why


def test_srl_ipv6_is_refused_until_the_backend_has_an_ipv6_path() -> None:
    base = (_infra("leaf", "ethernet-1/1.0")
            + _subnet("v6", "2001:db8::/64"))
    after = base + _address(
        "A", "2001:db8::1", (_interface("leaf", "ethernet-1/1.0"),),
        (":Subnet_v6",))
    result = _reconcile(base, after, {"leaf": "nokia_srlinux"})
    assert result.mutations == []
    assert len(result.unrepresentable) == 1
    assert "models only ipv4" in result.unrepresentable[0].why


@pytest.mark.parametrize("value", [
    "fe80::1%eth0",
    "fe80::1%eth0 commit",
    "fe80::1%eth0/64",
])
def test_scoped_ipv6_never_reaches_a_native_command(value: str) -> None:
    base = (_infra("fw", "eth1")
            + _subnet("link", "fe80::/64"))
    after = base + _address(
        "A", value, (":L3_fw_eth1",), (":Subnet_link",))
    result = _reconcile(base, after, {"fw": "vyos"})
    assert result.mutations == [] and result.commits == []
    assert len(result.unrepresentable) == 1
    assert "scoped IPv6" in result.unrepresentable[0].why


def test_scoped_ipv6_subnet_is_not_silently_canonicalised() -> None:
    base = (_infra("fw", "eth1")
            + _subnet("link", "fe80::%eth0 commit/64"))
    after = base + _address(
        "A", "fe80::1", (":L3_fw_eth1",), (":Subnet_link",))
    result = _reconcile(base, after, {"fw": "vyos"})
    assert result.mutations == [] and result.commits == []
    assert len(result.unrepresentable) == 1
    assert "scoped IPv6 subnet" in result.unrepresentable[0].why


def test_new_sources_are_byte_identical_in_both_mirrors() -> None:
    primary = Path(__file__).resolve()
    mirror = Path(str(primary).replace(
        "/sut/archive/kg_based_agentic_ai/", "/sut/kg_constraint_agentic_ai/"))
    module = primary.parents[1] / "address_reconcile.py"
    mirror_module = Path(str(module).replace(
        "/sut/archive/kg_based_agentic_ai/", "/sut/kg_constraint_agentic_ai/"))
    assert primary.read_bytes() == mirror.read_bytes()
    assert module.read_bytes() == mirror_module.read_bytes()
