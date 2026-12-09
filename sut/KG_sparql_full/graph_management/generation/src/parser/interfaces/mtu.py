"""The MTU of an interface, in the one form the KG accepts.

`:interfaceMtu` is an xsd:integer in [68, 65536] (shapes.ttl,
`shapes:InterfaceMtuShape`), and the layer of the interface carrying it is what
says WHICH MTU the value is: the port MTU on an L1Interface, the L2 MTU on an
L2Interface, the IP MTU on an L3Interface. Each parser decides the layer, since
only it knows which of its platform's leaves is which; this module only decides
what counts as a value, so that the platforms do not each pick their own.

Configuration, like the admin state: an interface left at its platform default
states no MTU, because the default is a fact of the platform, not of the
interface. That is why the parsers read the configuration and not the state —
SR Linux's state datastore reports 9232 / 1500 on every port, configured or not.

UNKNOWN is the absence of a value: the "N/A" that morph-kgc reads as a null
(`na_values`), so the interface carries no `:interfaceMtu` triple at all. EOS is
the live case of a 0 standing for "not configured" — OpenConfig `config/mtu`
reads "0" on every port left at its default — and that 0 must become an absent
triple, not a value the SHACL bound then rejects.
"""

UNKNOWN = "N/A"


def from_value(value):
    """MTU from whatever the platform reported, UNKNOWN if it reported none.

    A value that is not a positive integer is UNKNOWN rather than a guess. A
    positive one below the SHACL floor of 68 is passed through on purpose: no
    platform lets it be configured, so it is a parse error, and SHACL is where
    that is reported — dropping it here would hide the bug.
    """
    if value is None or isinstance(value, bool):
        return UNKNOWN
    if isinstance(value, dict):
        # A leaf boxed as {'@xmlns': …, '#text': …} by an XML-to-JSON conversion.
        value = value.get("#text")
    try:
        mtu = int(str(value).strip())
    except (TypeError, ValueError):
        return UNKNOWN
    return str(mtu) if mtu > 0 else UNKNOWN


def join(values):
    """The port MTUs of a LAG's members, aligned with the ','-joined `interface_L1`.

    Same contract as `admin_status.join`, for the same reason: the L1
    preprocessing splits `interface_L1` on ',' and gives each member its own node,
    so a single value for the whole bundle would be asserted on every member.
    """
    return ",".join(values) if values else UNKNOWN
