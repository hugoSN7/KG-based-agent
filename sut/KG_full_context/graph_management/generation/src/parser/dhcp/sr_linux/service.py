"""Listen addresses of an SR Linux DHCP server: it has none.

The SR Linux server is bound to a network-instance, not to addresses, so the
column has nothing to report and this module reports nothing rather than an
address the device never named.
"""


def parse(device):
    """Uniform entry point of the `dhcp` domain, module `service`."""
    return []
