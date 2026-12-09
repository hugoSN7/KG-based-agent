"""Build a knowledge graph from device data the agent already fetched.

This module is the seam between the subject and the pipeline sitting next to it. It
writes the evidence into `data/network_configs/`, in the layout the parsers expect,
and drives `main.py` through its two stages: parse, kg.

**The one hard rule is that it never fetches anything itself.** The upstream pipeline
opened its own JSON-RPC session to every device in a `collect` stage; that stage is
not here. A second channel to the network would make the comparison meaningless — the
sequence of ANI reads would be decorative, and `tool_call_count` would understate the
work done. Everything in `data/network_configs/` came through the ANI, where every
call is counted.

Where the graph lands is the caller's decision (`run_pipeline`'s `destination`): the
pipeline writes there directly rather than being staged and copied.
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

#: The pipeline sits beside this module and keeps the layout it had as a separate
#: project — `main.py`, `src/`, `data/`, `export_csv/` at the same relative depth —
#: because its own path resolutions are anchored on it (`parents[2]` in
#: `parser/device_types.py` and `knowledge_graph_generation/kg_paths.py`).
KG_ROOT = Path(__file__).resolve().parent
KG_PYTHON = Path(sys.executable)
CONFIG_DIR = KG_ROOT / "data/network_configs"
INVENTORY = KG_ROOT / "data/machines.ani.json"

#: Where a build keeps a copy of the evidence it was compiled from, inside its own graph
#: directory. `CONFIG_DIR` is one shared staging area the next build overwrites.
EVIDENCE_SNAPSHOT_NAME = "network_state"

#: One build at a time through this copy of the pipeline. `CONFIG_DIR`, `INVENTORY`,
#: `export_csv/` and `data/knowledge_graph/` are fixed paths every build of this subject
#: writes and reads, and the node names they are keyed on repeat across labs. Two lanes
#: building the same subject at once overwrote each other's staging: a CSV the other build
#: had just cleared (a failed build, E14 and E15 once each), or a graph built from the
#: other lab's devices with no error at all. A file lock, so it holds across the lanes'
#: processes; each subject has its own pipeline copy and so its own lock.
BUILD_LOCK = KG_ROOT / ".build.lock"


@contextmanager
def staging_lock() -> Iterator[None]:
    """Hold this pipeline's staging directories for one build, waiting for any other."""
    with open(BUILD_LOCK, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)

#: `parse` validates `device_type` and nothing else; credentials and transport
#: fields belonged to the collector we deliberately do not have.
DEVICE_TYPE_BY_KIND = {
    "nokia_srlinux": "sr_linux",
    "arista_ceos": "switch_arista",
    "vyos": "firewall_vyos",
    "linux": "host_linux",
}

#: The ANI kinds that can become graph nodes at all.
GRAPHABLE_KINDS = frozenset(DEVICE_TYPE_BY_KIND)

#: Roles that make a Linux node part of the network rather than something attached to
#: it. `linux` is the kind of the shaped WAN edge of `sme01-qos` as well as of the dozen
#: desks and servers around it. The descriptor separates them — `wan1` is the only
#: Linux node in any lab carrying one of these.
FORWARDING_ROLES = frozenset({"wan_edge", "transit", "router", "gateway"})

#: Roles of the Linux servers the graph also describes: `web1` and `app1` in every lab,
#: `dns-int` and `dns-dmz` in `sme01-dns`. Ported from Hugo's containerlab2kg (96d959e and
#: 068aab2, 2026-09-16/17), where the inventory lists them with `forwarding: false`; here
#: the descriptor's roles say which nodes those are. Their addresses, routes, cable and
#: listening services are what the network is built to deliver. The desks (`client`,
#: `employee`, `guest`…), the attacker and `external1` — whose `server` role in `sme01-qos`
#: stands for a cloud service outside the lab, and which containerlab2kg's inventory leaves
#: out — stay out. Named precisely rather than as `server`, so that a role added to an
#: endpoint for a scenario cannot pull it in.
SERVER_ROLES = frozenset({"dmz_server", "application_server", "dns_resolver", "dns_authoritative"})


def _role_set(roles: Any) -> set[str]:
    return {str(role) for role in (roles or ())}


def is_graphable(kind: str | None, roles: Any = None) -> bool:
    """Whether a node of this kind, with these roles, can become a graph node.

    Roles only decide for `linux`; they are ignored for a switch or a firewall, which
    are network elements whatever else the descriptor says about them. A Linux node
    whose roles are unknown is refused rather than assumed to be a router or a server:
    the cost of guessing wrong is a desk silently in the graph, which is exactly the
    failure this check exists to prevent.
    """
    if kind not in GRAPHABLE_KINDS:
        return False
    if kind != "linux":
        return True
    return bool((FORWARDING_ROLES | SERVER_ROLES) & _role_set(roles))


def forwards(kind: str | None, roles: Any = None) -> bool:
    """Whether a graphable node routes between its interfaces.

    Switches and firewalls do. A Linux node does when the descriptor gives it a
    forwarding role (the WAN edge); a server does not, whatever the kernel's
    `ip_forward` says (containerlab turns it on everywhere). The answer travels in
    the evidence envelope as `forwarding`, which the software and routing-table
    parsers read first, so that a server is never stated as a router.
    """
    if kind != "linux":
        return True
    return bool(FORWARDING_ROLES & _role_set(roles))


#: How each platform's evidence is labelled, and which files carry it. `operational`
#: names the file holding the state datastore: only SR Linux has one, and for the other
#: two `device.content` must therefore fall through to `full_config.json` — which it
#: does exactly when that file is absent, so writing an empty one would break them.
_ENVELOPE_BY_DEVICE_TYPE = {
    "sr_linux":      {"type": "switch",   "vendor": "nokia_srl", "operational": True},
    # The `show ... | json` views are the state, the running configuration in JSON
    # the config (src/parser/arista_eos.py).
    "switch_arista": {"type": "switch",   "vendor": "arista",    "operational": True},
    "firewall_vyos": {"type": "firewall", "vendor": "vyos",      "operational": False},
    # `mgmt_interface` tells the interface parser which port carries the management
    # address instead of leaving it to guess from a naming convention.
    "host_linux":    {"type": "host",     "vendor": "linux",     "operational": False,
                      "mgmt_interface": "eth0"},
}


class KGBuildError(RuntimeError):
    """The pipeline could not turn the supplied evidence into a graph."""


def write_evidence(evidence: dict[str, dict[str, Any]], *, links: Sequence[dict[str, Any]] = (),
                   endpoints: Sequence[dict[str, Any]] = (), observed_at: str | None = None) -> list[str]:
    """Lay out fetched device data as the pipeline's parsers expect.

    `evidence` maps a node name to the record returned by
    `get_running_config(format="json")`: `{kind, host, state, running}`, plus the
    `roles` the descriptor gives the node and any platform-specific `documents`.

    baseV2 adds three facts the devices do not state, written into the inventory beside
    the machines, which is where they come from (`graph.declared_topology`):
    `links`, the lab's declared cables (`{"a": {"node", "interface"}, "b": {...}}`, each
    interface spelled as its device spells it), which the L1 stage writes as `:isWiredTo`;
    `endpoints`, the lab's nodes the graph does not otherwise describe (`{"name", "kind"}`),
    which it writes as devices only the inventory knows (`:factKind "inventory"`); and
    `observed_at`, the instant the devices were read (ISO 8601, UTC), the `:observedAt` of
    the ARP and MAC tables.
    """
    written: list[str] = []
    for name, record in sorted(evidence.items()):
        device_type = DEVICE_TYPE_BY_KIND.get(record.get("kind"))
        if device_type is None or not is_graphable(record.get("kind"), record.get("roles")):
            continue
        shape = _ENVELOPE_BY_DEVICE_TYPE[device_type]
        envelope = {
            "machine": name,
            "host": record.get("host") or name,
            "type": shape["type"],
            "protocol": "ani",
            "vendor": shape["vendor"],
        }
        if "mgmt_interface" in shape:
            envelope["mgmt_interface"] = shape["mgmt_interface"]
        if device_type == "host_linux":
            envelope["forwarding"] = forwards(record.get("kind"), record.get("roles"))
        destination = CONFIG_DIR / name
        destination.mkdir(parents=True, exist_ok=True)

        def write(filename: str, data: Any) -> None:
            (destination / filename).write_text(
                json.dumps({**envelope, "data": data}, indent=2, ensure_ascii=False)
            )

        # A stale file from a previous lab would be read as this node's own: the
        # directory is keyed on the node name, and node names repeat across labs.
        for stale in destination.glob("*.json"):
            stale.unlink()

        if shape["operational"]:
            write("operational_data.json", record.get("state") or {})
        # Without full_config.json the interface parser stops filtering on configured
        # names and pushes every chassis port into the graph.
        write("full_config.json", record.get("running") or {})
        for filename, document in (record.get("documents") or {}).items():
            write(str(filename), document)
        written.append(name)

    INVENTORY.write_text(json.dumps({
        "machines": [
            {
                "name": name,
                "host": evidence[name].get("host") or name,
                "type": _ENVELOPE_BY_DEVICE_TYPE[DEVICE_TYPE_BY_KIND[evidence[name]["kind"]]]["type"],
                "device_type": DEVICE_TYPE_BY_KIND[evidence[name]["kind"]],
                "vendor": _ENVELOPE_BY_DEVICE_TYPE[DEVICE_TYPE_BY_KIND[evidence[name]["kind"]]]["vendor"],
                # Read by the L1 stage: a `host_linux` machine sends no LLDP, so its
                # cable is derived from the neighbour that learnt its MAC address.
                "forwarding": forwards(evidence[name]["kind"], evidence[name].get("roles")),
                "enabled": True,
            }
            for name in written
        ],
        "read_at": observed_at,
        "links": [dict(link) for link in links],
        "endpoints": [dict(endpoint) for endpoint in endpoints if endpoint.get("name") not in written],
    }, indent=2))
    return written


def snapshot_evidence(destination: Path, nodes: Sequence[str]) -> dict[str, Any]:
    """Copy the device evidence this build was compiled from into the build's directory.

    `write_evidence` stages into one fixed `data/network_configs/`, because that is where
    the pipeline's parsers look. The next build overwrites it — so the graph of the
    network as found outlives the device state it was built from, and by the end of an
    episode that rebuilt each iteration, the only state left on disk describes the network
    after the repair. Copying it beside the graph is what keeps the faulty state faulty.

    Never fatal, and never raised: the graph is what the episode needs, and an evidence
    copy that could not be made is a diagnostic rather than a failed build.
    """
    target = destination / EVIDENCE_SNAPSHOT_NAME
    copied: list[str] = []
    try:
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        # Only what this build staged. `CONFIG_DIR` is shared across labs and keyed on
        # node name, and `write_evidence` clears stale files only in the directories it
        # writes — so a node from another lab can still have one, and copying the
        # directory whole would file it as this build's evidence. The pipeline ignores
        # those the same way, by parsing what the inventory names and nothing else.
        for name in nodes:
            source = CONFIG_DIR / name
            if not source.is_dir():
                continue
            shutil.copytree(source, target / name)
            copied.append(name)
        # The inventory names which machines the evidence covers and what each one is;
        # without it the copy is a directory of files nothing declares.
        shutil.copy2(INVENTORY, target / INVENTORY.name)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "path": str(target), "nodes": sorted(copied)}


#: Every stage of the pipeline, in order. The GraphDB `populate` stage of the graph
#: subjects this pipeline came from is gone: its callers read the Turtle themselves.
PIPELINE_STAGES = ("parse", "kg")


def run_pipeline(destination: Path, timeout_seconds: float = 600.0,
                 stages_to_run: Sequence[str] = PIPELINE_STAGES) -> dict[str, Any]:
    """Run parse -> kg over whatever `write_evidence` laid down, or some of it
    (`stages_to_run`).

    `destination` is where the `kg` stage writes the Turtle — the episode's own
    directory, so the graph is never staged and copied.
    It travels to the stages as KG_OUTPUT_DIR, because they are separate processes and
    that is the only channel they have; see `kg_paths.py`.

    The stages run as subprocesses of the current interpreter: they are scripts, not
    importable modules, and each one is meant to fail on its own without taking the
    others down. They no longer need a virtualenv of their own — `morph-kgc` is in
    the repository one.
    """
    # MACHINES_JSON: the stages read the inventory `write_evidence` wrote (the L1
    # stage needs it to know which machines are Linux endpoints), whatever the
    # ambient variable says.
    # Absolute: the stages run in KG_ROOT, where a relative path names another directory.
    # The web UI hands KG_full_context a relative --artifact-directory, and on 2026-11-17
    # its Turtle went under this package while the subject read an empty directory.
    environment = {**os.environ, "KG_OUTPUT_DIR": str(Path(destination).resolve()),
                   "MACHINES_JSON": str(INVENTORY)}
    stages: dict[str, float] = {}
    for stage in PIPELINE_STAGES:
        if stage not in stages_to_run:
            continue
        arguments = [str(KG_PYTHON), "main.py", "--only", stage, "--config", str(INVENTORY)]
        started = time.monotonic()
        completed = subprocess.run(
            arguments, cwd=KG_ROOT, capture_output=True, text=True,
            timeout=timeout_seconds, env=environment,
        )
        stages[stage] = round(time.monotonic() - started, 1)
        if completed.returncode != 0:
            tail = (completed.stdout + completed.stderr).strip()[-400:]
            raise KGBuildError(f"stage {stage} failed: {tail}")
    return stages
