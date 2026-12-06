"""Read every graphable device through the ANI, as the evidence a graph is built from.

`build.py` never fetches anything itself; this module does, and only through the ANI, so
every read is counted. `KG_full_context` and `KG_simple_context` call it on their own
behalf before the model's first turn and after each change (`sut/KG_full_context/graph.py`):
the model never chooses what is read. The whole lab is read in one call
(`collect_evidence`), after the learned tables are primed (`prime_learned_tables`).
"""
from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from . import build


#: The ANI operation every build calls before it reads the devices (ANI v0.11): the judge's
#: priming, offered to no model (`ContainerLabANI.prime_learned_tables`).
PRIME_OPERATION = "prime_learned_tables"


def prime_learned_tables(ani: Any) -> dict[str, Any]:
    """Before a build reads the devices: the judge's priming, run again, and what it did.

    A Linux node is cabled from the ARP or MAC entry its neighbour holds for it, gone about a
    minute after the node's last frame. The judge primes once, before the subject; a build comes
    when the model asks for it, or when KG_full_context rebuilds after a change, minutes later.
    In main06, 96 of the 113 graphs KG_full_context rebuilt held 3 or 4 of campus_small's 8
    cables, and a server whose port a fault had shut stayed uncabled after the model brought
    the port up. Every build therefore primes first (2026-11-20, Hugo), and is read from tables
    in the state the judge leaves them in before the subject.

    Traffic and no configuration: each Linux node pings each data-plane next hop once, each
    leased client asks its resolver once. One call against the ANI's cap. Never fatal: a
    priming that failed (an ANI before v0.11, the cap reached) is reported, and the build reads
    the tables as they are.
    """
    started = time.monotonic()
    try:
        answer = ani.dispatch(PRIME_OPERATION, {}, task=None)
    except Exception as exc:  # noqa: BLE001 - a build is not refused for want of a priming
        answer = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(answer, Mapping):
        answer = {"ok": False, "error": "the ANI returned a non-object response"}
    return {"ok": answer.get("ok") is True,
            **{key: answer[key] for key in ("gateway_pings", "resolver_queries", "error")
               if answer.get(key) is not None},
            "seconds": round(time.monotonic() - started, 3)}


def graphable_nodes(ani: Any) -> list[str]:
    """Every node the graph could hold — the full set, not a model's selection.

    Three platforms are parsed: the SR Linux switches, the VyOS firewall, and the Linux
    nodes the graph describes — the shaped WAN edge, whose `tc` policy is the only place
    the QoS lab's policy exists, and the servers (`web1`, `app1`, `dns-int`, `dns-dmz`).
    The desks of a lab are Linux too and are deliberately left out:
    `build.is_graphable` reads the descriptor's roles to tell them apart. This is both
    what the collector reads and the denominator of the coverage figure; one definition,
    so the two cannot drift apart.
    """
    nodes = getattr(getattr(ani, "env", None), "config", None)
    if nodes is None:
        return []
    return sorted(
        name for name, node in nodes.nodes.items()
        if build.is_graphable(node.kind, _roles(ani, name))
    )


def _roles(ani: Any, name: str) -> list[str]:
    """Roles the abstract descriptor gives a node, [] when it is silent or absent."""
    getter = getattr(ani, "node_roles", None)
    return list(getter(name)) if callable(getter) else []


def collect_evidence(ani: Any, nodes: list[str] | None = None) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Fetch the structured configuration and state of every graphable node.

    One `get_running_config` call for the whole set rather than one per node:
    `ContainerLabANI._structured_device_data` already takes a list, and a single call keeps
    the snapshot as close to a single point in time as the ANI allows.

    Failures are returned beside the evidence rather than raised. The caller reports the
    successfully collected names for diagnostics, but refuses to start graph construction
    unless this function returned usable evidence for every requested node.
    """
    selected = nodes if nodes is not None else graphable_nodes(ani)
    if not selected:
        return {}, [{"node": None, "error": "the lab declares no node the pipeline can parse"}]

    try:
        result = ani.dispatch(
            "get_running_config", {"nodes": selected, "format": "json"}, task=None)
    except Exception as exc:  # noqa: BLE001 - a collection failure belongs in the episode report
        detail = f"collection request failed: {type(exc).__name__}: {exc}"
        return {}, [{"node": name, "error": detail} for name in selected]

    evidence: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    if not isinstance(result, Mapping):
        detail = "the ANI returned a non-object response"
        return {}, [{"node": name, "error": detail} for name in selected]

    if result.get("ok") is not True:
        failures.append({
            "node": None,
            "error": result.get("error") or "the aggregate structured read failed",
        })

    records = result.get("nodes")
    if not isinstance(records, list):
        detail = result.get("error") or "the ANI returned no node result list"
        return {}, [{"node": name, "error": detail} for name in selected]

    requested = set(selected)
    seen: set[str] = set()
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            failures.append({
                "node": None,
                "error": f"the ANI returned a malformed record at index {index}",
            })
            continue
        name = record.get("name")
        if not isinstance(name, str) or name not in requested:
            failures.append({
                "node": name if isinstance(name, str) else None,
                "error": "the ANI returned an unrequested or unnamed node",
            })
            continue
        if name in seen:
            failures.append({"node": name, "error": "the ANI returned this node more than once"})
            evidence.pop(name, None)
            continue
        seen.add(name)

        # `state` is not the acceptance test: only SR Linux has a state datastore, and
        # requiring one here would reject the VyOS firewall and the WAN edge, whose
        # structured form is entirely in `running`. What every platform must return is
        # `running` — without it there is nothing to parse.
        running = record.get("running")
        state = record.get("state")
        documents = record.get("documents")
        expected_kind = ani.env.config.nodes[name].kind
        if (
            record.get("ok") is True
            and record.get("kind") == expected_kind
            and isinstance(running, Mapping)
            and (state is None or isinstance(state, Mapping))
            and (documents is None or isinstance(documents, Mapping))
        ):
            evidence[name] = {
                "kind": record.get("kind"),
                "host": _container_name(ani, name),
                "roles": _roles(ani, name),
                "state": dict(state or {}),
                "running": dict(running),
                "documents": dict(documents or {}),
            }
        else:
            if record.get("ok") is not True:
                error = record.get("error") or "the structured read failed"
            elif record.get("kind") != expected_kind:
                error = (
                    "the ANI returned the wrong node kind: "
                    f"expected {expected_kind!r}, got {record.get('kind')!r}"
                )
            else:
                error = "the ANI returned malformed structured configuration or state"
            failures.append({"node": name, "error": error})

    for name in selected:
        if name not in evidence and not any(failure["node"] == name for failure in failures):
            failures.append({"node": name, "error": "the ANI returned no record for this node"})
    return evidence, failures


def _container_name(ani: Any, name: str | None) -> str | None:
    node = ani.env.config.nodes.get(name)
    return node.container_name if node else name


__all__ = ["collect_evidence", "graphable_nodes", "prime_learned_tables"]
