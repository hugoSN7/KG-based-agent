"""Our payload must satisfy the real ANI validator, not our idea of it.

Imports `ContainerLabANI` from the benchmark and calls its own
`_validate_native_commands`, so a drift in the contract fails here rather than on a
live device.
"""
from __future__ import annotations

import sys
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/ -> variant package -> sut/ -> bench/
# The package is imported by its own name, so its parent directory goes on the path;
# the benchmark root joins it because these tests check our payload against the real
# ANI validator rather than a copy of it.
_HERE = Path(__file__).resolve()
BENCH = _HERE.parents[5]
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(_HERE.parents[2]))

from benchmarks.platforms.containerlab.ani import ANIRequestError, ContainerLabANI  # noqa: E402

from sut.KG_sparql_full.graph_management.kg2network import Command, Plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.ani import ANIError, validate  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import Unrepresentable  # noqa: E402


def _plan() -> Plan:
    from sut.KG_sparql_full.graph_management.kg2network.model import CompilePurpose
    return Plan(purpose=CompilePurpose.DELTA_APPLY, commands=[
        Command("leaf2", "set / interface ethernet-1/40 admin-state enable",
                "set / interface ethernet-1/40 admin-state disable", "port was down", 10),
        Command("leaf2",
                "set / network-instance default static-routes route 10.0.0.0/16 blackhole admin-state enable",
                "delete / network-instance default static-routes route 10.0.0.0/16",
                "route missing", 30),
    ])


def test_payload_passes_the_real_ani_validator() -> None:
    payload = _plan().to_ani()
    for change in payload["changes"]:
        ContainerLabANI._validate_native_commands(change["commands"])
        ContainerLabANI._validate_native_commands(change["rollback_commands"])
    print(f"  real ANI validator : accepted {sum(len(c['commands']) for c in payload['changes'])} commands")


def test_our_validator_rejects_what_ani_rejects() -> None:
    for bad in (
        "set a ; set b", "set a\nset b", "set a\rset b", "set a\x00set b",
        "sr_cli info", "docker exec x", "commit now", "commit\tnow",
        "commit\vnow", "commit\fnow", "commit\rnow", "enter\tcandidate",
        "discard\tno-prompt", "COMMIT\tNOW", "COMMIT NOW",
    ):
        # the ANI refuses it
        try:
            ContainerLabANI._validate_native_commands([bad])
            raise AssertionError(f"ANI unexpectedly accepted {bad!r}")
        except ANIRequestError:
            pass
        # and so do we, before it is sent
        plan = Plan(commands=[Command("leaf2", bad, None, "x", 10)])
        try:
            validate(plan.to_ani())
            raise AssertionError(f"we unexpectedly accepted {bad!r}")
        except ANIError:
            pass
    print("  parity             : separators, wrappers and session controls rejected")


def test_validator_refuses_lost_or_irreversible_work() -> None:
    with_rollback = {
        "target": "leaf2",
        "commands": ["set / interface ethernet-1/40 admin-state enable"],
        "rollback_commands": ["set / interface ethernet-1/40 admin-state disable"],
    }
    invalid = (
        {"changes": [dict(with_rollback)], "dropped_targets": ["leaf1"]},
        {"changes": [{**with_rollback, "rollback_commands": []}]},
        {"changes": [{key: value for key, value in with_rollback.items()
                      if key != "rollback_commands"}]},
        {"changes": [{**with_rollback, "rollback_commands": "set old"}]},
    )
    for payload in invalid:
        try:
            validate(payload)
            raise AssertionError(f"accepted partial or irreversible payload {payload!r}")
        except ANIError:
            pass

    validate({"changes": [with_rollback]})


def test_ordering_survives_grouping() -> None:
    payload = _plan().to_ani()
    commands = payload["changes"][0]["commands"]
    assert "interface" in commands[0], commands
    assert "static-routes" in commands[1], commands
    print("  ordering           : interface before route, preserved through grouping")


def test_partial_application_is_refused() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.ani import submit
    plan = _plan()
    plan.unrepresentable.append(
        Unrepresentable(":Route_x", (":Route",), "added", "no backend"))
    try:
        submit(plan, ani=None)  # must refuse before touching the ANI
        raise AssertionError("submitted a plan with unrepresentable differences")
    except ANIError as exc:
        assert "third state" in str(exc)
    print("  partial plan       : refused rather than half-applied")


def test_only_a_delta_apply_plan_may_be_submitted() -> None:
    """FULL_RENDER is a projection artifact; an unstated purpose is not a licence."""
    from sut.KG_sparql_full.graph_management.kg2network.ani import submit
    from sut.KG_sparql_full.graph_management.kg2network.model import CompilePurpose

    full = _plan()
    full.purpose = CompilePurpose.FULL_RENDER
    try:
        submit(full, ani=None)
        raise AssertionError("submitted a FULL_RENDER plan")
    except ANIError as exc:
        assert "delta-apply" in str(exc)

    unstated = _plan()
    unstated.purpose = None
    try:
        submit(unstated, ani=None)
        raise AssertionError("submitted a plan with no stated purpose")
    except ANIError as exc:
        assert "delta-apply" in str(exc)
    print("  submit purpose     : FULL_RENDER and unstated purpose refused")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nANI 계약 테스트 통과")
