#!/usr/bin/env python3
"""
Generates the clean CSVs and the RML mapping for the L4 layer (FirewallRule, NATRule, SecurityZone).

Sources:
  - export_csv/nat/nat_rules.csv                  (firewall NAT rules)
  - export_csv/security/fw_policies.csv           (every rule of every ruleset)
  - export_csv/security/fw_address_objects.csv    (address-groups + literals)
  - export_csv/security/fw_network_objects.csv    (network-groups)
  - export_csv/security/fw_hooks.csv              (base-chain / ACL hooks)
  - export_csv/os/os_devices.csv                  (device → IRI mapping)
  - export_csv/interfaces/l{2,3}interface_clean.csv (where a hook attaches)

Produced CSVs (export_csv/L4/):
  - zones_clean.csv     : deduplicated SecurityZone instances
  - nat_clean.csv       : NATRule instances (matchers as AddressObject keys)
  - nat_out_iface_clean.csv / nat_in_iface_clean.csv : the interface a NAT rule
                          keys on, one table per direction
  - fw_clean.csv        : FirewallRule instances (one per policy). No zone column:
                          the pair belongs to the ruleset's application, and travels
                          through fw_zonepair_clean.csv into :ZonePairPolicy
  - fw_ports_clean.csv  : (policy × port/flow) rows feeding the multi-valued
                          :fwDestinationPort link and :fw_flow attribute of a
                          FirewallRule
  - fw_addr_clean.csv   : AddressObject nodes (name + concrete prefix + SubKind)
  - fw_addr_subnet_clean.csv     : AddressObject → parent Subnet (parthood)
  - fw_netgroup_subnet_clean.csv : NetworkGroup → denoted Subnet (coextension)
  - fw_hook_clean.csv       : HookPolicy instances, with the attachment point
                              already resolved to an IRI local name
  - fw_hook_order_clean.csv : the hooks that state a rank, and only those
  - fw_hook_table_clean.csv : the hooks that sit in a named table, and only those
  - fw_state_clean.csv      : the rules that match on a connection state, one row
                              per (rule, state)

Created nodes:
  - SecurityZone  : SecurityZone_{device_san}_{zone_san}
  - NATRule       : NATRule_{device_san}_{rule_name_san}
  - NATAction     : NATAction_{action_san}  (global IRI, shared across rules)
  - FirewallRule  : FirewallRule_{device_san}_{ruleset_san}_{order}
  - AddressObject : AddressObject_any (global) | AddressObject_{device_san}_{name_san}
                    typed with its gUFO SubKind (:AddressGroup / :NetworkGroup)
  - HookPolicy    : HookPolicy_{device_san}_{hook_san}

Links:
  - NATRule      → natOutboundInterface → L3Interface (source NAT; the zone is
                                          derivable via :interfacePartOfZone)
  - NATRule      → natInboundInterface  → L3Interface (destination NAT)
  - NATRule      → natSourceAddress      → AddressObject
  - NATRule      → natDestinationAddress → AddressObject ('any' → AddressObject_any)
  - NATRule      → hasNATAction       → NATAction
  - FirewallRule → fwDestinationPort → PortObject, and → fw_flow → literal
                   (multi-valued: one couple per
                                        matched application)
  - FirewallRule → fwSourceAddress / fwDestinationAddress → AddressObject
  - AddressObject → addr_prefix       → literal (concrete ip-prefix)
  - AddressObject → addrBelongsToSubnet → Subnet (parent subnet from L3, if any)
  - NetworkGroup  → addrDenotesSubnet   → Subnet (the subnet the group denotes)
  - HookPolicy   → policyUsesRuleset  → FirewallRuleset
  - HookPolicy   → policyAppliesAt    → Device (a VyOS base chain is
                   device-wide) | L2Interface / L3Interface (an SR Linux ACL
                   binding). One predicate, two kinds of target: which one it is
                   is decided in the clean step, not by the mapping — see
                   build_attachment_index().
"""

import csv
import ipaddress
import re
from pathlib import Path

from csv_inputs import read_export

# ── Paths ───────────────────────────────────────────────────────────────────

ROOT           = Path(__file__).resolve().parents[2]
OS_CLEAN_CSV   = ROOT / "export_csv/os/os_devices.csv"
NAT_CSV        = ROOT / "export_csv/nat/nat_rules.csv"
FW_CSV         = ROOT / "export_csv/security/fw_policies.csv"
FW_ADDR_CSV    = ROOT / "export_csv/security/fw_address_objects.csv"
FW_NET_CSV     = ROOT / "export_csv/security/fw_network_objects.csv"
FW_RULESETS_CSV = ROOT / "export_csv/security/fw_rulesets.csv"
FW_RULESET_APPS_CSV = ROOT / "export_csv/security/fw_ruleset_applications.csv"
FW_HOOKS_CSV   = ROOT / "export_csv/security/fw_hooks.csv"
SUBNET_CSV     = ROOT / "export_csv/interfaces/subnet_clean.csv"
# Written by L2 and L3, which both run before this layer (generate_rml_all).
# They are what turns an interface *name* into the IRI of the interface node,
# and which of the two answers decides whether the hook attaches at layer 2 or 3.
L2IFACE_CLEAN_CSV = ROOT / "export_csv/interfaces/l2interface_clean.csv"
L3IFACE_CLEAN_CSV = ROOT / "export_csv/interfaces/l3interface_clean.csv"
L4_DIR         = ROOT / "export_csv/L4"

ZONES_CLEAN    = L4_DIR / "zones_clean.csv"
NAT_CLEAN      = L4_DIR / "nat_clean.csv"
NAT_OUT_IFACE_CLEAN = L4_DIR / "nat_out_iface_clean.csv"
NAT_IN_IFACE_CLEAN  = L4_DIR / "nat_in_iface_clean.csv"
NAT_ORIG_PORT_CLEAN = L4_DIR / "nat_orig_port_clean.csv"
NAT_XLAT_PORT_CLEAN = L4_DIR / "nat_xlat_port_clean.csv"
PORT_CLEAN          = L4_DIR / "port_clean.csv"

# The port matcher meaning "every port", mirroring the global AddressObject_any.
ANY_PORT = "any"
PORT_RANGE_ANY = "0-65535"


def ruleset_native_key(name: str, kind: str = "named") -> str:
    """Stable RDF key without collapsing named and built-in-chain namespaces."""
    name_san = sanitize(name)
    return f"BaseChain_{name_san}" if kind == "base-chain" else name_san


def hook_ruleset_native_key(*, hook_name: str, ruleset_name: str,
                            attach_kind: str, order: str) -> str:
    is_base_chain = (
        attach_kind == "device" and not order and hook_name == ruleset_name)
    return ruleset_native_key(
        ruleset_name, "base-chain" if is_base_chain else "named")


def _or_any(value):
    """`any` for a matcher the device leaves unset.

    The parsers write "N/A" for an absent value, which is a truthy string — so
    this cannot be a plain `or`. And "N/A" is exactly what must not reach the
    graph here: morph-kgc drops it, leaving no triple, and a rule that matches
    every protocol would then look like one whose protocol was never read.
    """
    value = (value or "").strip()
    return value if value and value.upper() != "N/A" else ANY_PORT
FW_CLEAN       = L4_DIR / "fw_clean.csv"
FW_PORTS_CLEAN = L4_DIR / "fw_ports_clean.csv"
FW_ADDR_CLEAN  = L4_DIR / "fw_addr_clean.csv"
FW_RULESET_CLEAN = L4_DIR / "fw_ruleset_clean.csv"
FW_ZONEPAIR_CLEAN = L4_DIR / "fw_zonepair_clean.csv"
FW_HOOK_CLEAN     = L4_DIR / "fw_hook_clean.csv"
FW_HOOK_ORDER_CLEAN = L4_DIR / "fw_hook_order_clean.csv"
FW_HOOK_TABLE_CLEAN = L4_DIR / "fw_hook_table_clean.csv"
FW_STATE_CLEAN = L4_DIR / "fw_state_clean.csv"
FW_ADDR_SUBNET_CLEAN = L4_DIR / "fw_addr_subnet_clean.csv"
FW_NETGRP_SUBNET_CLEAN = L4_DIR / "fw_netgroup_subnet_clean.csv"

RML_FILE = Path(__file__).parent / "rml/mappings_L4.ttl"

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"


# ── Helpers ───────────────────────────────────────────────────────────────────

def sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name)


ANY_PREFIX = "0.0.0.0/0"


def _is_ip_literal(value: str) -> bool:
    """True if the value is an address or prefix rather than an object name."""
    try:
        ipaddress.ip_network(value, strict=False)
        return True
    except ValueError:
        return False


# ── Address objects ─────────────────────────────────────────────────────────

def _read_object_csv(path: Path) -> dict[tuple[str, str], str]:
    """(device, object_name) → concrete ip-prefix, from a parser export."""
    book: dict[tuple[str, str], str] = {}
    if not path.exists():
        return book
    for row in read_export(path):
        book[(row["firewall_name"].strip(), row["name"].strip())] = row["ip_prefix"].strip()
    return book


def build_address_book() -> dict[tuple[str, str], str]:
    """VyOS address-groups and literal addresses (fw_policies.py export)."""
    return _read_object_csv(FW_ADDR_CSV)


def build_network_book() -> dict[tuple[str, str], str]:
    """VyOS network-groups (fw_rulesets.py export) — the user groups."""
    return _read_object_csv(FW_NET_CSV)


def build_attachment_index() -> dict[tuple[str, str], str]:
    """(device, interface name) → the IRI local name of that interface node.

    A :HookPolicy attaches either at a device or at an interface, and
    :policyAppliesAt deliberately carries no rdfs:range because the two are
    disjoint Kinds — the T-Box comment says so, and HookPolicyAttachmentShape
    states the acceptable types instead. A mapping cannot branch on a column, so
    the choice is made here and the clean CSV carries one resolved `attach_key`;
    the same trick <#AddressObject> already plays with `class_name`.

    L3 wins over L2 when a name is both, which is the normal case for an SR Linux
    subinterface: `acl interface ethernet-1/1.0` names the routed subinterface,
    and binding a filter there filters routed traffic. A bridged subinterface
    appears in the L2 table only and resolves to :L2Interface, which the shape
    accepts just as well.
    """
    index: dict[tuple[str, str], str] = {}
    for path, name_col, san_col, prefix in (
        (L2IFACE_CLEAN_CSV, "interface_l2", "iface_l2_san", "L2Interface"),
        (L3IFACE_CLEAN_CSV, "interface_l3", "iface_l3_san", "L3Interface"),
    ):
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                key = (row["device"].strip(), row[name_col].strip())
                index[key] = f"{prefix}_{row['device_san'].strip()}_{row[san_col].strip()}"
    return index


def build_subnet_list() -> list[tuple[ipaddress._BaseNetwork, str]]:
    """Known subnets (network, subnet_san) from the L3 layer, for containment."""
    subnets: list[tuple[ipaddress._BaseNetwork, str]] = []
    seen: set[str] = set()
    if not SUBNET_CSV.exists():
        return subnets
    with open(SUBNET_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            san = row["subnet_san"].strip()
            if san in seen:
                continue
            try:
                net = ipaddress.ip_network(row["subnet"].strip(), strict=False)
            except ValueError:
                continue
            seen.add(san)
            subnets.append((net, san))
    return subnets


def parent_subnet_san(prefix: str, subnets: list) -> str:
    """subnet_san of the most specific known subnet containing `prefix`, else 'N/A'."""
    if not prefix or prefix in ("N/A", ANY_PREFIX):
        return "N/A"
    try:
        net = ipaddress.ip_network(prefix, strict=False)
    except ValueError:
        return "N/A"
    best_san, best_len = "N/A", -1
    for sn, san in subnets:
        if net.version == sn.version and net.subnet_of(sn) and sn.prefixlen > best_len:
            best_san, best_len = san, sn.prefixlen
    return best_san


def resolve_address(value: str, device: str, device_san: str,
                    book: dict, network_book: dict, subnets: list) -> dict:
    """
    Resolves a firewall src/dst address value into an AddressObject descriptor:
      addr_key   : IRI local name, starting with the most specific class
                   (baseV2's naming rule) — 'AddressObject_any' (global) or
                   '{class_name}_{device_san}_{name_san}'
      name       : rdfs:label
      prefix     : concrete ip-prefix ('0.0.0.0/0' for any, 'N/A' if unresolved)
      subnet_san : the related Subnet (from L3), 'N/A' when none
      class_name : gUFO SubKind — 'NetworkGroup' | 'AddressGroup' | 'AddressObject'

    class_name drives which subnet relation the caller emits: a NetworkGroup is
    coextensive with its subnet (:addrDenotesSubnet), whereas an AddressGroup
    holds host addresses that are parts of one (:addrBelongsToSubnet).
    """
    value = (value or "").strip()
    if value.lower() == "any" or value in ("", "N/A"):
        return {"addr_key": "AddressObject_any", "name": "any", "prefix": ANY_PREFIX,
                "subnet_san": "N/A", "class_name": "AddressObject"}

    prefix = network_book.get((device, value))
    if prefix is not None:
        class_name = "NetworkGroup"
    else:
        prefix = book.get((device, value))
        if prefix is None:
            # No declared group of that name: an address written inline in the
            # rule, which is how NAT states its matchers. It names itself, the
            # same convention parse_address_objects() uses for the literals it
            # collects from firewall rules.
            prefix = value if _is_ip_literal(value) else "N/A"
        # fw_address_objects.csv mixes declared address-groups and the literal
        # addresses used in rules; parse_address_objects() names a literal after
        # itself (objs.setdefault(name, name)), so a name differing from its
        # prefix is a declared group.
        class_name = "AddressGroup" if prefix not in ("N/A", value) else "AddressObject"

    return {
        "addr_key":   f"{class_name}_{device_san}_{sanitize(value)}",
        "name":       value,
        "prefix":     prefix,
        "subnet_san": parent_subnet_san(prefix, subnets),
        "class_name": class_name,
    }


# ── OS reading ────────────────────────────────────────────────────────────────

def build_device_os_map() -> dict[str, dict]:
    device_os = {}
    with open(OS_CLEAN_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            device_os[row["device"]] = {
                "os_san":     row["os_san"],
                "device_san": row["device_san"],
            }
    return device_os


# ── Building the clean CSVs ──────────────────────────────────────────────

def build_l4_clean(device_os: dict[str, dict]) -> tuple[int, int, int]:
    """
    Builds all the L4 CSVs from the NAT and FW sources.
    Returns (nb_nat_rules, nb_fw_rules, nb_hooks).
    """
    zones_seen: set[tuple[str, str]] = set()
    zones_rows:   list[dict] = []
    nat_rows:     list[dict] = []
    nat_out_iface_rows: list[dict] = []
    nat_in_iface_rows:  list[dict] = []
    nat_orig_port_rows: list[dict] = []
    nat_xlat_port_rows: list[dict] = []
    # :Port individuals are global: port 80 is port 80 whatever rule names it,
    # same as :Priority in the QoS layer. Collected across every rule, deduped.
    ports: set[str] = set()
    fw_rows:      list[dict] = []
    fw_port_rows: list[dict] = []
    fw_state_rows: list[dict] = []
    fw_addr_rows: list[dict] = []
    fw_seen:      set[tuple[str, str, str, str]] = set()
    fw_port_seen: set[tuple[str, str, str, str, str, str]] = set()
    fw_addr_seen: set[str] = set()

    address_book = build_address_book()
    network_book = build_network_book()
    subnets      = build_subnet_list()

    def add_address(value: str, device: str, device_san: str) -> str:
        """Resolves an address value, records the AddressObject node, returns its key.

        A group of several members (campus_large's CORP: 10.0.0.0/24 and
        10.0.10.0/24) comes back with its prefixes joined by commas. Each member
        becomes a row of its own, with its own subnet, so the node carries one
        :addr_prefix per member: a joined literal is no prefix a consumer reads.
        """
        desc = resolve_address(value, device, device_san, address_book,
                               network_book, subnets)
        if desc["addr_key"] not in fw_addr_seen:
            fw_addr_seen.add(desc["addr_key"])
            for prefix in desc["prefix"].split(","):
                prefix = prefix.strip()
                fw_addr_rows.append({**desc, "prefix": prefix,
                                     "subnet_san": parent_subnet_san(prefix, subnets)})
        return desc["addr_key"]

    def add_zone(device_san: str, zone_name: str) -> str:
        zone_san = sanitize(zone_name)
        key = (device_san, zone_san)
        if key not in zones_seen:
            zones_seen.add(key)
            zones_rows.append({
                "device_san": device_san,
                "zone_name":  zone_name,
                "zone_san":   zone_san,
            })
        return zone_san

    # ── NAT rules ─────────────────────────────────────────────────────────────
    # nat_rules.csv still names its interface columns from_zone/to_zone for
    # pipeline compatibility, but nat_parser.py documents what they actually
    # hold: the inbound interface (destination NAT) and the outbound one
    # (source NAT). VyOS scopes a NAT rule by interface and knows no zone here,
    # so they feed :natInboundInterface / :natOutboundInterface; the zone stays
    # derivable through :interfacePartOfZone instead of being asserted. The
    # matchers feed :natSourceAddress / :natDestinationAddress — an AddressObject
    # like the firewall rules use, since a matcher such as 10.0.0.0/8 spans every
    # LAN subnet and is the network of no interface.
    for row in read_export(NAT_CSV):
        device = row["firewall_name"].strip()
        if device not in device_os:
            continue
        info       = device_os[device]
        device_san = info["device_san"]
        rule_name  = row["rule_name"].strip()
        rn_san     = sanitize(rule_name)
        in_iface   = row["from_zone"].strip()
        out_iface  = row["to_zone"].strip()
        action     = row["action"].strip()

        nat_rows.append({
            "device":        device,
            "device_san":    device_san,
            "rule_name":     rule_name,
            "rule_name_san": rn_san,
            "rule_set":      row["rule_set"].strip(),
            "nat_type":      row["nat_type"].strip(),
            "src_addr_key":  add_address(row["src_address"], device, device_san),
            "dst_addr_key":  add_address(row["dst_address"], device, device_san),
            "action":        action,
            "action_san":    sanitize(action),
            # A rule naming no protocol matches every protocol, and the graph
            # says so rather than staying silent: an omitted triple would read
            # the same as one the parser failed to extract.
            "protocol":      _or_any(row.get("protocol")),
        })

        # One side table per direction: rr:predicate is a constant in R2RML,
        # and a rule states only the interface of its own direction.
        if out_iface and out_iface != "N/A":
            nat_out_iface_rows.append({
                "device_san": device_san, "rule_name_san": rn_san,
                "iface_san": sanitize(out_iface),
            })
        if in_iface and in_iface != "N/A":
            nat_in_iface_rows.append({
                "device_san": device_san, "rule_name_san": rn_san,
                "iface_san": sanitize(in_iface),
            })

        # One table per predicate, for the same reason as the interfaces above:
        # rr:predicate is a constant in R2RML. A rule matching several ports
        # emits one row per port — :natOriginalPort is many-valued.
        #
        # The two sides are NOT symmetric on absence, and conflating them would
        # be wrong:
        #   - no port on the MATCH side  -> the rule matches every port. That is
        #     a fact, and it gets Port_any so that it cannot be mistaken for a
        #     port the parser failed to read.
        #   - no port on the TRANSLATION side -> the rule rewrites no port at
        #     all. Nothing happens, so nothing is asserted; Port_any there would
        #     claim it translates to every port, which no NAT rule does.
        for column, rows, default in (("original_port", nat_orig_port_rows, ANY_PORT),
                                      ("translated_port", nat_xlat_port_rows, None)):
            value = row.get(column, "N/A").strip()
            if not value or value == "N/A":
                if default:
                    ports.add(default)
                    rows.append({"device_san": device_san, "rule_name_san": rn_san,
                                 "port": default})
                continue
            for port in value.split(","):
                port = port.strip()
                if not port.isdigit():
                    continue  # a named service or a range is not a port number
                ports.add(port)
                rows.append({"device_san": device_san, "rule_name_san": rn_san,
                             "port": port})

    # ── Firewall rules ────────────────────────────────────────────────────────
    # One table, every rule of every ruleset. It used to be two, the second
    # holding the intra-zone rules, back when the parser reached a rule through
    # the zone that applied its ruleset — a rule of a ruleset no zone named was
    # then reachable by neither.
    for row in read_export(FW_CSV):
        device = row["firewall_name"].strip()
        if device not in device_os:
            continue
        info        = device_os[device]
        device_san  = info["device_san"]
        policy_name = row["policy_name"].strip()
        ruleset     = row["ruleset_name"].strip()
        order       = row["order"].strip()
        # A rule written straight into a base chain belongs to the chain's
        # ruleset, whose key is in the base-chain namespace: `forward filter rule
        # 10` and `name forward-filter rule 10` are two native rules.
        ruleset_key = ruleset_native_key(
            ruleset, (row.get("ruleset_kind") or "named").strip() or "named")

        # The rule is identified by its ruleset and its rank — what the device
        # configures — not by the zone pair that happens to reach it. A ruleset
        # serving two pairs used to yield two nodes for one configured rule, and
        # one serving none yielded no node at all.
        rule_key   = f"{ruleset_key}_{sanitize(order)}"
        pn_san     = sanitize(policy_name)
        port = row["port"].strip()
        flow = row["flow"].strip()

        # ── FirewallRule node: one per policy (deduplicated) ──────────
        fw_key = (device_san, rule_key)
        if fw_key not in fw_seen:
            fw_seen.add(fw_key)
            # The connection states the rule matches on. Read inside the dedup
            # block because a state belongs to the rule, not to the port: a rule
            # naming three ports is three rows here and one rule on the device.
            #
            # Its own table for two reasons at once, where :hookOrder had one --
            # the property is optional AND multi-valued ('established,related' is
            # one condition in two values). A column could carry neither.
            for state in row.get("state", "").split(","):
                state = state.strip().lower()
                if state:
                    fw_state_rows.append({
                        "device_san": device_san,
                        "rule_key":   rule_key,
                        "state":      state,
                    })
            src_key = add_address(row["source_address"], device, device_san)
            dst_key = add_address(row["destination_address"], device, device_san)
            fw_rows.append({
                "device":          device,
                "device_san":      device_san,
                "rule_key":        rule_key,
                "policy_name":     policy_name,
                "policy_name_san": pn_san,
                "order":           order,
                "action":          row["action"].strip(),
                "src_addr_key":    src_key,
                "dst_addr_key":    dst_key,
                "ruleset_san":     ruleset_key,
            })

        # ── port/flow side table: multi-valued port link + :fw_flow ───
        # `port_key` is the same matcher the NAT rules use: the number when the
        # rule names one, PortObject_any when it does not. `port` keeps the raw
        # value read off the device: it no longer reaches the graph, but it is
        # what makes two rows of the same rule distinguishable when a rule names
        # several ports, and it is what a diff against the CSV is read from.
        port_key = port if port.isdigit() else ANY_PORT
        ports.add(port_key)
        fp_key = (device_san, rule_key, port, flow)
        if fp_key not in fw_port_seen:
            fw_port_seen.add(fp_key)
            fw_port_rows.append({
                "device_san": device_san,
                "rule_key":   rule_key,
                "port":       port,
                "port_key":   port_key,
                "flow":       flow,
            })

    # ── Rulesets and their application points ─────────────────────────────────
    # A ruleset is a node in its own right: its default-action is what happens to
    # traffic matching none of its rules, and for LOCAL-OUT / TRUST-TRANSIT it is
    # the whole content — those have no rule at all and are invisible to any
    # rule-centred model. Zone pairs are reified (ZonePairPolicy) because one
    # ruleset serves several: LOCAL-OUT applies from local to mgmt, trust and
    # untrust, and two unpaired zone sets would license pairs never configured.
    ruleset_rows:  list[dict] = []
    zonepair_rows: list[dict] = []

    if FW_RULESETS_CSV.exists():
        for row in read_export(FW_RULESETS_CSV):
            device = row["firewall_name"].strip()
            if device not in device_os:
                continue
            ruleset_name = row["ruleset_name"].strip()
            ruleset_kind = row.get("ruleset_kind", "named").strip() or "named"
            ruleset_key = ruleset_native_key(ruleset_name, ruleset_kind)
            ruleset_rows.append({
                "device":         device,
                "device_san":     device_os[device]["device_san"],
                "ruleset_name":   ruleset_name,
                "ruleset_kind":   ruleset_kind,
                "ruleset_key":    ruleset_key,
                "default_action": row["default_action"].strip(),
            })

    if FW_RULESET_APPS_CSV.exists():
        for row in read_export(FW_RULESET_APPS_CSV):
            device = row["firewall_name"].strip()
            if device not in device_os:
                continue
            device_san = device_os[device]["device_san"]
            from_zone  = row["from_zone"].strip()
            to_zone    = row["to_zone"].strip()
            zonepair_rows.append({
                "device_san":    device_san,
                "from_zone_san": add_zone(device_san, from_zone),
                "to_zone_san":   add_zone(device_san, to_zone),
                "ruleset_san":   sanitize(row["ruleset_name"].strip()),
            })

    # ── Hooks: the chain form of a ruleset application ────────────────────────
    # The other half of :RulesetApplication. A zone pair says which pair of zones
    # a ruleset governs; a hook says which traversal point consults it, which is
    # what the device actually renders — and what a platform with no zone model
    # at all (SR Linux) is left with. Both feed :policyUsesRuleset, so one query
    # on the Kind finds every application of a ruleset; that is the question that
    # orders a safe deletion, since a device refuses to drop a ruleset something
    # still names.
    hook_rows:       list[dict] = []
    hook_order_rows: list[dict] = []
    hook_table_rows: list[dict] = []
    undeclared_rulesets: set[tuple[str, str]] = set()

    declared_rulesets = {(r["device"], r["ruleset_name"]) for r in ruleset_rows}
    attachment_index = build_attachment_index()

    for row in read_export(FW_HOOKS_CSV):
        device = row["firewall_name"].strip()
        if device not in device_os:
            continue
        device_san   = device_os[device]["device_san"]
        hook_name    = row["hook_name"].strip()
        ruleset_name = row["ruleset_name"].strip()
        attach_kind  = row["attach_kind"].strip()
        attach_name  = row["attach_name"].strip()

        # A device-wide chain attaches at the device, the :Device the
        # L2/L3 layers type under this IRI; an ACL binding at the interface it is
        # bound to. An interface the L2/L3 layers never saw resolves to nothing,
        # and the row is dropped rather than pointed at an IRI no TriplesMap
        # types — the same call nat_dst_clean.csv makes.
        if attach_kind == "device":
            attach_key = f"Device_{device_san}"
        else:
            attach_key = attachment_index.get((device, attach_name))
            if attach_key is None:
                print(f"    ⚠️  {device}: hook {hook_name} attaches at "
                      f"{attach_name!r}, which no interface row declares — skipped.")
                continue

        if (device, ruleset_name) not in declared_rulesets:
            undeclared_rulesets.add((device, ruleset_name))

        hook_san = sanitize(hook_name)
        order = row["hook_order"].strip()
        hook_rows.append({
            "device":      device,
            "device_san":  device_san,
            "hook_name":   hook_name,
            "hook_san":    hook_san,
            "chain":       row["chain"].strip(),
            "ruleset_key": hook_ruleset_native_key(
                hook_name=hook_name, ruleset_name=ruleset_name,
                attach_kind=attach_kind, order=order),
            "attach_key":  attach_key,
        })

        # :hookOrder is optional by design — SR Linux binds one filter per
        # interface and direction, so it has no rank to state. Its own table
        # rather than an empty column, so that "no rank" stays an absent triple
        # instead of an empty literal.
        if order:
            hook_order_rows.append({
                "device_san": device_san,
                "hook_san":   hook_san,
                "hook_order": order,
            })

        # The classification space the hook sits in, one level below the chain:
        # the netfilter table on VyOS ('filter', 'raw'), the ACL type on SR Linux
        # ('ipv4', 'mac'). Parsed by both platforms since the domain existed and
        # dropped right here, so the only place it reached the graph was inside
        # the hook's own name -- and a name is not a format. Recovering it from
        # the label works on VyOS by accident (no hyphen in a chain or a table
        # name, a digit for the rank) and not at all on SR Linux, where
        # 'ethernet-1/30.0-input-ipv4-ibn-subnet-guard' splits into seven tokens
        # for four fields.
        #
        # Its own table, like the rank above: `_tables()` yields '' for a release
        # that flattens the level away, and that case is read deliberately rather
        # than skipped. An empty column would state it as the empty string.
        hook_table = row["hook_table"].strip()
        if hook_table:
            hook_table_rows.append({
                "device_san": device_san,
                "hook_san":   hook_san,
                "hook_table": hook_table,
            })

    # Reported, not silently dropped: the hook is a fact the device states, and
    # the ruleset it names is real. What is missing is a parser declaring that
    # ruleset — today `security/sr_linux/rulesets.py`, which does not exist — so
    # :policyUsesRuleset points at an untyped node and HookPolicyShape says so.
    # Better to name the cause here than to let the SHACL report be the first
    # place anyone learns of it.
    if undeclared_rulesets:
        listing = ", ".join(f"{d}:{r}" for d, r in sorted(undeclared_rulesets))
        print(f"    ⚠️  {len(undeclared_rulesets)} ruleset(s) applied by a hook but "
              f"declared in no fw_rulesets.csv row: {listing}")
        print("        → :policyUsesRuleset will point at an untyped node "
              "(HookPolicyShape will report it).")

    # ── Declared network-groups no rule references ────────────────────────────
    # add_address() only creates a node for an object a rule mentions. A user
    # group with no rule is not noise though: under TRUST-INTRA's default-drop
    # it is exactly the group nothing is opened to (GUESTS), and dropping the
    # node would hide that isolation instead of recording it. Address-groups
    # keep the referenced-only rule — none is currently declared unused.
    for device, name in network_book:
        if device in device_os:
            add_address(name, device, device_os[device]["device_san"])

    L4_DIR.mkdir(parents=True, exist_ok=True)

    def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    # The two subnet relations go to their own tables: the predicate depends on
    # the row's SubKind, and rr:predicate is a constant in R2RML. Rows without a
    # resolved subnet are dropped here rather than emitting a Subnet_N_A IRI —
    # same reason nat_dst_clean.csv exists.
    addr_subnet_rows = [
        {"addr_key": r["addr_key"], "subnet_san": r["subnet_san"]}
        for r in fw_addr_rows
        if r["class_name"] != "NetworkGroup" and r["subnet_san"] != "N/A"
    ]
    netgrp_subnet_rows = [
        {"addr_key": r["addr_key"], "subnet_san": r["subnet_san"]}
        for r in fw_addr_rows
        if r["class_name"] == "NetworkGroup" and r["subnet_san"] != "N/A"
    ]

    write_csv(ZONES_CLEAN, zones_rows, ["device_san", "zone_name", "zone_san"])
    write_csv(NAT_CLEAN, nat_rows, [
        "device", "device_san", "rule_name", "rule_name_san",
        "rule_set", "nat_type", "src_addr_key", "dst_addr_key",
        "action", "action_san", "protocol",
    ])
    write_csv(NAT_OUT_IFACE_CLEAN, nat_out_iface_rows,
              ["device_san", "rule_name_san", "iface_san"])
    write_csv(NAT_IN_IFACE_CLEAN, nat_in_iface_rows,
              ["device_san", "rule_name_san", "iface_san"])
    write_csv(NAT_ORIG_PORT_CLEAN, nat_orig_port_rows,
              ["device_san", "rule_name_san", "port"])
    write_csv(NAT_XLAT_PORT_CLEAN, nat_xlat_port_rows,
              ["device_san", "rule_name_san", "port"])
    # One spec column for both cases, as AddressObject carries 10.10.10.0/24 and
    # 0.0.0.0/0 in the same :addr_prefix. `any` sorts after the numbers.
    port_rows = [{"port": p, "spec": PORT_RANGE_ANY if p == ANY_PORT else p}
                 for p in sorted(ports, key=lambda p: (not p.isdigit(),
                                                       int(p) if p.isdigit() else 0))]
    write_csv(PORT_CLEAN, port_rows, ["port", "spec"])
    write_csv(FW_CLEAN, fw_rows, [
        "device", "device_san", "rule_key", "policy_name", "policy_name_san",
        "order", "action", "src_addr_key", "dst_addr_key", "ruleset_san",
    ])
    write_csv(FW_RULESET_CLEAN, ruleset_rows, [
        "device", "device_san", "ruleset_name", "ruleset_kind", "ruleset_key",
        "default_action",
    ])
    write_csv(FW_ZONEPAIR_CLEAN, zonepair_rows, [
        "device_san", "from_zone_san", "to_zone_san", "ruleset_san",
    ])
    write_csv(FW_HOOK_CLEAN, hook_rows, [
        "device", "device_san", "hook_name", "hook_san", "chain",
        "ruleset_key", "attach_key",
    ])
    write_csv(FW_HOOK_ORDER_CLEAN, hook_order_rows, [
        "device_san", "hook_san", "hook_order",
    ])
    write_csv(FW_HOOK_TABLE_CLEAN, hook_table_rows, [
        "device_san", "hook_san", "hook_table",
    ])
    write_csv(FW_STATE_CLEAN, fw_state_rows, [
        "device_san", "rule_key", "state",
    ])
    write_csv(FW_PORTS_CLEAN, fw_port_rows, [
        "device_san", "rule_key", "port", "port_key", "flow",
    ])
    write_csv(FW_ADDR_CLEAN, fw_addr_rows, [
        "addr_key", "name", "prefix", "subnet_san", "class_name",
    ])
    write_csv(FW_ADDR_SUBNET_CLEAN, addr_subnet_rows, ["addr_key", "subnet_san"])
    write_csv(FW_NETGRP_SUBNET_CLEAN, netgrp_subnet_rows, ["addr_key", "subnet_san"])

    return len(nat_rows), len(fw_rows), len(hook_rows)


# ── RML generation ────────────────────────────────────────────────────────────

def write_rml(dest: Path) -> None:
    zones         = str(ZONES_CLEAN).replace("\\", "/")
    nat           = str(NAT_CLEAN).replace("\\", "/")
    nat_out_iface = str(NAT_OUT_IFACE_CLEAN).replace("\\", "/")
    nat_in_iface  = str(NAT_IN_IFACE_CLEAN).replace("\\", "/")
    nat_orig_port = str(NAT_ORIG_PORT_CLEAN).replace("\\", "/")
    nat_xlat_port = str(NAT_XLAT_PORT_CLEAN).replace("\\", "/")
    ports         = str(PORT_CLEAN).replace("\\", "/")
    fw          = str(FW_CLEAN).replace("\\", "/")
    fw_ports    = str(FW_PORTS_CLEAN).replace("\\", "/")
    fw_addr     = str(FW_ADDR_CLEAN).replace("\\", "/")
    fw_ruleset  = str(FW_RULESET_CLEAN).replace("\\", "/")
    fw_zonepair = str(FW_ZONEPAIR_CLEAN).replace("\\", "/")
    fw_hook     = str(FW_HOOK_CLEAN).replace("\\", "/")
    fw_hook_ord = str(FW_HOOK_ORDER_CLEAN).replace("\\", "/")
    fw_hook_tbl = str(FW_HOOK_TABLE_CLEAN).replace("\\", "/")
    fw_state    = str(FW_STATE_CLEAN).replace("\\", "/")
    addr_subnet = str(FW_ADDR_SUBNET_CLEAN).replace("\\", "/")
    netgrp_sub  = str(FW_NETGRP_SUBNET_CLEAN).replace("\\", "/")

    content = f"""\
@prefix rr:   <http://www.w3.org/ns/r2rml#> .
@prefix rml:  <http://semweb.mmlab.be/ns/rml#> .
@prefix ql:   <http://semweb.mmlab.be/ns/ql#> .
@prefix :     <{BASE_IRI}> .
@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .

# ── SecurityZone : IRI only ────────────────────────────────────────────
# Node defined (class, label) in mappings_L3.ttl — reference for graph merging.

<#SecurityZone> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{zones}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}SecurityZone_{{device_san}}_{{zone_san}}" ;
        rr:termType  rr:IRI ;
    ] .

# ── NATRule : individuals ───────────────────────────────────────────────────────

<#NATRule> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATRule_{{device_san}}_{{rule_name_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :NATRule ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "rule_name" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :nat_type ;
        rr:objectMap [ rml:reference "nat_type" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :nat_rule_set ;
        rr:objectMap [ rml:reference "rule_set" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :nat_protocol ;
        rr:objectMap [ rml:reference "protocol" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natSourceAddress ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{src_addr_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natDestinationAddress ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{dst_addr_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hasNATAction ;
        rr:objectMap [
            rr:template "{BASE_IRI}NATAction_{{action_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── PortObject : the port side of a rule matcher ────────────────────────────
# Not a :Port. A :Port IS its number — PortRequiredShape says so, as it does for
# :VLANid — so it can never denote "every port". The matcher can,
# which is the same split :AddressObject already makes on the address side, and
# :port_spec plays the role of :addr_prefix: "80" here, "0-65535" for `any`.
# Global IRI: port 80 is port 80 whoever names it.

<#PortObject> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{ports}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}PortObject_{{port}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :PortObject ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "port" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :port_spec ;
        rr:objectMap [ rml:reference "spec" ; rr:datatype xsd:string ] ;
    ] .

# ── NATRule → the port it matches on / translates to ────────────────────────
# One table per predicate, rr:predicate being a constant in R2RML. A rule naming
# no match port gets Port_any: "matches every port" is a fact about the rule, and
# leaving it implicit would make it indistinguishable from a port the parser
# never read. The translation side has no such default — a rule that rewrites no
# port rewrites nothing, which is not the same as rewriting to any port.

<#NATRuleOriginalPort> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat_orig_port}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATRule_{{device_san}}_{{rule_name_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natOriginalPort ;
        rr:objectMap [ rr:template "{BASE_IRI}PortObject_{{port}}" ; rr:termType rr:IRI ] ;
    ] .

<#NATRuleTranslatedPort> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat_xlat_port}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATRule_{{device_san}}_{{rule_name_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natTranslatedPort ;
        rr:objectMap [ rr:template "{BASE_IRI}PortObject_{{port}}" ; rr:termType rr:IRI ] ;
    ] .

# ── NATRule → the interface it keys on ──────────────────────────────────────
# Source NAT states an outbound interface, destination NAT an inbound one, never
# both (the VyOS schema exposes each key on one side only) -- hence one table per
# direction, each holding only the rules of that direction. The security zone is
# not asserted here: it follows from :interfacePartOfZone on the interface.

<#NATRuleOutboundInterface> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat_out_iface}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATRule_{{device_san}}_{{rule_name_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natOutboundInterface ;
        rr:objectMap [
            rr:template "{BASE_IRI}L3Interface_{{device_san}}_{{iface_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

<#NATRuleInboundInterface> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat_in_iface}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATRule_{{device_san}}_{{rule_name_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :natInboundInterface ;
        rr:objectMap [
            rr:template "{BASE_IRI}L3Interface_{{device_san}}_{{iface_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── NATAction : individuals (deduplication by action value) ─────────────────

<#NATAction> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{nat}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NATAction_{{action_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :NATAction ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "action" ; rr:termType rr:Literal ] ;
    ] .

# ── FirewallRule : individuals ──────────────────────────────────────────────────

<#FirewallRule> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}FirewallRule_{{device_san}}_{{rule_key}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :FirewallRule ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "policy_name" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fw_action ;
        rr:objectMap [ rml:reference "action" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fw_order ;
        rr:objectMap [ rml:reference "order" ; rr:datatype xsd:integer ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fwSourceAddress ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{src_addr_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fwDestinationAddress ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{dst_addr_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :ruleInRuleset ;
        rr:objectMap [
            rr:template "{BASE_IRI}FirewallRuleset_{{device_san}}_{{ruleset_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── FirewallRuleset : individuals ────────────────────────────────────────────
# The ruleset carries what terminates its rules. Rulesets with no rule at all
# (LOCAL-OUT, TRUST-TRANSIT) exist only here: their default-action is their whole
# content, and a rule-centred model cannot state them.

<#FirewallRuleset> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_ruleset}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}FirewallRuleset_{{device_san}}_{{ruleset_key}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :FirewallRuleset ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "ruleset_name" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :rulesetDefaultAction ;
        rr:objectMap [ rml:reference "default_action" ; rr:datatype xsd:string ] ;
    ] .

# ── ZonePairPolicy : where a ruleset is applied ──────────────────────────────
# One node per (from, to) the device actually configured, so the pairing stays
# exact when a ruleset serves several. from == to is the intra-zone case.

<#ZonePairPolicy> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_zonepair}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}ZonePairPolicy_{{device_san}}_{{from_zone_san}}_{{to_zone_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :ZonePairPolicy ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :policyFromZone ;
        rr:objectMap [
            rr:template "{BASE_IRI}SecurityZone_{{device_san}}_{{from_zone_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :policyToZone ;
        rr:objectMap [
            rr:template "{BASE_IRI}SecurityZone_{{device_san}}_{{to_zone_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :policyUsesRuleset ;
        rr:objectMap [
            rr:template "{BASE_IRI}FirewallRuleset_{{device_san}}_{{ruleset_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── HookPolicy : a ruleset consulted at a traversal point ────────────────────
# The sibling of <#ZonePairPolicy> under the same Kind. The zone pair is the
# abstraction; this is the chain form it compiles down to on the device, and the
# form a platform with no zone model states directly.
#
# :policyAppliesAt is one predicate over two disjoint kinds of target — the device
# for a VyOS base chain, an interface for an SR Linux ACL binding. R2RML cannot
# pick a template per row, so the clean step resolved it into `attach_key`, which
# already holds the whole IRI local name (Device_x, L3Interface_x_y, L2Interface_x_y).
# Same shape as the `class_name` column of <#AddressObject>.

<#HookPolicy> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_hook}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}HookPolicy_{{device_san}}_{{hook_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :HookPolicy ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "hook_name" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hookChain ;
        rr:objectMap [ rml:reference "chain" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :policyUsesRuleset ;
        rr:objectMap [
            rr:template "{BASE_IRI}FirewallRuleset_{{device_san}}_{{ruleset_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :policyAppliesAt ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{attach_key}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── HookPolicy → hookOrder (only the hooks that have one) ────────────────────
# Its own table because the property is optional: a VyOS base chain numbers its
# rules and first match wins, so the rank is policy — it decides which ruleset a
# packet is offered to first. SR Linux binds one filter per interface and
# direction and has no rank at all, and an empty column would turn that into an
# empty literal instead of an absent triple.
#
# Not to be confused with :fw_order, which orders the rules *inside* a ruleset.
# This one orders the rulesets themselves.

<#HookPolicyOrder> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_hook_ord}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}HookPolicy_{{device_san}}_{{hook_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hookOrder ;
        rr:objectMap [ rml:reference "hook_order" ; rr:datatype xsd:integer ] ;
    ] .

# ── HookPolicy → hookTable (only the hooks that sit in a named one) ──────────
# One level below :hookChain: the chain says at which traversal point the hook
# fires, this says in which classification space it does so. The two platforms
# name that space differently -- a netfilter table on VyOS, an ACL type on SR
# Linux -- and it is one property for the same reason :hookChain is one: both
# answer the same question about the same hook. Which is also why it carries no
# closed vocabulary in SHACL, where :hookChain does: a union of the two platform
# vocabularies would accept `hookTable "raw"` on an SR Linux ACL binding.
#
# Its own table because the property is optional, the same call the rank above
# makes.

<#HookPolicyTable> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_hook_tbl}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}HookPolicy_{{device_san}}_{{hook_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hookTable ;
        rr:objectMap [ rml:reference "hook_table" ; rr:datatype xsd:string ] ;
    ] .

# ── FirewallRule → the connection states it matches on ───────────────────────
# Multi-valued, one row per state, same shape as the port table above: a rule
# matching 'established,related' states one condition in two values.
#
# What this carries is a condition, not a decoration. Every ruleset of the zoned
# firewall opens with `accept` + `state established,related` and no other
# matcher; without this the rule reads as accept any -> any, sits first in a
# ruleset whose default is drop, and first match wins -- so the ruleset's real
# rules and its default both become unreachable, and a closed firewall reads as
# an open one.
#
# An absent triple means the rule constrains no state, i.e. it matches every
# state. That is the correct reading and needs no sentinel value.

<#FirewallRuleState> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_state}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}FirewallRule_{{device_san}}_{{rule_key}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fw_state ;
        rr:objectMap [ rml:reference "state" ; rr:datatype xsd:string ] ;
    ] .

# ── FirewallRule → the port it matches on (multi-valued, one row per app) ─────
# Same FirewallRule IRI as <#FirewallRule>; a policy matching several applications
# yields several rows here.
#
# :fwDestinationPort is the matcher, PortObject_any when the rule constrains no
# port — so "matches every port" stops being an absent triple that reads like a
# port nobody extracted. It replaced a :fw_port literal, dropped with it.

<#FirewallRulePorts> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_ports}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}FirewallRule_{{device_san}}_{{rule_key}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fwDestinationPort ;
        rr:objectMap [ rr:template "{BASE_IRI}PortObject_{{port_key}}" ; rr:termType rr:IRI ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :fw_flow ;
        rr:objectMap [ rml:reference "flow" ; rr:datatype xsd:string ] ;
    ] .

# ── AddressObject : named firewall address objects with concrete prefix ──────
# 'any' → global AddressObject_any (0.0.0.0/0). Named objects resolved from the
# VyOS firewall groups. Every row is an :AddressObject (the gUFO Kind); the
# class_name column adds its SubKind — :AddressGroup (host addresses, VyOS
# 'address-group') or :NetworkGroup (prefixes, VyOS 'network-group') — and
# repeats :AddressObject for a bare literal or 'any', which specialize neither.

<#AddressObject> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{fw_addr}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}{{addr_key}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :AddressObject ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdf:type ;
        rr:objectMap [
            rr:template "{BASE_IRI}{{class_name}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "name" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :addr_prefix ;
        rr:objectMap [ rml:reference "prefix" ; rr:datatype xsd:string ] ;
    ] .

# ── AddressObject → addrBelongsToSubnet (parthood) ──────────────────────────
# The address object's hosts are component parts of the L3 Subnet containing
# them. NetworkGroups are excluded upstream: they are coextensive with their
# subnet, not parts of it (see <#NetworkGroupSubnet>). Rows with no resolved
# subnet are filtered out of the source CSV.

<#AddressObjectSubnet> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{addr_subnet}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}{{addr_key}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :addrBelongsToSubnet ;
        rr:objectMap [
            rr:template "{BASE_IRI}Subnet_{{subnet_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── NetworkGroup → addrDenotesSubnet (coextension) ──────────────────────────
# A network-group designates a whole subnet (CORP = 10.0.0.0/24): the relation
# is denotation, not parthood, and not identity either — the group is a
# configuration object of one firewall, the Subnet is the segment itself.

<#NetworkGroupSubnet> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source               "{netgrp_sub}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}{{addr_key}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :addrDenotesSubnet ;
        rr:objectMap [
            rr:template "{BASE_IRI}Subnet_{{subnet_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    # os_devices.csv is written by generate_rml_L2: missing here means the steps
    # ran out of order, which is a bug and stays fatal. nat_rules.csv and
    # fw_policies.csv are parse-stage exports of two firewall-only domains — a
    # lab of switches produces neither, and this layer then simply has nothing
    # to map (see csv_inputs).
    if not OS_CLEAN_CSV.exists():
        raise FileNotFoundError(
            f"os_devices.csv — run generate_rml_L2.py\n  not found: {OS_CLEAN_CSV}"
        )

    print("[1/3] Reading the OS mapping …")
    device_os = build_device_os_map()
    print(f"    {len(device_os)} devices loaded")

    print("[2/3] Building the L4 CSVs …")
    n_nat, n_fw, n_hooks = build_l4_clean(device_os)
    print(f"    {n_nat} NAT rules     → {NAT_CLEAN.relative_to(ROOT)}")
    print(f"    {n_fw} FW rules      → {FW_CLEAN.relative_to(ROOT)}")
    print(f"    {n_hooks} ruleset hooks → {FW_HOOK_CLEAN.relative_to(ROOT)}")
    print(f"    FW port/flow rows  → {FW_PORTS_CLEAN.relative_to(ROOT)}")
    print(f"    FW address objects → {FW_ADDR_CLEAN.relative_to(ROOT)}")
    print(f"    addr → subnet (parthood)      → {FW_ADDR_SUBNET_CLEAN.relative_to(ROOT)}")
    print(f"    netgroup → subnet (denotation) → {FW_NETGRP_SUBNET_CLEAN.relative_to(ROOT)}")
    print(f"    deduplicated zones → {ZONES_CLEAN.relative_to(ROOT)}")
    print(f"    NAT outbound interfaces → {NAT_OUT_IFACE_CLEAN.relative_to(ROOT)}")
    print(f"    NAT inbound interfaces  → {NAT_IN_IFACE_CLEAN.relative_to(ROOT)}")
    print(f"    hook ranks (optional)   → {FW_HOOK_ORDER_CLEAN.relative_to(ROOT)}")
    print(f"    hook tables (optional)  → {FW_HOOK_TABLE_CLEAN.relative_to(ROOT)}")
    print(f"    rule states (optional)  → {FW_STATE_CLEAN.relative_to(ROOT)}")

    print("[3/3] RML mapping generation …")
    write_rml(RML_FILE)
    print(f"    → {RML_FILE}")


if __name__ == "__main__":
    main()
