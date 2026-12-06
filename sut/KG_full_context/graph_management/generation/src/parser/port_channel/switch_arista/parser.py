"""Port-channels of an Arista EOS switch: each bundle and the ports its
`channel-group` lines put in it, read off the running configuration.

Columns: machine_name, port_channel, interfaces_membres
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def parse(device):
    """Uniform entry point of the `port_channel` domain (see src/parser/README.md)."""
    bundles = eos.bundles(eos.interfaces(device))
    return [{"machine_name": device.name, "port_channel": bundle,
             "interfaces_membres": ",".join(members)}
            for bundle, members in sorted(bundles.items(), key=lambda item: eos.natural(item[0]))]
