"""OS family, vendor, version, processes and services of an Arista EOS switch.

Read off the `version` view (`show version`): `mfgName` is the vendor, `version`
the EOS release. Forwarding is read off the configuration: EOS bridges always, and
routes only under `ip routing` -- the campus switches carry `no ip routing`, and
stating :ipForwarding true there would claim a path round the firewall.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def parse_eos_software(device):
    version = eos.view(device, "version")
    release = str(version.get("version") or "").split()
    processes = ["ForwardingL2"]
    return {
        "os_family":  "EOS",
        "os_vendor":  str(version.get("mfgName") or "N/A").strip() or "N/A",
        "os_version": release[0] if release else "N/A",
        "processes":  processes,
        "services":   [],
        # `ip routing` is a top-level line of its own; `no ip routing` is another key.
        "ip_forwarding": "ip routing" in eos.running(device),
    }


def parse(device):
    """Uniform entry point of the `software` domain (see src/parser/README.md)."""
    return parse_eos_software(device)
