"""The manifest that says a graph directory is complete.

`write_manifest` records the Turtle files of a build beside them; `read_manifest` reads it
back. `scripts/build_graph_from_snapshots.py` writes one beside every graph it builds.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_NAME = "manifest.json"


def write_manifest(directory: Path, metadata: dict[str, Any]) -> dict[str, Any]:
    """Record what landed in `directory`, beside the graph itself.

    Written last, and only on success: a directory holding Turtle but no manifest is a
    build that died partway, which `read_manifest` reports as no graph at all.
    """
    ttl_files = sorted(directory.glob("*.ttl"))
    if not ttl_files:
        raise FileNotFoundError(f"no TTL to record in {directory}")

    files = []
    for ttl in ttl_files:
        payload = ttl.read_bytes()
        files.append({
            "name": ttl.name,
            "bytes": len(payload),
            # A diff starts by asking whether anything moved at all. Cheap here, and it
            # does not require parsing RDF to answer.
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    manifest = {
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        **metadata,
    }
    (directory / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    return {"path": str(directory), "files": [f["name"] for f in files], "manifest": manifest}


def read_manifest(directory: Path) -> dict[str, Any] | None:
    """The manifest of a graph, or None if there is no complete one there."""
    path = directory / MANIFEST_NAME
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None
