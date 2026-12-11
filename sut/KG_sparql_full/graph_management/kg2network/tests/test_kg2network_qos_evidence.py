"""Running-state boundary tests for Linux HTB native seats."""
from __future__ import annotations

import pytest

from sut.KG_sparql_full.graph_management.kg2network.compile import compile_delta
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.diff import diff
from sut.KG_sparql_full.graph_management.kg2network.order import QOS
from sut.KG_sparql_full.graph_management.kg2network.qos_evidence import qos_native_evidence

from .test_kg2network_qos_reconcile import _graph, _infra, _rule


def _device(*, qdisc: str, classes: str, filters: str,
            status: dict[str, bool] | None = None) -> dict:
    return {"wan1": {"running": {"interfaces": {"eth2": {
        "qdisc": qdisc,
        "class": classes,
        "filter": filters,
        "_command_ok": status if status is not None else {
            "qdisc": True, "class": True, "filter": True},
    }}}}}


def _compile(before: str, after: str, device_data: dict | None, *,
             extract: bool = True):
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds={"wan1": "linux"})
    new_ctx = GraphContext(new, kinds={"wan1": "linux"})
    evidence = (qos_native_evidence(device_data, old_ctx, new_ctx)
                if extract else None)
    return (compile_delta(
        diff(old, new), old_ctx, new_ctx, qos_evidence=evidence), evidence)


ROOT = "class htb 1:1 root rate 10Mbit ceil 10Mbit burst 1600b cburst 1600b\n"


def _leaf(classid: str, rate: str, priority: str, *,
          ceil: str = "10Mbit",
          burst: str = "1600b", cburst: str = "1600b",
          extra: str = "") -> str:
    return (f"class htb {classid} parent 1:1 prio {priority} rate {rate} "
            f"ceil {ceil} burst {burst} cburst {cburst}{extra}\n")


CLASSIFIER_PREFIX = "10.10.10.0/24"


def _classifier_repair_rules(name: str = "Assured", classid: str = "1:10",
                             *, priority: str = "7") -> tuple[str, str]:
    """Return (filter-absent, filter-present) rules sharing one Discriminant."""
    present = _rule(
        name, classid, rate="8Mbit", priority=priority,
        prefix=CLASSIFIER_PREFIX)
    absent = present.replace(
        f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    return absent, present


def test_shipped_default_20_class_deletion_is_dependency_refused() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "Default", "1:20", rate="8Mbit", priority="2", prefix="DEFAULT")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 25 r2q 10 default 0x20\n",
        classes=ROOT + _leaf("1:20", "8Mbit", "2"),
        filters="",
    )

    plan, evidence = _compile(before, base, data)

    assert evidence is not None
    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "root qdisc 1: default 1:20" in why
    assert "same atomic native mutation" in why


def test_target_only_class_addition_requires_proven_vacancy() -> None:
    base = _infra("wan1", "eth2")
    after = base + _rule("New", "1:30", rate="4Mbit", priority="3")
    vacant = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT,
        filters="",
    )

    plan, _ = _compile(base, after, vacant)

    assert plan.unrepresentable == []
    assert len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert mutation.forward == (
        "tc class replace dev eth2 parent 1:1 classid 1:30 htb "
        "rate 4mbit ceil 10mbit prio 3",)
    assert mutation.rollback == ("tc class del dev eth2 classid 1:30",)
    # The same complete observation must produce a stable safe patch.
    again, _ = _compile(base, after, vacant)
    assert again.to_ani() == plan.to_ani()


def test_occupied_target_only_class_is_not_replaced() -> None:
    base = _infra("wan1", "eth2")
    after = base + _rule("New", "1:30", rate="4Mbit", priority="3")
    occupied = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:30", "3Mbit", "7"),
        filters="",
    )

    plan, _ = _compile(base, after, occupied)

    assert plan.mutations == []
    assert "target-only native seat is occupied" in " ".join(
        item.why for item in plan.unrepresentable)


def test_identical_live_occupant_is_proven_noop_with_no_rollback_delete() -> None:
    base = _infra("wan1", "eth2")
    after = base + _rule("Discovered", "1:30", rate="4Mbit", priority="3")
    data = _device(
        qdisc=("qdisc htb 1: root refcnt 2 default 0x20\n"
               "qdisc netem 30: parent 1:30 limit 1000 delay 5ms\n"),
        classes=ROOT + _leaf(
            "1:30", "4Mbit", "3", burst="1600b", cburst="1700b"),
        filters=("filter parent 1: protocol ip pref 9 u32 chain 0 "
                 "fh 800::800 order 2048 key ht 800 bkt 0 "
                 "flowid 1:30 not_in_hw\n"),
    )

    plan, evidence = _compile(base, after, data)

    assert evidence is not None and plan.unrepresentable == []
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    payload = plan.to_ani()
    assert payload["changes"] == []
    assert "tc class del dev eth2 classid 1:30" not in str(payload)


def test_replace_preserves_effective_burst_and_exactly_restores_preimage() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="2Mbit", priority="1")
    after = base + _rule("Assured", "1:10", rate="8Mbit", priority="1")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf(
            "1:10", "2Mbit", "1", burst="1600b", cburst="1700b"),
        filters="",
    )

    plan, evidence = _compile(before, after, data)

    assert evidence is not None and plan.unrepresentable == []
    assert len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert mutation.forward == (
        "tc class replace dev eth2 parent 1:1 classid 1:10 htb "
        "rate 8mbit ceil 10mbit prio 1 burst 1600b cburst 1700b",)
    assert mutation.rollback == (
        "tc class replace dev eth2 parent 1:1 classid 1:10 htb "
        "rate 2mbit ceil 10mbit prio 1 burst 1600b cburst 1700b",)


def test_sibling_root_agreement_emits_one_native_root_replace() -> None:
    base = _infra("wan1", "eth2")
    before = (base
              + _rule("A", "1:10", rate="2Mbit", priority="1",
                      class_ceiling="8Mbit", circuit="10Mbit",
                      circuit_ceiling="12Mbit")
              + _rule("B", "1:20", rate="3Mbit", priority="2",
                      class_ceiling="8Mbit", circuit="10Mbit",
                      circuit_ceiling="12Mbit"))
    after = (base
             + _rule("A", "1:10", rate="2Mbit", priority="1",
                     class_ceiling="8Mbit", circuit="11Mbit",
                     circuit_ceiling="12Mbit")
             + _rule("B", "1:20", rate="3Mbit", priority="2",
                     class_ceiling="8Mbit", circuit="11Mbit",
                     circuit_ceiling="12Mbit"))
    root = ("class htb 1:1 root rate 10Mbit ceil 12Mbit "
            "burst 1600b cburst 1700b\n")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=(root
                 + _leaf("1:10", "2Mbit", "1", ceil="8Mbit")
                 + _leaf("1:20", "3Mbit", "2", ceil="8Mbit")),
        filters="",
    )

    plan, _ = _compile(before, after, data)

    assert plan.unrepresentable == [] and len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert mutation.seat.kind == "qos-root-class"
    assert mutation.provenance == frozenset({":QoS_A", ":QoS_B"})
    assert mutation.forward == (
        "tc class replace dev eth2 parent 1: classid 1:1 htb "
        "rate 11mbit ceil 12mbit burst 1600b cburst 1700b",)
    assert mutation.rollback == (
        "tc class replace dev eth2 parent 1: classid 1:1 htb "
        "rate 10mbit ceil 12mbit burst 1600b cburst 1700b",)


@pytest.mark.parametrize(("root", "expected"), [
    (
        "class htb 1:1 root rate 10Mbit ceil 12Mbit burst 1600b "
        "cburst 1700b mystery 7\n",
        "different, malformed, or non-replayable",
    ),
    ("", "HTB root class 1:1 is vacant"),
], ids=["opaque-root-option", "missing-root-row"])
def test_root_replace_requires_complete_replayable_matching_preimage(
        root: str, expected: str) -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", class_ceiling="8Mbit", circuit="10Mbit",
        circuit_ceiling="12Mbit")
    after = base + _rule(
        "A", class_ceiling="8Mbit", circuit="11Mbit",
        circuit_ceiling="12Mbit")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=root + _leaf("1:10", "5Mbit", "1", ceil="8Mbit"),
        filters="",
    )

    plan, _ = _compile(before, after, data)

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert expected in " ".join(item.why for item in plan.unrepresentable)


def test_first_leaf_does_not_invent_missing_root_hierarchy() -> None:
    base = _infra("wan1", "eth2")
    after = base + _rule("New", "1:30", rate="4Mbit", priority="3")
    data = _device(
        qdisc="qdisc noqueue 0: root refcnt 2\n",
        classes="",
        filters="",
    )

    plan, _ = _compile(base, after, data)

    assert plan.mutations == []
    assert "qdisc creation or replacement is outside graph ownership" in " ".join(
        item.why for item in plan.unrepresentable)


def test_last_leaf_delete_preserves_preprovisioned_root_hierarchy() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Old", "1:10", rate="2Mbit", priority="1")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "2Mbit", "1"),
        filters="",
    )

    plan, _ = _compile(before, base, data)

    assert plan.unrepresentable == [] and len(plan.mutations) == 1
    assert plan.mutations[0].seat.kind == "qos-class"
    payload = plan.to_ani()
    assert payload["changes"][0]["commands"] == [
        "tc class del dev eth2 classid 1:10"]
    assert not any(" classid 1:1 " in line or "qdisc" in line
                   for change in payload["changes"]
                   for line in (change["commands"]
                                + change["rollback_commands"]))


def test_child_qdisc_and_filter_dependencies_keep_native_filter_order() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="2Mbit", priority="1")
    filters = (
        "filter parent 1: protocol ip pref 5 u32 chain 0 fh 800::801 "
        "order 4096 key ht 800 bkt 0 flowid 1:10 not_in_hw\n"
        "  match 0a000000/ff000000 at 12\n"
        "filter parent 1: protocol ip pref 5 u32 chain 0 fh 800::800 "
        "order 2048 key ht 800 bkt 0 flowid 1:10 not_in_hw\n"
        "  match 0a0a0000/ffff0000 at 12\n"
    )
    data = _device(
        qdisc=("qdisc htb 1: root refcnt 2 default 0x20\n"
               "qdisc netem 10: parent 1:10 limit 1000 delay 5ms\n"),
        classes=ROOT + _leaf("1:10", "2Mbit", "1"),
        filters=filters,
    )

    plan, evidence = _compile(before, base, data)

    assert evidence is not None
    snapshot = next(iter(evidence.interfaces.values()))
    assert [item.order for item in snapshot.filters] == ["4096", "2048"]
    assert [item.handle for item in snapshot.filters] == [
        "800::801", "800::800"]
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "child qdisc 10: (netem)" in why
    assert why.index("order 4096") < why.index("order 2048")


@pytest.mark.parametrize("device_data", [
    _device(
        qdisc="qdisc htb 1: root default 0x20\n",
        classes=ROOT + _leaf("1:10", "2Mbit", "1"),
        filters="",
        status={"qdisc": True, "class": False, "filter": True},
    ),
    {"wan1": {"running": {"interfaces": {"eth2": {
        "qdisc": "qdisc htb 1: root default 0x20\n",
        "class": ROOT + _leaf("1:10", "2Mbit", "1"),
        "filter": "",
    }}}}},
    _device(
        qdisc="this is not qdisc output\n",
        classes=ROOT + _leaf("1:10", "2Mbit", "1"),
        filters="",
    ),
], ids=["failed-query", "missing-status", "malformed-qdisc"])
def test_failed_or_malformed_snapshot_is_unknown(device_data: dict) -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="2Mbit", priority="1")
    after = base + _rule("Assured", "1:10", rate="8Mbit", priority="1")

    plan, evidence = _compile(before, after, device_data)

    assert evidence is not None and evidence.classes == {}
    assert plan.mutations == []
    assert "evidence is missing" in " ".join(
        item.why for item in plan.unrepresentable)


def test_unknown_effective_class_option_withholds_exact_rollback() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="2Mbit", priority="1")
    after = base + _rule("Assured", "1:10", rate="8Mbit", priority="1")
    data = _device(
        qdisc="qdisc htb 1: root default 0x20\n",
        classes=ROOT + _leaf(
            "1:10", "2Mbit", "1", extra=" mystery 7"),
        filters="",
    )

    plan, evidence = _compile(before, after, data)

    assert evidence is not None and evidence.classes
    assert plan.mutations == []
    assert "non-replayable effective options" in " ".join(
        item.why for item in plan.unrepresentable)


def test_graph_only_true_delta_does_not_invent_native_preimage() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="2Mbit", priority="1")
    after = base + _rule("Assured", "1:10", rate="8Mbit", priority="1")

    plan, _ = _compile(before, after, None, extract=False)

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert "complete qdisc/class/filter evidence is missing" in " ".join(
        item.why for item in plan.unrepresentable)


def test_discriminant_only_repair_owns_one_proven_empty_filter_band() -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()
    before, after = base + absent, base + present
    old, new = _graph(before), _graph(after)
    changes = {change.subject.iri: change for change in diff(old, new).changes}
    assert set(changes) == {":Disc_Assured", ":QoS_Assured"}
    assert changes[":Disc_Assured"].changed_predicates == frozenset({
        ":disc_source_prefix"})
    assert (changes[":QoS_Assured"].before.properties
            == changes[":QoS_Assured"].after.properties)

    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters="",
    )
    plan, evidence = _compile(before, after, data)

    assert evidence is not None
    assert next(iter(evidence.interfaces.values())).filters == ()
    assert plan.unrepresentable == [] and plan.structural == []
    assert plan.commands == [] and plan.commits == []
    assert len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert mutation.target == "wan1"
    assert mutation.seat.kind == "qos-filter-band"
    assert mutation.seat.key == ("eth2", "1:", "ip", "1", "u32")
    assert mutation.forward == (
        "tc filter add dev eth2 parent 1: protocol ip prio 1 u32 "
        "match ip src 10.10.10.0/24 flowid 1:10",
    )
    assert mutation.rollback == (
        "tc filter del dev eth2 parent 1: protocol ip prio 1 u32",
    )
    assert mutation.order == QOS
    assert mutation.provenance == frozenset({":QoS_Assured"})
    assert plan.to_ani()["changes"] == [{
        "target": "wan1",
        "commands": list(mutation.forward),
        "rollback_commands": list(mutation.rollback),
        "reason": (
            "install IPv4 source classifier for 1:10 on eth2 in proven-empty "
            "filter preference band 1"),
    }]


@pytest.mark.parametrize(("device_data", "complete", "expected"), [
    (
        _device(
            qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
            classes=ROOT + _leaf("1:10", "8Mbit", "7"),
            filters=("filter parent 1: protocol ip pref 9 u32 chain 0 "
                     "fh 800::800 order 2048 key ht 800 bkt 0 "
                     "flowid 1:20 not_in_hw\n"),
        ),
        True,
        "already contains native filters",
    ),
    (None, False, "complete qdisc/class/filter evidence is missing"),
    (
        _device(
            qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
            classes=ROOT + _leaf("1:10", "8Mbit", "7"),
            filters="not tc filter output\n",
        ),
        False,
        "complete qdisc/class/filter evidence is missing",
    ),
], ids=["nonempty", "missing", "malformed"])
def test_classifier_repair_refuses_unproven_empty_filter_inventory(
        device_data: dict | None, complete: bool, expected: str) -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()

    plan, evidence = _compile(base + absent, base + present, device_data)

    assert evidence is not None
    assert bool(evidence.interfaces) is complete
    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert plan.structural == []
    assert {item.iri for item in plan.unrepresentable} == {":QoS_Assured"}
    assert expected in " ".join(item.why for item in plan.unrepresentable)


@pytest.mark.parametrize(("qdisc", "classes", "expected"), [
    (
        "qdisc noqueue 0: root refcnt 2\n",
        ROOT + _leaf("1:10", "8Mbit", "7"),
        "exactly one matching HTB root qdisc 1:",
    ),
    (
        "qdisc htb 1: root refcnt 2 default 0x20\n",
        _leaf("1:10", "8Mbit", "7"),
        "no exact matching native HTB root class 1:1",
    ),
    (
        "qdisc htb 1: root refcnt 2 default 0x20\n",
        ROOT,
        "no exact matching native HTB class occupant",
    ),
], ids=["root-qdisc", "root-class", "leaf-class"])
def test_classifier_repair_requires_matching_root_and_flowid_class(
        qdisc: str, classes: str, expected: str) -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()
    data = _device(qdisc=qdisc, classes=classes, filters="")

    plan, _ = _compile(base + absent, base + present, data)

    assert plan.mutations == []
    assert expected in " ".join(item.why for item in plan.unrepresentable)


def test_classifier_repair_refuses_a_graph_native_inventory_contradiction(
        ) -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()
    existing = _rule(
        "Existing", "1:20", rate="2Mbit", priority="2",
        prefix="10.20.20.0/24")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=(ROOT + _leaf("1:10", "8Mbit", "7")
                 + _leaf("1:20", "2Mbit", "2")),
        filters="",
    )

    plan, _ = _compile(
        base + absent + existing, base + present + existing, data)

    assert plan.mutations == []
    assert "requires an empty before-graph classifier inventory" in " ".join(
        item.why for item in plan.unrepresentable)


def test_classifier_repair_refuses_an_incomplete_graph_classifier_inventory(
        ) -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()
    hidden_classifier = _rule(
        "Existing", "1:20", rate="2Mbit", priority="2",
        prefix="10.20.20.0/24",
    ).replace('    :setTransmitRate "2Mbit" ;\n', "")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=(ROOT + _leaf("1:10", "8Mbit", "7")
                 + _leaf("1:20", "2Mbit", "2")),
        filters="",
    )

    plan, _ = _compile(
        base + absent + hidden_classifier,
        base + present + hidden_classifier,
        data,
    )

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert {item.iri for item in plan.unrepresentable} == {":QoS_Assured"}
    assert "graph classifier inventory is not provably complete" in " ".join(
        item.why for item in plan.unrepresentable)


# --- filter bands named by the graph -----------------------------------------------
# With :disc_filter_preference on the Discriminant a classifier has a native seat:
# the u32 band on its interface. Added into a band the evidence proves empty,
# removed from a band the evidence proves holds exactly it; the band is the
# rollback unit either way, and other bands are never touched.

def _band_filter(preference: str, flowid: str, prefix_hex: str, mask_hex: str,
                 handle: str = "800::800") -> str:
    return (f"filter parent 1: protocol ip pref {preference} u32 chain 0 fh {handle} "
            f"order 2048 key ht 800 bkt 0 flowid {flowid} not_in_hw\n"
            f"  match {prefix_hex}/{mask_hex} at 12\n")


def test_u32_source_prefix_is_read_back_from_the_match_line() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.qos_evidence import _u32_source_prefix
    lines = _band_filter("5", "1:10", "0a0a0a00", "ffffff00").splitlines()
    assert _u32_source_prefix(lines) == "10.10.10.0/24"
    assert _u32_source_prefix(["filter parent 1: protocol ip pref 5 u32", "  match 0a0a0a00/ffffff00 at 16"]) is None


def test_a_classifier_with_a_band_is_added_into_its_proven_empty_band() -> None:
    base = _infra("wan1", "eth2")
    absent = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    absent = absent.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    # Another band is occupied; the old single-addition rule refused that outright.
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7") + _leaf("1:20", "2Mbit", "2"),
        filters=_band_filter("9", "1:20", "0a141400", "ffffff00"),
    )
    plan, _ = _compile(base + absent, base + present, data)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.seat.kind == "qos-filter-band" and mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    assert mutation.forward == (
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 match ip src 10.10.10.0/24 flowid 1:10",)
    assert mutation.rollback == ("tc filter del dev eth2 parent 1: protocol ip prio 5 u32",)
    assert mutation.order == QOS


def test_addition_refuses_an_occupied_band_by_naming_its_occupant() -> None:
    base = _infra("wan1", "eth2")
    absent = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    absent = absent.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7") + _leaf("1:20", "2Mbit", "2"),
        filters=_band_filter("5", "1:20", "0a141400", "ffffff00"),
    )
    plan, _ = _compile(base + absent, base + present, data)
    assert plan.mutations == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "filter band 5" in why and "already holds" in why and "flowid 1:20" in why


def test_two_classes_and_their_classifiers_land_in_one_plan_classes_first() -> None:
    """The qos m1 shape: two leaf classes and their filters restored together."""
    base = _infra("wan1", "eth2")
    after = (base
             + _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix="10.10.10.0/24", preference="5")
             + _rule("Bulk", "1:20", rate="2Mbit", priority="2", prefix="10.20.20.0/24", preference="7"))
    data = _device(qdisc="qdisc htb 1: root refcnt 2 default 0x20\n", classes=ROOT, filters="")
    plan, _ = _compile(base, after, data)
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert forward == [
        "tc class replace dev eth2 parent 1:1 classid 1:10 htb rate 8mbit ceil 10mbit prio 7",
        "tc class replace dev eth2 parent 1:1 classid 1:20 htb rate 2mbit ceil 10mbit prio 2",
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 match ip src 10.10.10.0/24 flowid 1:10",
        "tc filter add dev eth2 parent 1: protocol ip prio 7 u32 match ip src 10.20.20.0/24 flowid 1:20",
    ], forward


def test_a_classifier_is_removed_from_the_band_that_holds_exactly_it() -> None:
    base = _infra("wan1", "eth2")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    absent = present.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=_band_filter("5", "1:10", "0a0a0a00", "ffffff00"),
    )
    plan, _ = _compile(base + present, base + absent, data)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.forward == ("tc filter del dev eth2 parent 1: protocol ip prio 5 u32",)
    assert mutation.rollback == (
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 match ip src 10.10.10.0/24 flowid 1:10",)


def test_removal_refuses_when_the_band_does_not_hold_exactly_that_filter() -> None:
    base = _infra("wan1", "eth2")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    absent = present.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    shared = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7") + _leaf("1:20", "2Mbit", "2"),
        filters=(_band_filter("5", "1:10", "0a0a0a00", "ffffff00")
                 + _band_filter("5", "1:20", "0a141400", "ffffff00", handle="800::801")),
    )
    plan, _ = _compile(base + present, base + absent, shared)
    assert plan.mutations == []
    assert any("not exactly the classifier" in item.why for item in plan.unrepresentable), plan.unrepresentable
    other_prefix = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=_band_filter("5", "1:10", "0a141400", "ffffff00"),
    )
    plan, _ = _compile(base + present, base + absent, other_prefix)
    assert plan.mutations == [] and any("not exactly the classifier" in item.why for item in plan.unrepresentable)


def test_a_class_leaves_with_its_own_filter_ahead_of_it() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="8Mbit", priority="7", prefix=CLASSIFIER_PREFIX, preference="5")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=_band_filter("5", "1:10", "0a0a0a00", "ffffff00"),
    )
    plan, _ = _compile(before, base, data)
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = [line for change in plan.to_ani()["changes"] for line in change["commands"]]
    assert forward == [
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",
        "tc class del dev eth2 classid 1:10",
    ], forward


def test_a_classifier_without_a_band_keeps_the_old_refusal_beside_native_filters() -> None:
    base = _infra("wan1", "eth2")
    absent, present = _classifier_repair_rules()
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7") + _leaf("1:20", "2Mbit", "2"),
        filters=_band_filter("9", "1:20", "0a141400", "ffffff00"),
    )
    plan, _ = _compile(base + absent, base + present, data)
    assert plan.mutations == []
    assert any("already contains native filters" in item.why for item in plan.unrepresentable)


# --- verbatim `tc filter show dev <if>` text -----------------------------------------
# Captured from iproute2 6.1.0 in a private netns after exactly one
# `tc filter add dev <if> parent 1: protocol ip prio 5 u32 match ip src
# 10.10.10.0/24 flowid 1:10`. One u32 filter prints THREE `filter ` header lines --
# the chain, its hash table, and the element -- and the element spells the class
# `*flowid`, the `*` being TC_U32_TERMINAL rather than part of the keyword. Trailing
# spaces are tc's own.
REAL_ONE_FILTER = (
    "filter parent 1: protocol ip pref 5 u32 chain 0 \n"
    "filter parent 1: protocol ip pref 5 u32 chain 0 fh 800: ht divisor 1 \n"
    "filter parent 1: protocol ip pref 5 u32 chain 0 fh 800::800 order 2048 "
    "key ht 800 bkt 0 *flowid 1:10 not_in_hw \n"
    "  match 0a0a0a00/ffffff00 at 12\n"
)


def test_one_real_u32_filter_reads_back_as_one_filter_holding_its_flowid() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.qos_evidence import _filters

    (item,) = _filters(REAL_ONE_FILTER)

    assert item.flowid == "1:10"
    assert item.handle == "800::800"
    assert item.preference == "5" and item.protocol == "ip"
    assert item.source_prefix == "10.10.10.0/24"


def test_a_class_a_real_filter_binds_is_not_deleted_out_from_under_it() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="8Mbit", priority="7")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=REAL_ONE_FILTER,
    )

    plan, _ = _compile(before, base, data)

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "it is referenced by filter pref 5 fh 800::800 order 2048" in why


def test_a_classifier_is_removed_from_a_band_read_from_verbatim_tc_text() -> None:
    base = _infra("wan1", "eth2")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7",
                    prefix=CLASSIFIER_PREFIX, preference="5")
    absent = present.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=REAL_ONE_FILTER,
    )

    plan, _ = _compile(base + present, base + absent, data)

    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.forward == (
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",)
    assert mutation.rollback == (
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 "
        "match ip src 10.10.10.0/24 flowid 1:10",)


# Same capture, for `... u32 match ip src 10.10.10.0/24 match ip dst 192.168.0.0/16
# flowid 1:10`: the whole selector is two match lines, and only the first is at
# offset 12.
REAL_SOURCE_AND_DESTINATION_FILTER = (
    "filter parent 1: protocol ip pref 5 u32 chain 0 \n"
    "filter parent 1: protocol ip pref 5 u32 chain 0 fh 801: ht divisor 1 \n"
    "filter parent 1: protocol ip pref 5 u32 chain 0 fh 801::800 order 2048 "
    "key ht 801 bkt 0 *flowid 1:10 not_in_hw \n"
    "  match 0a0a0a00/ffffff00 at 12\n"
    "  match c0a80000/ffff0000 at 16\n"
)


def test_a_filter_matching_more_than_the_source_prefix_is_not_the_classifier(
        ) -> None:
    base = _infra("wan1", "eth2")
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7",
                    prefix=CLASSIFIER_PREFIX, preference="5")
    absent = present.replace(f':disc_source_prefix "{CLASSIFIER_PREFIX}" ;', "")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=REAL_SOURCE_AND_DESTINATION_FILTER,
    )

    plan, evidence = _compile(base + present, base + absent, data)

    assert evidence is not None
    (native,) = next(iter(evidence.interfaces.values())).filters
    assert native.source_prefix is None
    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert "not exactly the classifier" in " ".join(
        item.why for item in plan.unrepresentable)


def test_a_non_contiguous_u32_mask_is_not_read_back_as_a_prefix() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.qos_evidence import _u32_source_prefix

    lines = _band_filter("5", "1:10", "0a0a0a00", "ffffff01").splitlines()

    assert _u32_source_prefix(lines) is None


# iproute2 prints `prio` on an HTB class exactly while that class has no children
# (`if (!hopt->level)` in q_htb.c), so a root waiting for its leaves always prints
# `prio 0` and loses the token again the moment one lands.  Verified on iproute2
# 6.1.0: `class htb 1:1 root prio 0 rate 10Mbit ...`, then no `prio` after
# `tc class add ... classid 1:10`.
CHILDLESS_ROOT = ("class htb 1:1 root prio 0 rate 10Mbit ceil 10Mbit "
                  "burst 1600b cburst 1600b\n")


def test_leaves_are_restored_under_a_root_that_prints_prio_zero() -> None:
    """The qos m1 shape as the device really prints it while its leaves are gone."""
    base = _infra("wan1", "eth2")
    after = (base
             + _rule("Assured", "1:10", rate="8Mbit", priority="7",
                     prefix="10.10.10.0/24", preference="5")
             + _rule("Bulk", "1:20", rate="2Mbit", priority="2",
                     prefix="10.20.20.0/24", preference="7"))
    data = _device(qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
                   classes=CHILDLESS_ROOT, filters="")

    plan, _ = _compile(base, after, data)

    assert plan.unrepresentable == [], plan.unrepresentable
    forward = [line for change in plan.to_ani()["changes"]
               for line in change["commands"]]
    assert forward == [
        "tc class replace dev eth2 parent 1:1 classid 1:10 htb rate 8mbit ceil 10mbit prio 7",
        "tc class replace dev eth2 parent 1:1 classid 1:20 htb rate 2mbit ceil 10mbit prio 2",
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 match ip src 10.10.10.0/24 flowid 1:10",
        "tc filter add dev eth2 parent 1: protocol ip prio 7 u32 match ip src 10.20.20.0/24 flowid 1:20",
    ], forward


def test_a_root_carrying_a_non_default_prio_stays_non_replayable() -> None:
    base = _infra("wan1", "eth2")
    after = base + _rule("New", "1:30", rate="4Mbit", priority="3")
    # `tc class replace ... htb rate X ceil Y` writes no prio and the class prints
    # `prio 0` afterwards, so this root cannot be restored by that command.
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=("class htb 1:1 root prio 3 rate 10Mbit ceil 10Mbit "
                 "burst 1600b cburst 1600b\n"),
        filters="",
    )

    plan, _ = _compile(base, after, data)

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    assert "different, malformed, or non-replayable" in " ".join(
        item.why for item in plan.unrepresentable)


# Two protocols cannot share a preference inside one chain: the kernel answers
# EINVAL ("Filter with specified priority/protocol not found", iproute2 6.1.0).
# Chains number their preferences independently, so any chain but 0 can hold pref 5
# for another protocol, and `tc filter del ... protocol ip prio 5 u32` addresses
# chain 0 alone.  Verified there: with `protocol ip pref 5 u32` in chain 0 and a
# `protocol ipv6 pref 5` filter in chain 1, both naming 1:10, that delete leaves the
# ipv6 filter standing and `tc class del dev lo classid 1:10` then answers
# "Error: HTB class in use." (exit 2).  The row is written as iproute2 prints a
# classifier that is not u32, because two u32 filters on one interface share a
# hash-table set and print each other's tables, which `band_of` refuses anyway.
IPV6_TWIN_BAND = (
    "filter parent 1: protocol ipv6 pref 5 basic chain 1 handle 0x1 flowid 1:10\n"
)


def test_a_same_band_filter_of_another_protocol_still_holds_the_class() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("Assured", "1:10", rate="8Mbit", priority="7",
                          prefix=CLASSIFIER_PREFIX, preference="5")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=REAL_ONE_FILTER + IPV6_TWIN_BAND,
    )

    plan, _ = _compile(before, base, data)

    assert plan.mutations == [] and plan.to_ani()["changes"] == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "cannot delete HTB class 1:10" in why and "pref 5" in why


def test_the_band_this_transaction_empties_is_free_for_its_own_new_filter() -> None:
    """The band a removal empties is not read as occupied by the filter leaving it.

    Pins the key the class-dependency scan and this vacancy check share: they must
    name the same band the emitted delete addresses.
    """
    base = _infra("wan1", "eth2")
    before = _rule("Assured", "1:10", rate="8Mbit", priority="7",
                   prefix=CLASSIFIER_PREFIX, preference="5")
    after = _rule("Assured", "1:10", rate="8Mbit", priority="7",
                  prefix="10.30.30.0/24", preference="5")
    data = _device(
        qdisc="qdisc htb 1: root refcnt 2 default 0x20\n",
        classes=ROOT + _leaf("1:10", "8Mbit", "7"),
        filters=REAL_ONE_FILTER,
    )

    plan, _ = _compile(base + before, base + after, data)

    assert plan.unrepresentable == [], plan.unrepresentable
    forward = [line for change in plan.to_ani()["changes"]
               for line in change["commands"]]
    assert forward == [
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 "
        "match ip src 10.30.30.0/24 flowid 1:10",
    ], forward
