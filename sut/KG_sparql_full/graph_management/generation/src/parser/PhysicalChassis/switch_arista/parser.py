"""Physical chassis of an Arista EOS switch: the `modelName` of `show version`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def parse(device):
    """Uniform entry point of the `PhysicalChassis` domain (see src/parser/README.md).

    Returns one row, or None when the device carries no chassis information.
    """
    model = str(eos.view(device, "version").get("modelName") or "").strip()
    return {"machine": device.name, "chassis": model} if model else None
