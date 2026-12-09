"""The administrative state of an interface, in the one vocabulary the KG accepts.

`:interfaceAdminStatus` is closed by SHACL to "up" | "down" (shapes.ttl,
`shapes:InterfaceAdminStatusShape`). Every platform names that same fact
differently — SR Linux "enable"/"disable", OpenConfig an `enabled` boolean or an
"UP"/"DOWN" `admin-status`, VyOS the mere presence of a `disable` node — so the
translation lives here rather than three times over. Three parsers each picking
their own spelling would split one state into four values that no consumer joins,
and nothing before the SHACL run would notice.

This is the *administrative* state — a configured shutdown — not the link state.
An unplugged cable leaves an interface "up" here, which is what makes the value a
configuration fact (`:factKind "configuration"`) that two graphs of the same
network must agree on triple for triple.

UNKNOWN is not a third value of the vocabulary, it is the absence of one: it is
the "N/A" that morph-kgc reads as a null (`na_values`), so an interface whose
platform did not report an admin state carries no `:interfaceAdminStatus` at all
rather than a guessed one. Arista SVIs are the live case — cEOS returns neither
`enabled` nor `admin-status` on a `Vlan` interface.
"""

UP = "up"
DOWN = "down"
UNKNOWN = "N/A"

# Read off the wire, not invented here: "enable"/"disable" is SR Linux, "UP"/"DOWN"
# is the OpenConfig `admin-status` enum, "true"/"false" the same YANG `enabled` leaf
# once it has been through an XML-to-JSON conversion that keeps it a string.
_UP_TOKENS = frozenset({"true", "up", "enable", "enabled"})
_DOWN_TOKENS = frozenset({"false", "down", "disable", "disabled"})


def from_flag(value):
    """Admin state from whatever the platform reported, UNKNOWN if it reported nothing.

    An unrecognised token is UNKNOWN rather than a guess: RFC 2863 has a third
    administrative state (`testing`) that no vendor here emits today, and mapping
    it onto "down" would state something the device never said.
    """
    if value is None:
        return UNKNOWN
    if isinstance(value, bool):
        return UP if value else DOWN
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _UP_TOKENS:
            return UP
        if token in _DOWN_TOKENS:
            return DOWN
        return UNKNOWN
    return UNKNOWN


def join(states):
    """The admin states of a LAG's members, aligned with the ','-joined `interface_L1`.

    One value per member, in the same order and of the same length: the L1
    preprocessing splits `interface_L1` on ',' to emit one node per physical port
    (`generate_rml_L1.py`), so a single state for the whole LAG would be attached to
    every member — right for the first one, asserted without evidence for the rest.
    A LAG whose members disagree is not a corner case: shutting one member of a
    bundle is how a port is drained.
    """
    return ",".join(states) if states else UNKNOWN
