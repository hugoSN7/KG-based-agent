from __future__ import annotations

from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any


@dataclass
class Finding:
    severity: str
    rule_id: str
    message: str
    evidence: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Counterexample:
    rule_id: str
    description: str
    model: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationResult:
    findings: list[Finding] = field(default_factory=list)
    counterexamples: list[Counterexample] = field(default_factory=list)
    passed_checks: int = 0
    # analysis["fol"]: the first-order run (translation, roles, per-rule
    # formulas and verdicts); analysis["hld_compliance"]: its HLD part.
    analysis: dict[str, Any] = field(default_factory=dict)

    def add_finding(
        self,
        severity: str,
        rule_id: str,
        message: str,
        evidence: list[dict[str, str]] | None = None,
    ) -> None:
        self.findings.append(
            Finding(
                severity=severity,
                rule_id=rule_id,
                message=message,
                evidence=evidence or [],
            )
        )

    def add_counterexample(
        self, rule_id: str, description: str, model: dict[str, Any]
    ) -> None:
        self.counterexamples.append(Counterexample(rule_id, description, model))

    def pass_check(self, count: int = 1) -> None:
        self.passed_checks += count


@dataclass
class KnowledgeFacts:
    kg_dir: str
    files: list[str]
    triples_count: int
    vocabulary_namespace: str
    labels: dict[str, str]
    types: dict[str, list[str]]
    physical_chassis: dict[str, dict[str, Any]]
    os_instances: dict[str, dict[str, Any]]
    l1_interfaces: dict[str, dict[str, Any]]
    l2_interfaces: dict[str, dict[str, Any]]
    l3_interfaces: dict[str, dict[str, Any]]
    l3_addresses: dict[str, dict[str, Any]]
    subnets: dict[str, dict[str, Any]]
    routes: dict[str, dict[str, Any]]
    routing_tables: dict[str, dict[str, Any]]
    security_zones: dict[str, dict[str, Any]]
    firewall_rules: dict[str, dict[str, Any]]
    nat_rules: dict[str, dict[str, Any]]
    qos_rules: dict[str, dict[str, Any]]
    vlans: dict[str, dict[str, Any]]
    mlags: dict[str, dict[str, Any]]
    mlag_domains: dict[str, dict[str, Any]]
    nat_actions: dict[str, dict[str, Any]]
    dhcp_pools: dict[str, dict[str, Any]]
    dhcp_services: dict[str, dict[str, Any]]
    discriminants: dict[str, dict[str, Any]]
    priorities: dict[str, dict[str, Any]]
    transmit_rates: dict[str, dict[str, Any]]
    shaping_rates: dict[str, dict[str, Any]]
    # PortObject -> port_spec ("80", or "0-65535" for every port).
    port_objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    # HookPolicy -> where it applies, its chain, table, order and ruleset.
    hook_policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    # factKind per entity (configuration / observed / deployment-default), so a
    # verdict can say whether it rests on configured or observed facts.
    fact_kinds: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # ------------------------------------------------------------------ #
    # Structural lookups. Each correspondence is defined here once and
    # computed once; every other module reads it from the facts.
    # ------------------------------------------------------------------ #
    @cached_property
    def device_of_os(self) -> dict[str, str]:
        """OS instance -> chassis it is hosted on (hostedOn)."""
        return {
            os_name: data["hosted_on"][0]
            for os_name, data in self.os_instances.items()
            if data.get("hosted_on")
        }

    @cached_property
    def device_of_l1(self) -> dict[str, str]:
        """L1 port -> chassis (belongsTo)."""
        return {
            l1: data["belongs_to"][0]
            for l1, data in self.l1_interfaces.items()
            if data.get("belongs_to")
        }

    @cached_property
    def device_of_l3(self) -> dict[str, str]:
        """L3 interface -> chassis, through its managing OS (l3ManagedBy)."""
        return self._device_via_os(self.l3_interfaces, "l3_managed_by")

    def _device_via_os(self, interfaces: dict[str, dict[str, Any]], key: str) -> dict[str, str]:
        return {
            name: self.device_of_os[data[key][0]]
            for name, data in interfaces.items()
            if data.get(key) and data[key][0] in self.device_of_os
        }

    @cached_property
    def device_of_route(self) -> dict[str, str]:
        """Route -> chassis, through its table's OS (routePartOfTable, routingConfiguredOn)."""
        devices: dict[str, str] = {}
        for route, data in self.routes.items():
            table = (data.get("route_part_of_table") or [None])[0]
            os_name = (self.routing_tables.get(table, {}).get("routing_configured_on") or [None])[0] if table else None
            if os_name in self.device_of_os:
                devices[route] = self.device_of_os[os_name]
        return devices
