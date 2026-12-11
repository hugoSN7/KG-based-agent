""":interfaceMtu must reach the device, judged against the MTU configured on it.

The generator states the MTU of an interface on the individual of the layer it belongs
to (ontologyMultiLayers.ttl): the port MTU on an :L1Interface, the IP MTU on an
:L3Interface. disable_interface.m3 (endpoint_low_mtu) sets a host's data link to 68
bytes, the graph shows it, and repairing the graph has to become one native write.
What is checked here:

  - the syntax each backend writes per layer, and the clearing to the platform default;
  - the endpoint_low_mtu repair on a Linux host: one `ip link set ... mtu` whose
    rollback is the value read on the device, not the one the graph remembers;
  - a device already at the target value is a no-op, an unknown or diverging device
    value refuses;
  - SR Linux port and IP MTU, set and cleared, VyOS vif MTU;
  - what no platform can express refuses loudly (a cleared Linux MTU, an SR Linux L2
    MTU), and a malformed value is refused rather than coerced;
  - the live evidence readers and the judge's ANI accepting what is emitted.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.interface_evidence import mtu_native_evidence  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.interface_reconcile import (  # noqa: E402
    MtuNativeEvidence,
    MtuSeat,
)
from sut.KG_sparql_full.graph_management.kg2network.order import INTERFACE  # noqa: E402

PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def _device(name: str, os_label: str) -> str:
    return f"""
:PhysicalChassis_{name} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" .

:OS_{name} a :Device, owl:NamedIndividual ;
    rdfs:label "{os_label}"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{name} .
"""


def _mtu(value: int | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return f' ;\n    :interfaceMtu "{value}"'
    return f' ;\n    :interfaceMtu "{value}"^^xsd:integer'


def host_ttl(mtu: int | str | None) -> str:
    """user1's addressed data link, as host_linux/parser.py states it: MTU on L3 only."""
    return PREFIXES + _device("user1", "user1_Linux") + f"""
:L3_user1_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_user1{_mtu(mtu)} .
"""


def leaf_ttl(*, port: int | None, ip: int | None) -> str:
    """An SR Linux routed port: the port MTU on L1, the IP MTU on the L3 subinterface."""
    return PREFIXES + _device("leaf1", "leaf1_SRLinux") + f"""
:L1_leaf1_ethernet-1_10 a :L1Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/10"@en ; :factKind "configuration" ;
    :belongsTo :PhysicalChassis_leaf1{_mtu(port)} .

:L3_leaf1_ethernet-1_10_0 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/10.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_leaf1{_mtu(ip)} .
"""


def leaf_l2_ttl(mtu: int | None) -> str:
    return PREFIXES + _device("leaf1", "leaf1_SRLinux") + f"""
:L2_leaf1_ethernet-1_20 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/20"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_leaf1{_mtu(mtu)} .
"""


def fw_ttl(mtu: int | None) -> str:
    """A VyOS VIF carrying an address: its own `mtu` leaf, on the L3 individual."""
    return PREFIXES + _device("fw1", "fw1_VyOS") + f"""
:L3_fw1_eth1_30 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1.30"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_fw1{_mtu(mtu)} .
"""


KINDS = {"user1": "linux", "leaf1": "nokia_srlinux", "fw1": "vyosnetworks_vyos"}


def _contexts(before_ttl: str, after_ttl: str):
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    (base / "before.ttl").write_text(before_ttl, encoding="utf-8")
    (base / "after.ttl").write_text(after_ttl, encoding="utf-8")
    before, after = load(base / "before.ttl"), load(base / "after.ttl")
    tmp.cleanup()
    return before, after, GraphContext(before, kinds=KINDS), GraphContext(after, kinds=KINDS)


def _plan(before_ttl: str, after_ttl: str, live: dict[MtuSeat, int | None]):
    before, after, ctx_before, ctx_after = _contexts(before_ttl, after_ttl)
    return compile_delta(diff(before, after), ctx_before, ctx_after,
                         mtu_evidence=MtuNativeEvidence(values=live))


HOST_ETH1 = MtuSeat("user1", "eth1", None, "ip")


def test_backend_syntax() -> None:
    linux = backend_for("linux")
    assert linux.interface_mtu(interface="eth1", subinterface=None, layer="ip",
                               mtu=1500) == "ip link set eth1 mtu 1500"
    assert linux.interface_mtu(interface="eth1", subinterface="10", layer="ip",
                               mtu=1500) == "ip link set eth1.10 mtu 1500"

    srl = backend_for("nokia_srlinux")
    assert srl.interface_mtu(interface="ethernet-1/10", subinterface=None,
                             layer="port", mtu=9000) == \
        "set / interface ethernet-1/10 mtu 9000"
    assert srl.interface_mtu(interface="ethernet-1/10", subinterface=None,
                             layer="port", mtu=None) == \
        "delete / interface ethernet-1/10 mtu"
    assert srl.interface_mtu(interface="ethernet-1/10", subinterface="0",
                             layer="ip", mtu=1400) == \
        "set / interface ethernet-1/10 subinterface 0 ip-mtu 1400"
    assert srl.interface_mtu(interface="ethernet-1/10", subinterface="0",
                             layer="ip", mtu=None) == \
        "delete / interface ethernet-1/10 subinterface 0 ip-mtu"

    vyos = backend_for("vyosnetworks_vyos")
    assert vyos.interface_mtu(interface="eth1", subinterface="30", layer="ip",
                              mtu=1400) == "set interfaces ethernet eth1 vif 30 mtu 1400"
    assert vyos.interface_mtu(interface="eth1", subinterface=None, layer="ip",
                              mtu=None) == "delete interfaces ethernet eth1 mtu"

    for backend, layer in ((linux, "port"), (linux, "l2"), (srl, "l2"), (vyos, "port")):
        try:
            backend.interface_mtu(interface="eth1", subinterface=None, layer=layer, mtu=1500)
        except ValueError:
            continue
        raise AssertionError(f"{type(backend).__name__} wrote a {layer} MTU it has no leaf for")
    try:
        linux.interface_mtu(interface="eth1", subinterface=None, layer="ip", mtu=None)
    except ValueError:
        pass
    else:
        raise AssertionError("a Linux link was 'cleared' to a default it does not have")


def test_endpoint_low_mtu_repair_is_one_write() -> None:
    """disable_interface.m3: the graph holds 68, the repair states the healthy value."""
    plan = _plan(host_ttl(68), host_ttl(9500), {HOST_ETH1: 68})
    assert plan.unrepresentable == [], plan.unrepresentable
    payload = plan.to_ani()
    assert payload["changes"] == [{
        "target": "user1",
        "commands": ["ip link set eth1 mtu 9500"],
        "rollback_commands": ["ip link set eth1 mtu 68"],
        "reason": "the ip MTU of eth1 is 9500 in the target graph",
    }], payload
    assert all(command.order == INTERFACE for command in plan.commands)


def test_device_already_at_target_is_a_noop() -> None:
    plan = _plan(host_ttl(68), host_ttl(9500), {HOST_ETH1: 9500})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.to_ani()["changes"] == []


def test_unknown_or_diverging_device_value_refuses() -> None:
    unknown = _plan(host_ttl(68), host_ttl(9500), {})
    assert unknown.to_ani()["changes"] == []
    assert any("unknown" in item.why for item in unknown.unrepresentable), \
        unknown.unrepresentable

    diverging = _plan(host_ttl(68), host_ttl(9500), {HOST_ETH1: 1500})
    assert diverging.to_ani()["changes"] == []
    assert any("matches neither" in item.why for item in diverging.unrepresentable), \
        diverging.unrepresentable


def test_cleared_linux_mtu_refuses() -> None:
    """Deleting the triple on a Linux link names no MTU: the agent must state one."""
    plan = _plan(host_ttl(68), host_ttl(None), {HOST_ETH1: 68})
    assert plan.to_ani()["changes"] == []
    assert any("no default MTU" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_srlinux_port_and_ip_mtu() -> None:
    port = MtuSeat("leaf1", "ethernet-1/10", None, "port")
    ip = MtuSeat("leaf1", "ethernet-1/10", "0", "ip")

    # A port MTU set from the default; its rollback deletes the leaf again.
    plan = _plan(leaf_ttl(port=None, ip=None), leaf_ttl(port=9000, ip=None),
                 {port: None, ip: None})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.to_ani()["changes"] == [{
        "target": "leaf1",
        "commands": ["set / interface ethernet-1/10 mtu 9000"],
        "rollback_commands": ["delete / interface ethernet-1/10 mtu"],
        "reason": "the port MTU of ethernet-1/10 is 9000 in the target graph",
    }]

    # An IP MTU cleared back to the default; its rollback restores the read value.
    plan = _plan(leaf_ttl(port=None, ip=1400), leaf_ttl(port=None, ip=None),
                 {port: None, ip: 1400})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.to_ani()["changes"] == [{
        "target": "leaf1",
        "commands": ["delete / interface ethernet-1/10 subinterface 0 ip-mtu"],
        "rollback_commands": ["set / interface ethernet-1/10 subinterface 0 ip-mtu 1400"],
        "reason": "the ip MTU of ethernet-1/10.0 is the platform default in the target graph",
    }]


def test_srlinux_l2_mtu_refuses() -> None:
    seat = MtuSeat("leaf1", "ethernet-1/20", None, "l2")
    plan = _plan(leaf_l2_ttl(9000), leaf_l2_ttl(1500), {seat: 9000})
    assert plan.to_ani()["changes"] == []
    assert any("l2-mtu" in item.why for item in plan.unrepresentable), plan.unrepresentable


def test_vyos_vif_mtu() -> None:
    seat = MtuSeat("fw1", "eth1", "30", "ip")
    plan = _plan(fw_ttl(68), fw_ttl(1500), {seat: 68})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.to_ani()["changes"] == [{
        "target": "fw1",
        "commands": ["set interfaces ethernet eth1 vif 30 mtu 1500"],
        "rollback_commands": ["set interfaces ethernet eth1 vif 30 mtu 68"],
        "reason": "the ip MTU of eth1.30 is 1500 in the target graph",
    }]


def test_malformed_value_refuses() -> None:
    plan = _plan(host_ttl(68), host_ttl("big"), {HOST_ETH1: 68})
    assert plan.to_ani()["changes"] == []
    assert any("not an integer" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_live_evidence_readers() -> None:
    _before, _after, ctx_before, ctx_after = _contexts(host_ttl(68), host_ttl(9500))
    linux = {"user1": {"ok": True, "kind": "linux", "running": {
        "_command_ok": {"link": True},
        "link": ("1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT\n"
                 "2: eth0@if12: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP\n"
                 "3: eth1@if14: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 68 qdisc noqueue state UP\n"),
    }}}
    assert mtu_native_evidence(linux, ctx_before, ctx_after).values == {HOST_ETH1: 68}

    _b, _a, srl_before, srl_after = _contexts(leaf_ttl(port=None, ip=1400),
                                              leaf_ttl(port=9000, ip=None))
    srl = {"leaf1": {"ok": True, "kind": "nokia_srlinux", "running": {"interface": [
        {"name": "ethernet-1/10",
         "subinterface": [{"index": 0, "ip-mtu": 1400}]},
    ]}}}
    assert mtu_native_evidence(srl, srl_before, srl_after).values == {
        MtuSeat("leaf1", "ethernet-1/10", None, "port"): None,
        MtuSeat("leaf1", "ethernet-1/10", "0", "ip"): 1400,
    }

    _b, _a, fw_before, fw_after = _contexts(fw_ttl(68), fw_ttl(1500))
    vyos = {"fw1": {"ok": True, "kind": "vyos", "running": {"interfaces": {"ethernet": {
        "eth1": {"vif": {"30": {"mtu": "68", "address": ["10.10.30.1/24"]}}}}}}}}
    assert mtu_native_evidence(vyos, fw_before, fw_after).values == {
        MtuSeat("fw1", "eth1", "30", "ip"): 68}


def test_ani_accepts_the_linux_write() -> None:
    """The judge validates Linux writes against a grammar; MTU is in it (safety.py)."""
    repo = Path(__file__).resolve().parents[5]
    sys.path.insert(0, str(repo))
    from benchmarks.platforms.containerlab.safety import (  # noqa: E402
        validate_linux_config_command)
    for line in ("ip link set eth1 mtu 9500", "ip link set eth1 mtu 68"):
        validate_linux_config_command(line)
