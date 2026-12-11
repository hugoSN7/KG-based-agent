"""The devices read afresh just before an apply compiles: the live evidence the compiler judges each seat on.

Ported from ibn-agentic-ai-eval (`graph_management/agent_tools/apply_evidence.py`). The read is one
`get_running_config(format=json)` of every device the graph covers, made by the subject on its own behalf
(`read_on_own_behalf`, a row of `ani_operations` with `source: apply_evidence_refresh`, which the report shows inside
the apply that made it). Strict: a device missing, repeated, of another platform than expected or without its
structured running configuration refuses the apply rather than letting it compile against what the graph was
built from.
"""
from __future__ import annotations

from typing import Any, Mapping

from sut.common.langchain.own_reads import read_on_own_behalf

#: What the record names as the origin of the read: the model never selects it.
APPLY_EVIDENCE_SOURCE = "apply_evidence_refresh"


class ApplyEvidenceRefreshError(RuntimeError):
    """The fresh read cannot stand for every device the graph covers, exactly once."""


def refresh_apply_evidence(adapter: Any, nodes: list[str],
                           expected_kinds: Mapping[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """One fresh structured record per device of `nodes`: `{kind, host, roles, running, state, documents}`.

    `expected_kinds` (device -> platform), when given, is checked against each record's `kind`.
    """
    requested = sorted(nodes)
    if not requested:
        raise ApplyEvidenceRefreshError("the graph covers no device to read")
    if any(not isinstance(name, str) or not name for name in requested) or len(requested) != len(set(requested)):
        raise ApplyEvidenceRefreshError("the devices the graph covers are not distinct names")
    result = read_on_own_behalf(adapter, "get_running_config", {"nodes": requested, "format": "json"},
                                APPLY_EVIDENCE_SOURCE)
    if not isinstance(result, dict):
        raise ApplyEvidenceRefreshError("get_running_config returned a non-object response")
    if result.get("ok") is not True:
        raise ApplyEvidenceRefreshError(f"get_running_config failed: {result.get('error') or 'unknown error'}")
    if result.get("format") not in (None, "json"):
        raise ApplyEvidenceRefreshError("get_running_config returned another format than JSON")
    records = result.get("nodes")
    if not isinstance(records, list):
        raise ApplyEvidenceRefreshError("get_running_config returned no structured node list")
    expected = set(requested)
    fresh: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ApplyEvidenceRefreshError(f"get_running_config node record {index} is not an object")
        name = record.get("name")
        if not isinstance(name, str) or name not in expected:
            raise ApplyEvidenceRefreshError(f"get_running_config returned unexpected node {name!r}")
        if name in fresh:
            raise ApplyEvidenceRefreshError(f"get_running_config returned {name!r} twice")
        kind = record.get("kind")
        if not isinstance(kind, str) or not kind:
            raise ApplyEvidenceRefreshError(f"get_running_config returned no platform kind for {name!r}")
        wanted = (expected_kinds or {}).get(name)
        if wanted and kind != wanted:
            raise ApplyEvidenceRefreshError(
                f"get_running_config returned kind {kind!r} for {name!r}, where {wanted!r} was expected")
        if record.get("ok") is not True:
            raise ApplyEvidenceRefreshError(
                f"get_running_config failed for {name!r}: {record.get('error') or 'no structured state returned'}")
        running = record.get("running")
        if not isinstance(running, dict):
            raise ApplyEvidenceRefreshError(f"get_running_config returned no running configuration for {name!r}")
        state, documents = record.get("state") or {}, record.get("documents") or {}
        if not isinstance(state, dict) or not isinstance(documents, dict):
            raise ApplyEvidenceRefreshError(f"get_running_config returned invalid state or documents for {name!r}")
        fresh[name] = {"kind": kind, "host": record.get("host"), "roles": list(record.get("roles") or []),
                       "state": state, "running": running, "documents": documents}
    missing = sorted(expected - set(fresh))
    if missing:
        raise ApplyEvidenceRefreshError(f"get_running_config omitted {', '.join(missing)}")
    return fresh


__all__ = ["APPLY_EVIDENCE_SOURCE", "ApplyEvidenceRefreshError", "refresh_apply_evidence"]
