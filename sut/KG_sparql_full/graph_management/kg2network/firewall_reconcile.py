"""Reconcile firewall graph state by native ruleset/rule seats.

The legacy emitters see one RDF individual at a time.  A device does not: it has one
ruleset per native name and one rule per ``(ruleset, order)``.  This module projects
both complete graphs onto those native seats before producing commands, so an IRI-only
rename is a no-op, an unchanged occupant participates in collision detection, and a
multi-line swap is planned and compensated as one indivisible mutation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import shlex
from typing import Mapping, TypeAlias

from rdflib import Literal, RDFS, URIRef

from .application_reconcile import (VyOSBaseChainSeat, VyOSHookSeat,
                                    project_applications)
from .backends import backend_for
from .backends.vyos import base_chain_container, base_chain_of
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .emitters.firewall import (CLASS as RULE_CLASS, IN_RULESET,
                                FirewallRuleEmitter)
from .emitters.ruleset import (CLASS as RULESET_CLASS,
                               DEFAULT_ACTION as RULESET_DEFAULT)
from .model import (Change, Delta, Individual, NativeMutation, NativeSeat,
                    Unrepresentable)
from .order import FILTERING, FILTERING_CONTAINER, RULESET_RELEASE

RULESET_ACTIONS = frozenset({"accept", "drop", "reject", "return"})
APPLICATION_RULESET = _expand(":policyUsesRuleset")
APPLICATION_CLASSES = frozenset({":HookPolicy", ":ZonePairPolicy"})
HOOK_CLASS = ":HookPolicy"
HOOK_ORDER = ":hookOrder"
VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})
#: Platforms whose complete native firewall tree the evidence module reads back.
SRL_KINDS = frozenset({"nokia_srlinux"})
EVIDENCE_KINDS = VYOS_KINDS | SRL_KINDS


@dataclass(frozen=True, order=True)
class RulesetSeat:
    target: str
    name: str


@dataclass(frozen=True, order=True)
class RuleSeat:
    target: str
    ruleset: str
    order: int


@dataclass(frozen=True)
class RuleValue:
    action: str
    protocol: str | None
    destination_port: str | None
    source: str | None
    destination: str | None
    state: tuple[str, ...]

    @classmethod
    def from_fields(cls, fields: dict) -> "RuleValue":
        return cls(
            action=fields["action"],
            protocol=fields["protocol"],
            destination_port=fields["destination_port"],
            source=fields["source"],
            destination=fields["destination"],
            state=tuple(fields.get("state") or ()),
        )

    def fields(self, seat: RuleSeat) -> dict:
        return {
            "ruleset": seat.ruleset,
            "order": seat.order,
            "action": self.action,
            "protocol": self.protocol,
            "destination_port": self.destination_port,
            "source": self.source,
            "destination": self.destination,
            "state": self.state,
        }


NativeLeaf: TypeAlias = tuple[tuple[str, ...], str | None]
NativeLeaves: TypeAlias = tuple[NativeLeaf, ...]


_MODELLED_RULE_PATHS = frozenset({
    ("action",),
    ("protocol",),
    ("destination", "port"),
    ("source", "address"),
    ("destination", "address"),
    # A side may name one of the device's groups instead of an address.
    ("source", "group", "address-group"),
    ("source", "group", "network-group"),
    ("destination", "group", "address-group"),
    ("destination", "group", "network-group"),
})


#: The SR Linux entry leaves the rule projection models, in the device's own
#: vocabulary: the bare ``action`` choice, which the flattened entry spells as the
#: two-element leaf ``('action', '<choice>')``, and the four matchers the backend
#: renders. Anything below the choice (``action accept rate-limit ...``,
#: ``action drop log true``) is opaque: the graph does not carry it and the
#: backend does not render it, so it is carried by its own leaves when the choice
#: stays and refused when the choice changes. The VyOS set above does not apply
#: to an SR Linux preimage; counting its leaves against it made every entry
#: opaque, so a rekey re-applied the old action after the new one and every
#: matcher edit was refused.
_SRL_MODELLED_RULE_PATHS = frozenset({
    ("match", "ipv4", "protocol"),
    ("match", "transport", "destination-port", "value"),
    ("match", "ipv4", "source-ip", "prefix"),
    ("match", "ipv4", "destination-ip", "prefix"),
})
_SRL_ACTION_CHOICES = ("accept", "drop")


def _is_modelled_rule_leaf(leaf: NativeLeaf, platform: str = "vyos") -> bool:
    path, _value = leaf
    if platform == "srlinux":
        return (len(path) == 2 and path[0] == "action" and path[1] in _SRL_ACTION_CHOICES) \
            or path in _SRL_MODELLED_RULE_PATHS
    return path in _MODELLED_RULE_PATHS or bool(path and path[0] == "state")


@dataclass(frozen=True)
class FirewallRuleNativeValue:
    """Complete observed contents of one native firewall rule subtree."""

    value: RuleValue
    leaves: NativeLeaves
    #: The vocabulary the leaves are spelled in, which decides what is opaque.
    platform: str = "vyos"

    @property
    def opaque_leaves(self) -> NativeLeaves:
        return tuple(leaf for leaf in self.leaves
                     if not _is_modelled_rule_leaf(leaf, self.platform))


@dataclass(frozen=True)
class FirewallRulesetNativeValue:
    """Complete parent leaves and child occupancy of one named ruleset."""

    default_action: str | None
    # Parent leaves deliberately exclude the ``rule`` subtree.  Each child rule has
    # its own exact preimage, while ``rule_orders`` proves that no invisible child
    # would be destroyed by a whole-ruleset delete.
    leaves: NativeLeaves
    rule_orders: frozenset[int]

    @property
    def opaque_leaves(self) -> NativeLeaves:
        return tuple(leaf for leaf in self.leaves
                     if leaf[0] != ("default-action",))


@dataclass(frozen=True)
class FirewallNativeEvidence:
    """Authoritative native state for graph-touched firewall seats.

    A key mapped to ``None`` proves that the complete seat is vacant.  A missing key
    means unknown.  Values retain every renderable leaf below the native parent so a
    destructive transition can be compensated from the device preimage rather than
    from the graph's intentionally narrower vocabulary.
    """

    rules: Mapping[RuleSeat, FirewallRuleNativeValue | None] = field(
        default_factory=dict)
    rulesets: Mapping[RulesetSeat, FirewallRulesetNativeValue | None] = field(
        default_factory=dict)


@dataclass(frozen=True)
class RuleRecord:
    owner: str
    classes: tuple[str, ...]
    seat: RuleSeat
    value: RuleValue
    render_error: str | None = None


@dataclass(frozen=True)
class RulesetRecord:
    owner: str
    classes: tuple[str, ...]
    seat: RulesetSeat
    default_action: str | None


@dataclass(frozen=True)
class MergedRule:
    seat: RuleSeat
    value: RuleValue
    owners: frozenset[str]


@dataclass(frozen=True)
class MergedRuleset:
    seat: RulesetSeat
    default_action: str | None
    owners: frozenset[str]


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    why: str


@dataclass
class Projection:
    rules: dict[str, RuleRecord]
    rulesets: dict[str, RulesetRecord]
    issues: list[ProjectionIssue]


@dataclass
class FirewallReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    unrepresentable: list[Unrepresentable]


class PlanningFailure(Exception):
    """A native planning error tied to the RDF owners of the failing seat."""

    def __init__(self, owners: frozenset[str], why: str) -> None:
        super().__init__(why)
        self.owners = frozenset(owners)


def _ruleset_name(individual: Individual, ctx: GraphContext) -> str:
    labels = tuple(ctx.graph.objects(_expand(individual.iri), RDFS.label))
    if len(labels) != 1:
        raise ValueError(
            f"{individual.iri} states {len(labels)} labels; its native ruleset name "
            f"is ambiguous")
    name = str(labels[0])
    if not name or any(character.isspace() for character in name):
        raise ValueError(f"{individual.iri} has invalid native ruleset name {name!r}")
    return name


def _base_chain_rulesets(
        ctx: GraphContext, individuals: dict[str, Individual],
        ) -> tuple[set[str], dict[str, str], dict[str, frozenset[str]],
                   dict[str, VyOSBaseChainSeat]]:
    """Ruleset RDF owners which denote VyOS built-in chains.

    The parser represents a built-in chain with a rankless ``HookPolicy`` pointing at
    a ``FirewallRuleset`` carrying the same native display name: the chain's default
    action is that ruleset's, and the rules written straight into the chain
    (`firewall ipv4 forward filter rule 5 action accept`) are its rules. That ruleset
    must never also be rendered below ``firewall ipv4 name``.  A malformed rankless
    VyOS hook still quarantines its referent: treating an uncertain built-in chain as
    a named ruleset would write a different native object.

    The fourth result maps every safe base-chain ruleset to the chain its rules sit
    in, which is where `_project` seats them.
    """
    applications = project_applications(ctx)
    valid_hooks = {
        owner: record.seat for owner, record in applications.records.items()
        if isinstance(record.seat, VyOSBaseChainSeat)
    }
    application_issues = {
        issue.owner: issue.why for issue in applications.issues
    }
    candidates: dict[str, set[str]] = defaultdict(set)
    invalid: dict[str, list[str]] = defaultdict(list)

    for hook, individual in sorted(individuals.items()):
        if HOOK_CLASS not in individual.classes or individual.values(HOOK_ORDER):
            continue
        try:
            target = ctx.device_of(hook)
        except ValueError:
            target = None
        if target is None or ctx.kind_of(target) not in VYOS_KINDS:
            continue
        for reference in individual.values(":policyUsesRuleset"):
            owners: set[str] = set()
            if reference.startswith(":") or reference.startswith("http"):
                owners.add(_short(reference))
            else:
                for owner, ruleset in individuals.items():
                    if RULESET_CLASS not in ruleset.classes:
                        continue
                    try:
                        if (_ruleset_name(ruleset, ctx) == reference
                                and ctx.device_of(owner) == target):
                            owners.add(owner)
                    except ValueError:
                        continue
            for owner in owners:
                candidates[owner].add(hook)
                if hook not in valid_hooks:
                    invalid[owner].append(
                        application_issues.get(
                            hook,
                            f"rankless VyOS hook {hook} does not prove a base-chain "
                            "native seat"))

    conflicts: dict[str, list[str]] = defaultdict(list)
    for iri, individual in individuals.items():
        for predicate in (IN_RULESET, ":policyUsesRuleset"):
            for reference in individual.values(predicate):
                owner = (_short(reference)
                         if reference.startswith(":") or reference.startswith("http")
                         else None)
                if owner not in candidates:
                    continue
                if iri in candidates[owner] and iri in valid_hooks:
                    continue
                if predicate == IN_RULESET and RULE_CLASS in individual.classes:
                    # A rule written straight into the chain: its own seat, below the
                    # chain rather than below a named ruleset.
                    continue
                conflicts[owner].append(iri)

    skip = set(candidates)
    issues: dict[str, str] = {}
    containers: dict[str, VyOSBaseChainSeat] = {}
    for owner in sorted(skip):
        reasons: list[str] = []
        if invalid.get(owner):
            reasons.append("; ".join(sorted(set(invalid[owner]))))
        if conflicts.get(owner):
            reasons.append(
                "the same RDF ruleset is also referenced as a named ruleset by "
                + ", ".join(sorted(set(conflicts[owner]))))
        chains = {valid_hooks[hook] for hook in candidates[owner] if hook in valid_hooks}
        if len(chains) > 1:
            reasons.append(
                "its rankless hooks name several chains ("
                + ", ".join(f"{seat.chain} {seat.table} on {seat.target}"
                            for seat in sorted(chains))
                + "); one ruleset is the content of one chain")
        if reasons:
            issues[owner] = (
                "FirewallRuleset is a VyOS base-chain candidate and cannot also be "
                "projected into the 'ipv4 name' namespace: " + "; ".join(reasons))
        elif chains:
            containers[owner] = next(iter(chains))
    return skip, issues, {
        owner: frozenset(hooks) for owner, hooks in candidates.items()
    }, containers


def _project(ctx: GraphContext) -> Projection:
    individuals, _ignored = _individuals(ctx.graph)
    rules: dict[str, RuleRecord] = {}
    rulesets: dict[str, RulesetRecord] = {}
    issues: list[ProjectionIssue] = []
    base_chain_rulesets, base_chain_issues, _base_chain_hooks, chains = \
        _base_chain_rulesets(ctx, individuals)

    for iri, individual in sorted(individuals.items()):
        classes = tuple(sorted(individual.classes))
        if RULESET_CLASS not in individual.classes:
            continue
        if iri in base_chain_rulesets:
            if iri in base_chain_issues:
                issues.append(ProjectionIssue(
                    iri, classes, base_chain_issues[iri]))
            continue
        try:
            target = ctx.device_of(iri)
            if target is None:
                raise ValueError(f"no device owns {iri}")
            if backend_for(ctx.kind_of(target)) is None:
                raise ValueError(f"no backend for platform {ctx.kind_of(target)!r}")
            defaults = individual.values(RULESET_DEFAULT)
            if len(defaults) > 1:
                raise ValueError(
                    f"{iri} states {len(defaults)} {RULESET_DEFAULT} values; one native "
                    f"ruleset has one default action")
            default_action = str(defaults[0]) if defaults else None
            if default_action is not None and default_action not in RULESET_ACTIONS:
                raise ValueError(
                    f"{iri} carries unsupported {RULESET_DEFAULT} "
                    f"{default_action!r}; expected {', '.join(sorted(RULESET_ACTIONS))}")
            rulesets[iri] = RulesetRecord(
                owner=iri,
                classes=classes,
                seat=RulesetSeat(target, _ruleset_name(individual, ctx)),
                default_action=default_action,
            )
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, classes, f"{type(exc).__name__}: {exc}"))

    emitter = FirewallRuleEmitter()
    for iri, individual in sorted(individuals.items()):
        classes = tuple(sorted(individual.classes))
        if RULE_CLASS not in individual.classes:
            continue
        try:
            target = ctx.device_of(iri)
            if target is None:
                raise ValueError(f"no device owns {iri}")
            backend = backend_for(ctx.kind_of(target))
            if backend is None:
                raise ValueError(f"no backend for platform {ctx.kind_of(target)!r}")
            fields = emitter._fields(individual, ctx)
            parent = _short(emitter._ruleset_reference(individual, ctx))
            if parent in base_chain_rulesets:
                # A rule of a VyOS built-in chain: seated below the chain, never
                # below a named ruleset of the same display name.
                if parent in base_chain_issues:
                    raise ValueError(base_chain_issues[parent])
                chain = chains.get(parent)
                if chain is None:
                    raise ValueError(
                        f"{iri} belongs to {parent}, a VyOS base-chain candidate that "
                        "names no chain")
                if chain.target != target:
                    raise ValueError(
                        f"{iri} belongs to {target} but its base chain {chain.chain} "
                        f"{chain.table} is {chain.target}'s")
                fields["ruleset"] = base_chain_container(
                    chain=chain.chain, table=chain.table)
            seat = RuleSeat(target, fields["ruleset"], fields["order"])
            value = RuleValue.from_fields(fields)
            render_error = None
            try:
                backend.firewall_rule(**value.fields(seat))
                backend.delete_firewall_rule(
                    ruleset=seat.ruleset, order=seat.order)
            except Exception as exc:
                render_error = f"{type(exc).__name__}: {exc}"
            rules[iri] = RuleRecord(
                owner=iri, classes=classes, seat=seat, value=value,
                render_error=render_error)
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, classes, f"{type(exc).__name__}: {exc}"))

    return Projection(rules=rules, rulesets=rulesets, issues=issues)


def _reduce_rules(records: dict[str, RuleRecord]) -> tuple[
        dict[RuleSeat, MergedRule], list[tuple[RuleSeat, tuple[RuleRecord, ...]]]]:
    grouped: dict[RuleSeat, list[RuleRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.seat].append(record)
    merged: dict[RuleSeat, MergedRule] = {}
    conflicts: list[tuple[RuleSeat, tuple[RuleRecord, ...]]] = []
    for seat, claims in sorted(grouped.items()):
        values = {claim.value for claim in claims}
        if len(values) != 1:
            conflicts.append((seat, tuple(claims)))
            continue
        merged[seat] = MergedRule(
            seat, next(iter(values)), frozenset(claim.owner for claim in claims))
    return merged, conflicts


def _reduce_rulesets(records: dict[str, RulesetRecord]) -> tuple[
        dict[RulesetSeat, MergedRuleset],
        list[tuple[RulesetSeat, tuple[RulesetRecord, ...]]]]:
    grouped: dict[RulesetSeat, list[RulesetRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.seat].append(record)
    merged: dict[RulesetSeat, MergedRuleset] = {}
    conflicts: list[tuple[RulesetSeat, tuple[RulesetRecord, ...]]] = []
    for seat, claims in sorted(grouped.items()):
        stated = {claim.default_action for claim in claims
                  if claim.default_action is not None}
        if len(stated) > 1:
            conflicts.append((seat, tuple(claims)))
            continue
        merged[seat] = MergedRuleset(
            seat, next(iter(stated), None),
            frozenset(claim.owner for claim in claims))
    return merged, conflicts


def _unrepresentable(change_by_iri: dict[str, Change], owner: str,
                     classes: tuple[str, ...], why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=(tuple(sorted(change.subject.classes)) if change else classes),
        kind=(change.kind.value if change else "modified"),
        why=why,
    )


def _delete_ruleset_default(ctx: GraphContext, seat: RulesetSeat) -> str:
    kind = ctx.kind_of(seat.target)
    if kind in ("vyos", "vyosnetworks_vyos"):
        return f"delete firewall ipv4 name {seat.name} default-action"
    raise ValueError(f"deleting a ruleset default is not modelled for {kind}")


def _native_token(value: str) -> str:
    if any(character in value for character in ("\x00", "\r", "\n", ";")):
        raise ValueError(f"native evidence contains an unsafe CLI token {value!r}")
    return shlex.quote(value)


def _set_native_leaves(prefix: tuple[str, ...], leaves: NativeLeaves) -> tuple[str, ...]:
    """Render a complete observed subtree without guessing missing leaves.

    The prefix is the backend's own path to the seat (`firewall ipv4 name R rule 10`
    on VyOS, `/ acl acl-filter R type ipv4 entry 100` on SR Linux); the leaves are
    the device's, read back whole."""
    commands: list[str] = []
    for path, value in leaves:
        if not path:
            raise ValueError("native evidence contains an empty configuration path")
        words = ("set",) + prefix + path
        if value is not None:
            words += (value,)
        commands.append(" ".join(_native_token(str(word)) for word in words))
    if not commands:
        raise ValueError("native evidence contains no restorable leaves")
    return tuple(commands)


def _restore_rule(seat: RuleSeat, value: FirewallRuleNativeValue,
                  backend) -> tuple[str, ...]:
    return _set_native_leaves(
        backend.firewall_rule_path(ruleset=seat.ruleset, order=seat.order),
        value.leaves)


def _restore_ruleset(seat: RulesetSeat, value: FirewallRulesetNativeValue,
                     backend) -> tuple[str, ...]:
    if not value.leaves:
        # A container with no leaf of its own (an SR Linux filter whose entries
        # were restored separately): recreating it is the ruleset command, with
        # the default the evidence stated.
        if value.default_action is None:
            raise ValueError("native evidence contains no restorable leaves")
        return (backend.firewall_ruleset(
            ruleset=seat.name, default_action=value.default_action),)
    return _set_native_leaves(
        backend.firewall_ruleset_path(ruleset=seat.name), value.leaves)


def _opaque_rule_lines(seat: RuleSeat, value: FirewallRuleNativeValue,
                       backend) -> tuple[str, ...]:
    if not value.opaque_leaves:
        return ()
    return _set_native_leaves(
        backend.firewall_rule_path(ruleset=seat.ruleset, order=seat.order),
        value.opaque_leaves)


def _opaque_ruleset_lines(seat: RulesetSeat, value: FirewallRulesetNativeValue,
                          backend) -> tuple[str, ...]:
    if not value.opaque_leaves:
        return ()
    return _set_native_leaves(
        backend.firewall_ruleset_path(ruleset=seat.name), value.opaque_leaves)


def _paired_rekeys(before: Mapping, after: Mapping) -> dict:
    """One-to-one source/target seats whose complete RDF owner set is stable."""
    old_by_owners: dict[frozenset[str], list] = defaultdict(list)
    new_by_owners: dict[frozenset[str], list] = defaultdict(list)
    for seat, record in before.items():
        if record.owners:
            old_by_owners[record.owners].append(seat)
    for seat, record in after.items():
        if record.owners:
            new_by_owners[record.owners].append(seat)
    pairs = {}
    for owners in old_by_owners.keys() & new_by_owners.keys():
        old_seats, new_seats = old_by_owners[owners], new_by_owners[owners]
        if len(old_seats) == len(new_seats) == 1:
            old_seat, new_seat = old_seats[0], new_seats[0]
            if old_seat != new_seat and old_seat.target == new_seat.target:
                pairs[new_seat] = old_seat
    return pairs


def _require_vacancy(seat, observations: Mapping, family: str) -> None:
    if seat not in observations:
        raise ValueError(
            f"native vacancy of {family} {seat} is unknown; graph absence is not evidence")
    if observations[seat] is not None:
        raise ValueError(
            f"native {family} {seat} is occupied outside the source projection")


def _require_evidence_platform(
        target: str, ctx_before: GraphContext, ctx_after: GraphContext,
        family: str) -> None:
    """Reject lifecycle work whose complete native tree cannot yet be parsed.

    The structured evidence extractor reconstructs VyOS firewall and SR Linux ACL
    subtrees.  An empty evidence map on another platform is therefore not merely a
    missed lookup: it is an unsupported proof boundary and must be reported as such.
    """
    kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
    unsupported = sorted(kind for kind in kinds if kind not in EVIDENCE_KINDS)
    if unsupported:
        raise ValueError(
            f"complete native evidence for destructive/add {family} transitions "
            f"is implemented only for VyOS and SR Linux; {target} uses "
            f"{', '.join(unsupported)}")


def _require_ruleset_identity(
        seat: RulesetSeat, ctx_before: GraphContext, ctx_after: GraphContext) -> None:
    """Render the ruleset's native path once before evidence is consulted.

    A ruleset carrying rules meets the backend in the projection preflight, which
    refuses a name that identifies no native object by name. A ruleset without
    rules reaches the evidence lookups first, and an absent seat there reads as
    "no preimage", which is the wrong reason; the path render says the right one.
    """
    backend = backend_for(ctx_after.kind_of(seat.target)) or \
        backend_for(ctx_before.kind_of(seat.target))
    if backend is not None:
        backend.firewall_ruleset_path(ruleset=seat.name)


def _require_rule_preimage(
        seat: RuleSeat, graph: MergedRule,
        evidence: FirewallNativeEvidence) -> FirewallRuleNativeValue:
    if seat not in evidence.rules:
        raise ValueError(f"no complete native preimage for firewall rule {seat}")
    observed = evidence.rules[seat]
    if observed is None:
        raise ValueError(f"native evidence says firewall rule {seat} is vacant")
    if observed.value != graph.value:
        raise ValueError(
            f"native firewall rule {seat} differs from the source graph: "
            f"observed {observed.value!r}, graph {graph.value!r}")
    return observed


def _require_ruleset_preimage(
        seat: RulesetSeat, graph: MergedRuleset,
        graph_rules: Mapping[RuleSeat, MergedRule],
        evidence: FirewallNativeEvidence) -> FirewallRulesetNativeValue:
    if seat not in evidence.rulesets:
        raise ValueError(f"no complete native preimage for firewall ruleset {seat}")
    observed = evidence.rulesets[seat]
    if observed is None:
        raise ValueError(f"native evidence says firewall ruleset {seat} is vacant")
    if observed.default_action != graph.default_action:
        raise ValueError(
            f"native firewall ruleset {seat} differs from the source graph: "
            f"observed default {observed.default_action!r}, "
            f"graph default {graph.default_action!r}")
    graph_orders = frozenset(
        rule_seat.order for rule_seat in graph_rules
        if rule_seat.target == seat.target and rule_seat.ruleset == seat.name)
    if observed.rule_orders != graph_orders:
        raise ValueError(
            f"native firewall ruleset {seat} has child rule orders "
            f"{sorted(observed.rule_orders)}, but the complete source projection has "
            f"{sorted(graph_orders)}; refusing a whole-ruleset delete")
    return observed


_RULE_MATCHER_FIELDS = (
    "protocol", "destination_port", "source", "destination", "state")


#: Where each platform spells the ICMP type/code matcher -- the one opaque matcher
#: family shipped state evidences. It is compatible with a source, destination or
#: state edit and incompatible with a protocol moved away from ICMP. The paths are
#: per platform because the leaves are read in the device's own vocabulary: a VyOS
#: rule says ``icmp type-name``, an SR Linux entry says ``match ipv4 icmp type``, and
#: the VyOS spelling alone can never match an SR Linux preimage. (SR Linux ipv6
#: entries, which say ``match ipv6 icmp6``, are refused by name before they arrive.)
_ICMP_MATCHER_PREFIX = {
    "vyos": ("icmp",),
    "srlinux": ("match", "ipv4", "icmp"),
}

#: Opaque leaves that qualify a matcher the projection already models, mapped to the
#: field they qualify and the spellings under which the projection's value is the
#: whole story. ``info from running`` always returns a port match as ``operator eq;
#: value <n>``: the operator is how this device writes the equality the projection
#: means, and ``delete_firewall_rule_matcher`` clears it with the container it belongs
#: to, so it is not an unknown matcher. Any other operator is a span the projection
#: cannot state -- the value read off the entry would not be what the entry matches --
#: and stays opaque.
_MatcherQualifiers: TypeAlias = dict[tuple[str, ...], tuple[str, frozenset[str]]]
_MATCHER_QUALIFIER_LEAVES: dict[str, _MatcherQualifiers] = {
    "srlinux": {
        ("match", "transport", "destination-port", "operator"):
            ("destination_port", frozenset({"eq"})),
    },
}


def _validate_stable_opaque_patch(
        old: MergedRule, new: MergedRule,
        observed: FirewallRuleNativeValue) -> None:
    """Prove that a narrow modeled edit remains compatible with opaque siblings."""
    if old.value.action != new.value.action:
        # Leaves below the previous action choice belong to that choice: an SR
        # Linux ``action accept rate-limit ...`` cannot ride along under ``drop``,
        # and re-applying them would restate the old choice after the new one.
        under_choice = sorted(
            "/".join(path) for path, _value in observed.opaque_leaves
            if len(path) > 2 and path[0] == "action")
        if under_choice:
            raise ValueError(
                f"action edit would drop opaque leaf(s) under the previous action "
                f"choice {', '.join(under_choice)}; the graph does not model them")
    changed_matchers = [
        field for field in _RULE_MATCHER_FIELDS
        if getattr(old.value, field) != getattr(new.value, field)
    ]
    if not changed_matchers:
        return

    qualifiers = _MATCHER_QUALIFIER_LEAVES.get(observed.platform, {})

    def _qualifies_a_stated_matcher(leaf: NativeLeaf) -> bool:
        """True when the leaf only spells out a matcher the target still states.

        The container survives the edit and the leaf with it.  When the target
        clears the matcher instead, the backend deletes that whole container and
        the patch route restores no opaque leaf, so the compensation would not put
        the qualifier back: that stays refused.
        """
        qualified, spellings = qualifiers.get(leaf[0], (None, frozenset()))
        return qualified is not None and leaf[1] in spellings \
            and bool(getattr(new.value, qualified))

    # A description is metadata.  Leaves below an unchanged action choice are not
    # matchers either: they qualify the action (a policer, a log flag) and stay on the
    # entry when a matcher moves, so they are neither refused here nor named as
    # matchers.  What is left is either the platform's ICMP matcher or something this
    # compiler cannot vouch for.
    semantic_paths = {
        path for path, value in observed.opaque_leaves
        if path != ("description",) and not (len(path) > 2 and path[0] == "action")
        and not _qualifies_a_stated_matcher((path, value))
    }
    icmp_prefix = _ICMP_MATCHER_PREFIX.get(observed.platform, ())
    icmp_paths = {path for path in semantic_paths
                  if icmp_prefix and path[:len(icmp_prefix)] == icmp_prefix}
    unknown_paths = semantic_paths - icmp_paths
    if unknown_paths:
        rendered = ", ".join("/".join(path) for path in sorted(unknown_paths))
        raise ValueError(
            f"modeled matcher edit would retain opaque native matcher(s) {rendered}; "
            "their compatibility cannot be proved")
    if icmp_paths and "protocol" in changed_matchers and new.value.protocol != "icmp":
        raise ValueError(
            "modeled protocol edit would retain an opaque ICMP matcher while the "
            f"target protocol is {new.value.protocol or 'unset'}")


def _ruleset_mutation(seat: RulesetSeat, old: MergedRuleset | None,
                      new: MergedRuleset | None, ctx_before: GraphContext,
                      ctx_after: GraphContext,
                      *, old_native: FirewallRulesetNativeValue | None = None,
                      carried_native: FirewallRulesetNativeValue | None = None,
                      ) -> NativeMutation:
    backend = backend_for((ctx_after if new else ctx_before).kind_of(seat.target))
    if backend is None:
        raise ValueError(f"no backend for {seat.target}")

    if old is None:
        if new is None or new.default_action is None:
            raise ValueError(
                f"ruleset {seat.name} default is undefined; it cannot be created")
        forward = (backend.firewall_ruleset(
            ruleset=seat.name, default_action=new.default_action),)
        if carried_native is not None:
            forward += _opaque_ruleset_lines(seat, carried_native, backend)
        rollback = (backend.delete_firewall_ruleset(ruleset=seat.name),)
        order = FILTERING_CONTAINER
        owners = new.owners
        reason = f"ruleset {seat.name} is present in the target graph"
    elif new is None:
        if old.default_action is None:
            raise ValueError(
                f"ruleset {seat.name} default is undefined; it cannot be restored")
        forward = (backend.delete_firewall_ruleset(ruleset=seat.name),)
        if old_native is None:
            raise ValueError(f"ruleset {seat.name} has no complete native preimage")
        rollback = _restore_ruleset(seat, old_native, backend)
        # Children are removed at FILTERING and applications retarget at their
        # binding bands; the parent must survive both.
        order = RULESET_RELEASE
        owners = old.owners
        reason = f"ruleset {seat.name} is absent from the target graph"
    else:
        if new.default_action is None:
            forward = (_delete_ruleset_default(ctx_after, seat),)
        else:
            forward = (backend.firewall_ruleset(
                ruleset=seat.name, default_action=new.default_action),)
        if old.default_action is None:
            rollback = (_delete_ruleset_default(ctx_before, seat),)
        else:
            rollback = (backend.firewall_ruleset(
                ruleset=seat.name, default_action=old.default_action),)
        order = FILTERING_CONTAINER
        owners = old.owners | new.owners
        reason = f"ruleset {seat.name} default action differs from the target graph"

    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("firewall-ruleset", (seat.name,)),
        forward=forward,
        rollback=rollback,
        reason=reason,
        order=order,
        provenance=owners,
    )


def _ruleset_mutations(before: dict[RulesetSeat, MergedRuleset],
                       after: dict[RulesetSeat, MergedRuleset],
                       before_rules: dict[RuleSeat, MergedRule],
                       ctx_before: GraphContext, ctx_after: GraphContext,
                       evidence: FirewallNativeEvidence,
                       ) -> list[NativeMutation]:
    mutations: list[NativeMutation] = []
    rekeys = _paired_rekeys(before, after)
    for seat in sorted(set(before) | set(after)):
        old = before.get(seat)
        new = after.get(seat)
        if old and new and old.default_action == new.default_action:
            continue
        owners = ((old.owners if old else frozenset())
                  | (new.owners if new else frozenset()))
        try:
            old_native = None
            carried_native = None
            if old is None:
                _require_evidence_platform(
                    seat.target, ctx_before, ctx_after, "firewall ruleset")
                _require_ruleset_identity(seat, ctx_before, ctx_after)
                _require_vacancy(seat, evidence.rulesets, "firewall ruleset")
                source_seat = rekeys.get(seat)
                if source_seat is not None:
                    _require_ruleset_identity(source_seat, ctx_before, ctx_after)
                    carried_native = _require_ruleset_preimage(
                        source_seat, before[source_seat], before_rules, evidence)
                    if source_seat in after:
                        # Another RDF owner took over the native name, so the source
                        # ruleset is not vacated: its opaque parent leaves belong to
                        # the ruleset that stays and cannot be attributed to the owner
                        # that moved.  Same rule as the rule-side rekey guard below.
                        if carried_native.opaque_leaves:
                            raise ValueError(
                                f"rekey source firewall ruleset {source_seat} stays "
                                "occupied by another owner; its opaque parent leaves "
                                "cannot be attributed to the owner that moved")
                        carried_native = None
            elif new is None:
                _require_evidence_platform(
                    seat.target, ctx_before, ctx_after, "firewall ruleset")
                _require_ruleset_identity(seat, ctx_before, ctx_after)
                old_native = _require_ruleset_preimage(
                    seat, old, before_rules, evidence)
                related_targets = [
                    candidate for candidate, record in after.items()
                    if candidate not in before and old.owners & record.owners
                ]
                if (old_native.opaque_leaves and related_targets
                        and seat not in rekeys.values()):
                    raise ValueError(
                        f"opaque parent leaves of firewall ruleset {seat} cannot be "
                        "correlated to one unique rekey target")
            elif seat in evidence.rulesets:
                observed = evidence.rulesets[seat]
                if observed is None or observed.default_action != old.default_action:
                    raise ValueError(
                        f"native firewall ruleset {seat} does not match the source graph")
            mutations.append(_ruleset_mutation(
                seat, old, new, ctx_before, ctx_after,
                old_native=old_native, carried_native=carried_native))
        except Exception as exc:
            raise PlanningFailure(
                owners, f"{type(exc).__name__}: {exc}") from exc
    return mutations


def _applications_naming_vacated_ruleset(
        seat: RulesetSeat, old: MergedRuleset, old_projection: Projection,
        new_projection: Projection, ctx_after: GraphContext) -> tuple[str, ...]:
    """Target applications which still resolve to a native seat being removed.

    Agent edits may name a ruleset by its native label instead of its RDF IRI. Such a
    literal is outside ``diff``'s reference closure: renaming the ruleset therefore
    produces a delete while the unchanged application keeps naming the old seat. IRI
    references are stale only when their ruleset individual was removed; a reference
    to a surviving, renamed individual correctly follows that identity to its new name.
    """
    removed_iris = {
        _expand(owner) for owner in old.owners
        if owner in old_projection.rulesets and owner not in new_projection.rulesets
    }
    applications: set[str] = set()
    for application, target in ctx_after.graph.subject_objects(APPLICATION_RULESET):
        names_label = isinstance(target, Literal) and str(target) == seat.name
        names_removed_iri = isinstance(target, URIRef) and target in removed_iris
        if not (names_label or names_removed_iri) or not isinstance(application, URIRef):
            continue
        iri = _short(str(application))
        try:
            owner = ctx_after.device_of(iri)
        except ValueError:
            owner = None
        if owner == seat.target:
            applications.add(iri)
    return tuple(sorted(applications))


def _patch_mutation(old: MergedRule, new: MergedRule,
                    ctx_before: GraphContext, ctx_after: GraphContext
                    ) -> NativeMutation:
    seat = old.seat
    backend = backend_for(ctx_after.kind_of(seat.target))
    if backend is None:
        raise ValueError(f"no backend for {seat.target}")
    emitter = FirewallRuleEmitter()
    old_fields, new_fields = old.value.fields(seat), new.value.fields(seat)
    forward = tuple(emitter._retract(backend, old_fields, new_fields)
                    + backend.firewall_rule(**new_fields))
    rollback = tuple(emitter._retract(backend, new_fields, old_fields)
                     + backend.firewall_rule(**old_fields))
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("firewall-rule", (seat.ruleset, str(seat.order))),
        forward=forward,
        rollback=rollback,
        reason=f"rule {seat.order} of {seat.ruleset} differs from the target graph",
        order=FILTERING,
        provenance=old.owners | new.owners,
    )


def _rule_mutations(before: dict[RuleSeat, MergedRule],
                    after: dict[RuleSeat, MergedRule],
                    ctx_before: GraphContext, ctx_after: GraphContext,
                    evidence: FirewallNativeEvidence,
                    ) -> list[NativeMutation]:
    # Provenance is diagnostic, not native state. An agent is free to replace RDF IRIs
    # while describing the same rule; owner-set churn at an equal seat/value is a true
    # native no-op and must not trigger a destructive rebuild.
    changed = {
        seat for seat in set(before) | set(after)
        if seat not in before or seat not in after
        or before[seat].value != after[seat].value
    }
    mutations: list[NativeMutation] = []

    # A stable graph owner at a stable native seat can be patched without deleting
    # opaque siblings.  Owner replacement/rekey is different: it changes which graph
    # object occupies the native seat, so it needs a complete observed preimage and is
    # handled in the compensated batch below.
    patchable = {
        seat for seat in changed
        if seat in before and seat in after
        and before[seat].owners == after[seat].owners
    }
    for seat in sorted(patchable):
        owners = before[seat].owners | after[seat].owners
        try:
            if seat in evidence.rules:
                observed = evidence.rules[seat]
                if observed is None or observed.value != before[seat].value:
                    raise ValueError(
                        f"native firewall rule {seat} does not match the source graph")
                _validate_stable_opaque_patch(
                    before[seat], after[seat], observed)
            elif (before[seat].value.action != after[seat].value.action
                  and {ctx_before.kind_of(seat.target), ctx_after.kind_of(seat.target)}
                  & SRL_KINDS):
                # On SR Linux ``action`` is a choice: switching it discards whatever
                # sat below the previous choice, which only a preimage can show.
                raise ValueError(
                    f"no complete native preimage for firewall rule {seat}; an SR Linux "
                    "action choice is switched only over proof of what lies below it")
            mutations.append(_patch_mutation(
                before[seat], after[seat], ctx_before, ctx_after))
        except Exception as exc:
            raise PlanningFailure(
                owners, f"{type(exc).__name__}: {exc}") from exc

    batched = changed - patchable
    rekeys = _paired_rekeys(before, after)
    by_target: dict[str, set[RuleSeat]] = defaultdict(set)
    for seat in batched:
        by_target[seat.target].add(seat)
    for target, seats in sorted(by_target.items()):
        source_only = sorted(
            seat for seat in seats if seat in before and seat not in after)
        target_only = sorted(
            seat for seat in seats if seat in after and seat not in before)
        overlapping = sorted(set(seats) - set(source_only) - set(target_only))
        ordered = sorted(seats)
        target_owners = frozenset(
            owner
            for seat in ordered
            for record in (before.get(seat), after.get(seat))
            if record is not None
            for owner in record.owners
        )
        backend = backend_for(ctx_after.kind_of(target)) or \
            backend_for(ctx_before.kind_of(target))
        if backend is None:
            raise PlanningFailure(target_owners, f"no backend for {target}")
        try:
            _require_evidence_platform(
                target, ctx_before, ctx_after, "firewall rule")
            native_preimages = {
                seat: _require_rule_preimage(seat, before[seat], evidence)
                for seat in source_only + overlapping
            }
            for seat in target_only:
                _require_vacancy(seat, evidence.rules, "firewall rule")
            destructive_sources = source_only + overlapping
            possible_targets = target_only + overlapping
            inverse_rekeys = {source: target for target, source in rekeys.items()}
            # A rekey whose source seat stays occupied by another owner at an equal
            # value is not a destructive source, so it has no preimage above; its
            # opaque leaves then belong to the native entry that stays, and cannot be
            # attributed to the owner that moved.
            for target_seat in possible_targets:
                source_seat = rekeys.get(target_seat)
                if source_seat is None or source_seat in native_preimages \
                        or source_seat.target != target:
                    continue
                staying = _require_rule_preimage(source_seat, before[source_seat], evidence)
                if staying.opaque_leaves:
                    raise ValueError(
                        f"rekey source firewall rule {source_seat} stays occupied at an "
                        "equal value by another owner; its opaque leaves cannot be "
                        "attributed to the owner that moved")
                native_preimages[source_seat] = staying
            for seat in destructive_sources:
                related_targets = [
                    candidate for candidate in possible_targets
                    if before[seat].owners & after[candidate].owners
                ]
                if (native_preimages[seat].opaque_leaves and related_targets
                        and seat not in inverse_rekeys):
                    raise ValueError(
                        f"opaque leaves of firewall rule {seat} cannot be correlated "
                        "to one unique rekey target")

            # A correlated rekey moves opaque siblings with the stable graph owner. An
            # unrelated replacement at the same native seat instead retains that
            # seat's siblings.  In either case matcher compatibility must be proved
            # before a whole-parent rebuild carries them into the target rule.
            for target_seat in possible_targets:
                source_seat = rekeys.get(
                    target_seat,
                    target_seat if target_seat in overlapping else None)
                if source_seat is not None:
                    _validate_stable_opaque_patch(
                        before[source_seat], after[target_seat],
                        native_preimages[source_seat])

            if target_only:
                forward: list[str] = []
                for seat in target_only:
                    forward.extend(backend.firewall_rule(
                        **after[seat].value.fields(seat)))
                    source_seat = rekeys.get(seat)
                    if source_seat is not None:
                        forward.extend(_opaque_rule_lines(
                            seat, native_preimages[source_seat], backend))
                rollback = [line for seat in reversed(target_only)
                            for line in backend.delete_firewall_rule(
                                ruleset=seat.ruleset, order=seat.order)]
                mutations.append(NativeMutation(
                    target=target,
                    seat=NativeSeat(
                        "firewall-rule-prepare-batch",
                        tuple(f"{seat.ruleset}/{seat.order}"
                              for seat in target_only)),
                    forward=tuple(forward),
                    rollback=tuple(rollback),
                    reason="prepare target-only firewall rule seats",
                    order=FILTERING,
                    provenance=frozenset(
                        owner for seat in target_only
                        for owner in after[seat].owners),
                ))

            if overlapping:
                forward = [line for seat in overlapping
                           for line in backend.delete_firewall_rule(
                               ruleset=seat.ruleset, order=seat.order)]
                for seat in overlapping:
                    forward.extend(backend.firewall_rule(
                        **after[seat].value.fields(seat)))
                    source_seat = rekeys.get(seat, seat)
                    forward.extend(_opaque_rule_lines(
                        seat, native_preimages[source_seat], backend))
                rollback = [line for seat in reversed(overlapping)
                            for line in backend.delete_firewall_rule(
                                ruleset=seat.ruleset, order=seat.order)]
                rollback.extend(
                    line for seat in overlapping
                    for line in _restore_rule(seat, native_preimages[seat], backend))
                mutations.append(NativeMutation(
                    target=target,
                    seat=NativeSeat(
                        "firewall-rule-replace-batch",
                        tuple(f"{seat.ruleset}/{seat.order}"
                              for seat in overlapping)),
                    forward=tuple(forward),
                    rollback=tuple(rollback),
                    reason="replace occupied firewall rule seats from native preimages",
                    order=FILTERING,
                    provenance=frozenset(
                        owner for seat in overlapping
                        for record in (before[seat], after[seat])
                        for owner in record.owners),
                ))

            if source_only:
                forward = [line for seat in source_only
                           for line in backend.delete_firewall_rule(
                               ruleset=seat.ruleset, order=seat.order)]
                rollback = [line for seat in source_only
                            for line in _restore_rule(
                                seat, native_preimages[seat], backend)]
                mutations.append(NativeMutation(
                    target=target,
                    seat=NativeSeat(
                        "firewall-rule-retire-batch",
                        tuple(f"{seat.ruleset}/{seat.order}"
                              for seat in source_only)),
                    forward=tuple(forward),
                    rollback=tuple(rollback),
                    reason="retire source-only firewall rule seats",
                    order=RULESET_RELEASE - 1,
                    provenance=frozenset(
                        owner for seat in source_only
                        for owner in before[seat].owners),
                ))
        except Exception as exc:
            raise PlanningFailure(
                target_owners, f"{type(exc).__name__}: {exc}") from exc
    return mutations


def _native_transition_claims(
        before_rules: dict[RuleSeat, MergedRule],
        after_rules: dict[RuleSeat, MergedRule],
        before_sets: dict[RulesetSeat, MergedRuleset],
        after_sets: dict[RulesetSeat, MergedRuleset],
        ) -> tuple[set[str], set[RulesetSeat]]:
    """Owners requiring device work and the rulesets whose state that work affects.

    RDF owner churn is deliberately excluded.  Two aliases describing an equal native
    seat and value are a device no-op; only the value projected onto the device decides
    whether a mutation needs provenance.
    """
    owners: set[str] = set()
    affected: set[RulesetSeat] = set()
    for seat in sorted(set(before_sets) | set(after_sets)):
        old, new = before_sets.get(seat), after_sets.get(seat)
        if old is not None and new is not None \
                and old.default_action == new.default_action:
            continue
        affected.add(seat)
        for record in (old, new):
            if record is not None:
                owners.update(record.owners)
    for seat in sorted(set(before_rules) | set(after_rules)):
        old, new = before_rules.get(seat), after_rules.get(seat)
        if old is not None and new is not None and old.value == new.value:
            continue
        affected.add(RulesetSeat(seat.target, seat.ruleset))
        for record in (old, new):
            if record is not None:
                owners.update(record.owners)
    return owners, affected


def _owner_is_native_noop(
        owner: str, old: Projection, new: Projection,
        old_rules: dict[RuleSeat, MergedRule],
        new_rules: dict[RuleSeat, MergedRule],
        old_sets: dict[RulesetSeat, MergedRuleset],
        new_sets: dict[RulesetSeat, MergedRuleset]) -> bool:
    """Prove that every native seat an RDF owner names is unchanged."""
    claims: list[bool] = []
    for projection in (old, new):
        rule = projection.rules.get(owner)
        if rule is not None:
            before, after = old_rules.get(rule.seat), new_rules.get(rule.seat)
            claims.append(before is not None and after is not None
                          and before.value == after.value)
        ruleset = projection.rulesets.get(owner)
        if ruleset is not None:
            before, after = old_sets.get(ruleset.seat), new_sets.get(ruleset.seat)
            claims.append(before is not None and after is not None
                          and before.default_action == after.default_action)
    return bool(claims) and all(claims)


def _classes_for(owner: str, old: Projection,
                 new: Projection) -> tuple[str, ...]:
    record = (new.rules.get(owner) or new.rulesets.get(owner)
              or old.rules.get(owner) or old.rulesets.get(owner))
    return record.classes if record is not None else ()


def _target_application_ruleset(
        change: Change, ctx_before: GraphContext, ctx_after: GraphContext,
        old: Projection, new: Projection,
        new_sets: dict[RulesetSeat, MergedRuleset],
        ) -> tuple[RulesetSeat | None, str | None]:
    """Resolve one target Hook/ZonePair reference to a device-local native seat."""
    individual = change.after
    if individual is None:
        return None, None
    try:
        target = ctx_after.device_of(individual.iri)
    except ValueError as exc:
        return None, f"{type(exc).__name__}: {exc}"
    if target is None:
        return None, f"no device owns target application {individual.iri}"

    references = individual.values(":policyUsesRuleset")
    if len(references) != 1:
        return None, (f"{individual.iri} states {len(references)} "
                      ":policyUsesRuleset values; one application consults one "
                      "native ruleset")
    reference = references[0]
    if reference.startswith(":") or reference.startswith("http"):
        referenced_owner = _short(reference)
        record = new.rulesets.get(referenced_owner)
        if record is None:
            return None, (f"{individual.iri} on {target} references {reference}, "
                          "which resolves to no target firewall ruleset")
        previous = old.rulesets.get(referenced_owner)
        if previous is not None and previous.seat.target != target:
            # A ruleset with no independent ownership follows the sole application
            # which makes it reachable.  That is how an SR Linux hook moves between
            # devices.  A newly added application, or an IRI whose device was already
            # recoverable without this application, must not steal that native object.
            followed_same_application = False
            if change.before is not None \
                    and referenced_owner not in ctx_before.inferred_devices:
                old_references = change.before.values(":policyUsesRuleset")
                try:
                    old_application_target = ctx_before.device_of(change.before.iri)
                except ValueError:
                    old_application_target = None
                followed_same_application = (
                    len(old_references) == 1
                    and _short(old_references[0]) == referenced_owner
                    and old_application_target == previous.seat.target
                )
            if not followed_same_application:
                return None, (f"{individual.iri} belongs to {target} but references "
                              f"ruleset {previous.seat.name!r} already owned by "
                              f"{previous.seat.target}; {target} cannot borrow another "
                              "device's ruleset")
        if record.seat.target != target:
            return None, (f"{individual.iri} belongs to {target} but references "
                          f"ruleset {record.seat.name!r} on {record.seat.target}; "
                          f"{target} cannot borrow another device's ruleset")
        seat = record.seat
    else:
        seat = RulesetSeat(target, reference)

    if seat not in new_sets:
        return None, (f"{individual.iri} on {target} names no unique native "
                      f"ruleset {seat.name!r} on that device")
    return seat, None


def _rule_reference_seats(owners: set[str], ctx: GraphContext,
                          projection: Projection) -> set[RulesetSeat]:
    """Best-effort parent seats for rules rejected before they could be projected."""
    individuals, _ignored = _individuals(ctx.graph)
    seats: set[RulesetSeat] = set()
    for owner in owners:
        individual = individuals.get(owner)
        if individual is None or RULE_CLASS not in individual.classes:
            continue
        try:
            rule_target = ctx.device_of(owner)
        except ValueError:
            rule_target = None
        for reference in individual.values(IN_RULESET):
            if reference.startswith(":") or reference.startswith("http"):
                record = projection.rulesets.get(_short(reference))
                if record is not None:
                    seats.add(record.seat)
                    continue
                label = ctx.interface_label(reference)
                try:
                    target = ctx.device_of(_short(reference))
                except ValueError:
                    target = None
                if label and (target or rule_target):
                    seats.add(RulesetSeat(target or rule_target, label))  # type: ignore[arg-type]
            elif rule_target is not None:
                seats.add(RulesetSeat(rule_target, reference))
    return seats


def reconcile_firewall(delta: Delta, ctx_before: GraphContext,
                       ctx_after: GraphContext,
                       *, evidence: FirewallNativeEvidence | None = None,
                       ) -> FirewallReconciliation:
    """Return the atomic firewall portion of a two-graph delta.

    Full rendering still uses the legacy emitters; it has no previous graph to
    reconcile.  For a real two-context delta every firewall/ruleset individual is
    handled here, including failures, so a rejected source half cannot leak a target
    install through the legacy path.
    """
    evidence = evidence or FirewallNativeEvidence()
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    old_individuals, _ignored = _individuals(ctx_before.graph)
    new_individuals, _ignored = _individuals(ctx_after.graph)
    old_base, old_base_issues, old_base_hooks, _old_chains = _base_chain_rulesets(
        ctx_before, old_individuals)
    new_base, new_base_issues, new_base_hooks, _new_chains = _base_chain_rulesets(
        ctx_after, new_individuals)
    unsafe_base = set(old_base_issues) | set(new_base_issues)
    delegated_rulesets = (old_base | new_base) - unsafe_base
    delegated_hooks = {
        hook for owner in delegated_rulesets
        for hook in old_base_hooks.get(owner, frozenset())
               | new_base_hooks.get(owner, frozenset())
    }
    all_firewall_claimed = {
        iri for iri, change in change_by_iri.items()
        if change.subject.classes & {RULE_CLASS, RULESET_CLASS}
    }
    firewall_claimed = all_firewall_claimed - delegated_rulesets
    application_changes = [
        change for change in delta.changes
        if (change.subject.classes & APPLICATION_CLASSES
            and change.subject.iri not in delegated_hooks)
    ]
    # Safe base-chain rulesets are deliberately delegated to the application
    # reconciler, but remain claimed here so the legacy named-ruleset emitter can
    # never reinterpret them.
    handled = set(all_firewall_claimed)
    if (not handled and not application_changes) or ctx_before is ctx_after:
        return FirewallReconciliation(set(), [], [])
    if not firewall_claimed and not application_changes:
        return FirewallReconciliation(handled, [], [])

    old, new = _project(ctx_before), _project(ctx_after)
    old_rules, old_rule_conflicts = _reduce_rules(old.rules)
    new_rules, new_rule_conflicts = _reduce_rules(new.rules)
    old_sets, old_set_conflicts = _reduce_rulesets(old.rulesets)
    new_sets, new_set_conflicts = _reduce_rulesets(new.rulesets)
    diagnostics: list[Unrepresentable] = []
    seen: set[tuple[str, str]] = set()
    diagnosed_owners: set[str] = set()

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        key = (owner, why)
        if key in seen:
            return
        seen.add(key)
        diagnosed_owners.add(owner)
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    for issue in old.issues + new.issues:
        if issue.owner in handled:
            report(issue.owner, issue.classes, issue.why)

    for projection in (old, new):
        for owner, record in projection.rules.items():
            if owner in handled and record.render_error:
                report(owner, record.classes, record.render_error)

    for seat, claims in old_rule_conflicts + new_rule_conflicts:
        owners = {claim.owner for claim in claims}
        if owners & handled:
            why = (f"rule {seat.order} of {seat.ruleset} on {seat.target} is described "
                   f"by {', '.join(sorted(owners))} with conflicting values; a position "
                   f"holds one rule")
            for claim in claims:
                report(claim.owner, claim.classes, why)
    for seat, claims in old_set_conflicts + new_set_conflicts:
        owners = {claim.owner for claim in claims}
        if owners & handled:
            why = (f"ruleset {seat.name} on {seat.target} is described by "
                   f"{', '.join(sorted(owners))} with conflicting defaults")
            for claim in claims:
                report(claim.owner, claim.classes, why)

    # A rule requires a unique, semantically complete native parent on each side used
    # for the transition.  Merely finding a named ruleset is insufficient: without its
    # terminal default, unmatched traffic has no graph-defined meaning.
    for projection, rules, rulesets in (
            (old, old_rules, old_sets), (new, new_rules, new_sets)):
        for seat, rule in rules.items():
            if base_chain_of(seat.ruleset) is not None:
                # Written straight into a VyOS built-in chain. Its parent is the
                # chain, which exists on the device whatever the graph says, and its
                # terminal action is the chain's default-action, or the platform's
                # accept when it has none: the application reconciler's seat.
                continue
            parent = RulesetSeat(seat.target, seat.ruleset)
            parent_record = rulesets.get(parent)
            relevant = bool(rule.owners & handled)
            if parent_record is not None:
                relevant = relevant or bool(parent_record.owners & handled)
            if not relevant:
                continue
            if parent not in rulesets:
                for owner in rule.owners:
                    record = projection.rules[owner]
                    report(owner, record.classes,
                           f"rule {seat.order} names no unique native ruleset "
                           f"{seat.ruleset!r} on {seat.target}")
            elif parent_record.default_action is None:
                for owner in rule.owners:
                    record = projection.rules[owner]
                    report(owner, record.classes,
                           f"rule {seat.order} belongs to ruleset {seat.ruleset!r} "
                           f"on {seat.target}, but that ruleset states no default "
                           f"action; unmatched traffic is undefined")

    # A base chain numbers its jumps and its own rules in one sequence: `forward filter
    # rule 10` is either a jump (a HookPolicy) or a rule, never both. Two graph facts
    # claiming one number would have the application and firewall halves write the
    # same native rule.
    for projection, ctx in ((old, ctx_before), (new, ctx_after)):
        jumps = {
            (record.seat.target,
             base_chain_container(chain=record.seat.chain, table=record.seat.table),
             record.seat.order): hook
            for hook, record in project_applications(ctx).records.items()
            if isinstance(record.seat, VyOSHookSeat)
        }
        for owner, record in projection.rules.items():
            hook = jumps.get((record.seat.target, record.seat.ruleset, record.seat.order))
            if hook is not None and (owner in handled or hook in change_by_iri):
                report(owner, record.classes,
                       f"rule {record.seat.order} of {record.seat.ruleset} on "
                       f"{record.seat.target} is also the jump {hook}; one rule number "
                       "of a base chain holds one rule")

    # Cross-target moves cannot be compensated safely by the current ANI executor: it
    # records rollback even for a failed group and does not identify committed groups.
    for owner in sorted(set(old.rules) & set(new.rules) & handled):
        before_record, after_record = old.rules[owner], new.rules[owner]
        if before_record.seat.target != after_record.seat.target:
            report(owner, after_record.classes,
                   f"{owner} moves from {before_record.seat.target} to "
                   f"{after_record.seat.target}; cross-device firewall transactions "
                   f"are not exactly compensable")
    for owner in sorted(set(old.rulesets) & set(new.rulesets) & handled):
        before_record, after_record = old.rulesets[owner], new.rulesets[owner]
        if before_record.seat.target != after_record.seat.target:
            report(owner, after_record.classes,
                   f"{owner} moves from {before_record.seat.target} to "
                   f"{after_record.seat.target}; cross-device firewall transactions "
                   f"are not exactly compensable")

    # RDF identity is not native identity.  Removing one IRI and adding another must
    # not disguise a cross-device transfer from the stable-owner check above.  There
    # is no sound way to correlate fresh IRIs after the caller also edits the rule, so
    # any source-only seat on one target plus a target-only seat on another is a
    # distributed transition.  Refusing is conservative, but unlike guessing it cannot
    # strand the network halfway between devices.
    removed_rules = {
        seat: record for seat, record in old_rules.items() if seat not in new_rules
    }
    added_rules = {
        seat: record for seat, record in new_rules.items() if seat not in old_rules
    }
    for old_seat, old_record in sorted(removed_rules.items()):
        for new_seat, new_record in sorted(added_rules.items()):
            if old_seat.target == new_seat.target:
                continue
            owners = old_record.owners | new_record.owners
            why = (f"a native rule is removed from {old_seat.target} while one is "
                   f"added to {new_seat.target} under changed RDF identity; "
                   f"cross-device firewall transactions are not exactly compensable")
            for owner in sorted(owners & handled):
                source = old.rules.get(owner) or new.rules[owner]
                report(owner, source.classes, why)

    removed_sets = {
        seat: record for seat, record in old_sets.items() if seat not in new_sets
    }
    added_sets = {
        seat: record for seat, record in new_sets.items() if seat not in old_sets
    }
    for old_seat, old_record in sorted(removed_sets.items()):
        for new_seat, new_record in sorted(added_sets.items()):
            if old_seat.target == new_seat.target:
                continue
            owners = old_record.owners | new_record.owners
            why = (f"a native ruleset is removed from {old_seat.target} while one is "
                   f"added to {new_seat.target} under changed RDF identity; "
                   f"cross-device firewall transactions are not exactly compensable")
            for owner in sorted(owners & handled):
                source = old.rulesets.get(owner) or new.rulesets[owner]
                report(owner, source.classes, why)

    for seat, old_record in sorted(removed_sets.items()):
        applications = _applications_naming_vacated_ruleset(
            seat, old_record, old, new, ctx_after)
        if not applications:
            continue
        why = (f"ruleset {seat.name} on {seat.target} is still referenced by target "
               f"application(s) {', '.join(applications)}; refusing to vacate the "
               f"native ruleset seat")
        # Projection can vacate a native seat while its RDF owner remains outside the
        # delta (lost inverse ownership, ignored factKind, ambiguous second device).
        # The surviving application is direct evidence that deleting the seat is wrong,
        # so this gate is the dependency itself, not incidental delta membership.
        for owner in sorted(old_record.owners):
            report(owner, old.rulesets[owner].classes, why)

    transition_owners, affected_rulesets = _native_transition_claims(
        old_rules, new_rules, old_sets, new_sets)

    # Resolve target applications independently of their legacy emitters.  In
    # particular, a label that exists only on another device is not a local ruleset,
    # and an IRI does not make a cross-device reference safe.
    application_seats: dict[str, RulesetSeat] = {}
    for change in application_changes:
        owner = change.subject.iri
        seat, issue = _target_application_ruleset(
            change, ctx_before, ctx_after, old, new, new_sets)
        if issue is not None:
            handled.add(owner)
            report(owner, tuple(sorted(change.subject.classes)), issue)
        elif seat is not None:
            application_seats[owner] = seat

    # An application-only delta does not authorize the firewall reconciler to move a
    # ruleset merely because inverse ownership follows that application.  Invalid
    # applications above are still claimed and blocked; valid ones stay on their
    # dedicated legacy emitter path.
    if not firewall_claimed:
        return FirewallReconciliation(handled, [], diagnostics)

    def withhold() -> FirewallReconciliation:
        """Close every claimed/dependent path when firewall preflight fails."""
        roots = tuple(sorted(diagnosed_owners))
        affected = set(affected_rulesets)
        affected.update(_rule_reference_seats(
            diagnosed_owners, ctx_before, old))
        affected.update(_rule_reference_seats(
            diagnosed_owners, ctx_after, new))

        for change in application_changes:
            owner = change.subject.iri
            seat = application_seats.get(owner)
            if owner in diagnosed_owners or seat not in affected:
                continue
            handled.add(owner)
            report(
                owner, tuple(sorted(change.subject.classes)),
                f"application of ruleset {seat.name!r} on {seat.target} is withheld "
                "because that ruleset's firewall transaction failed preflight")

        cause = ", ".join(roots) if roots else "another claimed firewall change"
        for owner in sorted((transition_owners & firewall_claimed)
                            - diagnosed_owners):
            report(
                owner, _classes_for(owner, old, new),
                f"firewall transaction is withheld because {cause} failed preflight; "
                "this otherwise representable native transition was not emitted")

        # This is an internal completeness guard, surfaced as data rather than allowing
        # the legacy emitter to reinterpret an object the reconciler already claimed.
        for owner in sorted(firewall_claimed - diagnosed_owners):
            if _owner_is_native_noop(
                    owner, old, new, old_rules, new_rules, old_sets, new_sets):
                continue
            report(
                owner, _classes_for(owner, old, new),
                "firewall reconciler claimed this change but could prove neither an "
                "unchanged native seat nor a compensable native transition")
        return FirewallReconciliation(handled, [], diagnostics)

    if diagnostics:
        return withhold()

    try:
        mutations = _ruleset_mutations(
            old_sets, new_sets, old_rules, ctx_before, ctx_after, evidence)
        mutations.extend(_rule_mutations(
            old_rules, new_rules, ctx_before, ctx_after, evidence))
    except PlanningFailure as exc:
        # Rendering is preflighted as one firewall transaction. Withholding every
        # firewall mutation prevents a representable target half escaping when its
        # source/parent/rollback half is not.
        for owner in sorted(exc.owners):
            record = (new.rules.get(owner) or new.rulesets.get(owner)
                      or old.rules.get(owner) or old.rulesets.get(owner))
            if record is not None:
                report(owner, record.classes, str(exc))
        return withhold()

    mutation_owners = {
        owner for mutation in mutations for owner in mutation.provenance
    }
    for owner in sorted((transition_owners & firewall_claimed) - mutation_owners):
        report(
            owner, _classes_for(owner, old, new),
            "native firewall state changes, but no planned mutation carries this "
            "claimed IRI as provenance")
    for owner in sorted(firewall_claimed - mutation_owners - diagnosed_owners):
        if _owner_is_native_noop(
                owner, old, new, old_rules, new_rules, old_sets, new_sets):
            continue
        report(
            owner, _classes_for(owner, old, new),
            "firewall reconciler claimed this change but produced neither mutation "
            "provenance nor a proven native no-op")
    if diagnostics:
        return withhold()
    return FirewallReconciliation(handled, mutations, [])


__all__ = [
    "FirewallNativeEvidence",
    "FirewallRuleNativeValue",
    "FirewallRulesetNativeValue",
    "FirewallReconciliation",
    "NativeLeaf",
    "NativeLeaves",
    "RuleSeat",
    "RuleValue",
    "RulesetSeat",
    "reconcile_firewall",
]
