from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .catalog import EVALUATED_RULE_IDS, FOL_RULE_IDS, RULES, SEVERITY_RANK
from .model import KnowledgeFacts, ValidationResult


def write_reports(out_dir: Path, facts: KnowledgeFacts, result: ValidationResult) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    checks = build_checks(result)
    _write_json(out_dir / "facts.json", facts.to_dict())
    _write_json(out_dir / "checks.json", checks)
    _write_json(out_dir / "findings.json", [finding.to_dict() for finding in result.findings])
    _write_json(out_dir / "counterexamples.json", [item.to_dict() for item in result.counterexamples])
    if result.analysis.get("fol"):
        _write_json(out_dir / "fol_results.json", result.analysis["fol"])
    if result.analysis.get("hld_compliance"):
        _write_json(out_dir / "hld_compliance.json", result.analysis["hld_compliance"])
    (out_dir / "summary.md").write_text(_render_summary(facts, result, checks), encoding="utf-8")
    (out_dir / "REPORT.md").write_text(_render_report_en(facts, result, checks), encoding="utf-8")
    (out_dir / "REPORT_KO.md").write_text(_render_report_ko(facts, result, checks), encoding="utf-8")
    (out_dir / "missing_kg_requirements.md").write_text(
        _render_missing_requirements(result), encoding="utf-8"
    )


def severity_counts(result: ValidationResult) -> Counter[str]:
    counts: Counter[str] = Counter(finding.severity for finding in result.findings)
    for severity in ("error", "fail", "warn", "unknown", "info"):
        counts.setdefault(severity, 0)
    return counts


def build_checks(result: ValidationResult) -> list[dict[str, Any]]:
    by_rule: dict[str, list[Any]] = defaultdict(list)
    for finding in result.findings:
        by_rule[finding.rule_id].append(finding)
    # A first-order rule has the status Z3 gave it, and no check when it was
    # not decided (--only, an inconsistent theory): not deciding is not passing.
    decided = result.analysis.get("fol", {}).get("rules", {})
    skipped = set(FOL_RULE_IDS) - set(decided)
    rule_ids = sorted((set(RULES) | EVALUATED_RULE_IDS | set(by_rule)) - skipped)
    checks: list[dict[str, Any]] = []
    for rule_id in rule_ids:
        findings = by_rule.get(rule_id, [])
        status = "pass"
        if rule_id in decided:
            status = decided[rule_id]["status"]
        elif findings:
            status = max(findings, key=lambda item: SEVERITY_RANK.get(item.severity, -1)).severity
        metadata = RULES.get(rule_id, {})
        checks.append(
            {
                "rule_id": rule_id,
                "status": status,
                "category": metadata.get("category", _category(rule_id)),
                "title": metadata.get("title", rule_id.replace("_", " ").title()),
                "title_ko": metadata.get("title_ko", _rule_title_ko(rule_id)),
                "method_ko": metadata.get("method_ko", _default_method_ko(rule_id)),
                "finding_count": len(findings),
                "findings": [finding.to_dict() for finding in findings],
            }
        )
    return checks


def _category(rule_id: str) -> str:
    return {
        "TOPO": "Topology",
        "MAP": "Interface mapping",
        "IP": "IP/MLAG",
        "ROUTE": "Routing",
        "FW": "Firewall",
        "NAT": "NAT",
        "QOS": "QoS",
        "DHCP": "DHCP",
        "DP": "Dataplane",
        "HLD": "HLD compliance",
    }.get(rule_id.split("_", 1)[0], "General")


def _rule_title_ko(rule_id: str) -> str:
    words = {
        "TOPO": "토폴로지", "MAP": "인터페이스 매핑", "IP": "IP", "ROUTE": "라우팅",
        "FW": "방화벽", "NAT": "NAT", "QOS": "QoS", "DHCP": "DHCP", "DP": "데이터플레인",
        "L1": "L1", "L2": "L2", "L3": "L3", "MISSING": "누락", "UNKNOWN": "알 수 없는",
        "INVALID": "잘못된", "MULTIPLE": "다중", "DUPLICATE": "중복", "OWNER": "소유 장비",
        "MANAGER": "관리 OS", "PEER": "상대 포트", "SELF": "자기 연결", "LINK": "링크",
        "ASYMMETRIC": "비대칭", "SAME": "동일", "CHASSIS": "섀시", "ATTACHMENT": "연결",
        "INTERFACE": "인터페이스", "ADDRESS": "주소", "SUBNET": "서브넷", "MEMBERSHIP": "소속 관계",
        "ASSIGNMENT": "할당", "TABLE": "테이블", "TARGET": "목적지", "NEXT": "다음",
        "HOP": "홉", "UNREACHABLE": "도달 불가", "EXIT": "출구", "FORWARDING": "포워딩",
        "HINT": "정보", "FROM": "출발", "TO": "도착", "ZONE": "존", "ACTION": "동작",
        "ORDER": "순서", "POLICY": "정책", "CONFLICT": "충돌", "BROAD": "광범위",
        "PERMIT": "허용", "SHADOWS": "가림", "SPECIFIC": "구체 규칙", "REQUIRED": "필수",
        "FIELD": "필드", "TYPE": "타입", "ACTIVATION": "적용", "DISCRIMINANT": "분류 조건",
        "PRIORITY": "우선순위", "TRANSMIT": "전송", "RATE": "비율", "SHAPING": "셰이핑",
        "PERCENT": "백분율", "SUM": "합계", "EXCEEDS": "초과", "REMAINDER": "잔여",
        "SERVICE": "서비스", "POOL": "풀", "RANGE": "범위", "REVERSED": "역전",
        "STATIC": "정적", "COLLISION": "충돌", "GATEWAY": "게이트웨이", "DYNAMIC": "동적",
        "DNS": "DNS", "LOCAL": "로컬", "OVERLAP": "중첩", "INCOMPLETE": "불완전",
        "DEPENDENT": "의존", "RULE": "규칙", "SHADOWED": "가려짐", "FIRST": "첫 번째",
        "MATCH": "매칭", "EXPLICIT": "명시적", "TOPOLOGY": "토폴로지", "SINGLE": "단일",
        "FAILURE": "장애", "BASELINE": "기준 상태", "VLAN": "VLAN", "DISCONTINUITY": "단절",
        "EFFECTIVE": "실제", "PATH": "경로", "MLAG": "MLAG", "SHARED": "공유",
        "REACHABILITY": "도달성", "OR": "또는", "ANY": "any", "IN": "내부",
    }
    return " ".join(words.get(token, token.lower()) for token in rule_id.split("_"))


def _default_method_ko(rule_id: str) -> str:
    prefix = rule_id.split("_", 1)[0]
    return {
        "TOPO": "각 L1 인터페이스의 belongsTo와 isWiredTo 집합을 비교해 소유자 수, peer 수, 역방향 관계를 검사한다.",
        "MAP": "L2와 L3 관계를 L1 포트 및 관리 OS까지 역추적해 동일한 chassis 소유 경로인지 검사한다.",
        "IP": "IP와 CIDR을 정수 네트워크로 파싱하고 attachment 및 subnet 포함 관계를 계산한다.",
        "ROUTE": "route table 소유자, target prefix, next-hop 주소와 connected subnet을 함께 대조한다.",
        "FW": "first-match 의미를 1차 논리 정의(Match, FirstMatch, Accepts)로 쓰고, 모든 패킷에 대한 양화(∀h)를 포함한 공식을 Z3가 판정한다.",
        "NAT": "NAT type/action과 source·destination subnet 및 zone 참조가 실제 KG 객체로 연결되는지 검사한다.",
        "QOS": "QoS 적용 대상, 분류 조건, 우선순위, 전송률과 shaper 참조를 따라 값과 자원 제약을 검사한다.",
        "DHCP": "pool의 subnet별 low/high, gateway, DNS를 IP 구간으로 결합해 범위와 충돌을 검사한다.",
        "DP": "KG와 온톨로지를 1차 논리 이론으로 번역하고, 경로와 연결성을 유한 영역 위의 유계 전개(bounded unrolling)로 표현한 공식을 Z3가 판정한다.",
        "HLD": "역할(방화벽, 사용자 집단, DMZ, 관리망)을 1차 논리 정의로 도출하고, 규칙을 닫힌 공식으로 작성해 Z3가 KG 이론에 대해 판정한다.",
    }.get(prefix, "관련 KG 사실을 정규화한 뒤 규칙의 제약 조건을 검사한다.")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(_jsonable(value), indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    return value


def _fact_counts(facts: KnowledgeFacts) -> dict[str, int]:
    return {
        "physical chassis": len(facts.physical_chassis),
        "L1 interfaces": len(facts.l1_interfaces),
        "L2 interfaces": len(facts.l2_interfaces),
        "L3 interfaces": len(facts.l3_interfaces),
        "L3 addresses": len(facts.l3_addresses),
        "subnets": len(facts.subnets),
        "routes": len(facts.routes),
        "firewall rules": len(facts.firewall_rules),
        "NAT rules": len(facts.nat_rules),
        "QoS rules": len(facts.qos_rules),
        "DHCP pools": len(facts.dhcp_pools),
        "VLANs": len(facts.vlans),
        "MLAG IDs": len(facts.mlags),
    }


def _render_summary(
    facts: KnowledgeFacts, result: ValidationResult, checks: list[dict[str, Any]]
) -> str:
    counts = severity_counts(result)
    status_counts = Counter(check["status"] for check in checks)
    lines = [
        "# New-KG Formal Verification Summary",
        "",
        "## Result",
        "",
        f"- Rule groups: {len(checks)} ({status_counts['pass']} PASS, {status_counts['fail']} FAIL, {status_counts['warn']} WARN, {status_counts['unknown']} UNKNOWN, {status_counts['info']} INFO, {status_counts['error']} ERROR)",
        f"- Finding instances: {counts['fail']} failures, {counts['warn']} warnings, {counts['unknown']} unknowns, {counts['info']} informational, {counts['error']} undecided (solver errors)",
        f"- Passed instance-level checks: {result.passed_checks}",
        f"- Counterexamples: {len(result.counterexamples)}",
        "",
        "## Input",
        "",
        f"- KG directory: `{facts.kg_dir}`",
        f"- Namespace: `{facts.vocabulary_namespace}`",
        f"- TTL files: {len(facts.files)}",
        f"- RDF triples: {facts.triples_count}",
        "- Topology policy: explicit `isWiredTo` links only; no inferred links",
        "",
        "## Extracted Facts",
        "",
    ]
    lines.extend(f"- {name}: {count}" for name, count in _fact_counts(facts).items())
    fol = result.analysis.get("fol")
    if fol:
        translation = fol["translation"]
        theory = translation["theory"]
        lines.extend([
            "",
            "## First-Order Verification (KG -> OWL -> FOL -> Z3)",
            "",
            f"- Ontologies of the import closure: {', '.join(translation['ontology']['ontologies']) or 'none'}",
            f"- Theory: {theory['individuals']} individuals, {theory['facts']} facts, {theory['axioms']} completion axioms; consistent: {fol['consistent']}",
            f"- Ontology axioms checked against the closed model: {sum(translation['integrity_constraints_checked'].values())} integrity constraints; Horn axioms violated: {len(translation['horn_axioms_violated'])}",
            f"- Time: {', '.join(f'{k} {v} s' for k, v in fol['seconds'].items())}",
            "- Formulas, verdicts and counterexamples: `fol/formulas.md`; replayable SMT-LIB: `fol/theory.smt2`, `fol/queries/`",
        ])
    roles = result.analysis.get("hld_compliance", {}).get("roles")
    if roles:
        lines.extend(["", "## HLD Compliance: Roles Derived from the KG (by Z3)", ""])
        lines.extend(
            [
                f"- User Services firewall: `{roles.get('user_services_firewall')}`",
                f"- DMZ/Internet firewall: `{roles.get('dmz_internet_firewall')}`",
                f"- Population VLANs: {', '.join(roles.get('population_vlans', [])) or 'none'}",
                f"- Population subnets: {', '.join(roles.get('population_subnets', [])) or 'none'}",
                f"- DMZ subnets: {', '.join(roles.get('dmz_subnets', [])) or 'none'}",
                f"- Management subnets: {', '.join(roles.get('management_subnets', [])) or 'none'}",
                f"- Inter-firewall subnets: {', '.join(roles.get('inter_firewall_subnets', [])) or 'none'}",
                "- Per-rule formulas, facts used (unsat cores) and witnesses: `hld_compliance.json`",
            ]
        )
    lines.extend(["", "## Rule Results", ""])
    for check in sorted(checks, key=lambda item: (-SEVERITY_RANK[item["status"]], item["rule_id"])):
        lines.append(f"- **{check['status'].upper()}** `{check['rule_id']}`: {check['title']} ({check['finding_count']} finding(s))")
    lines.extend(["", "See `REPORT.md` for interpretation and `REPORT_KO.md` for the detailed Korean explanation.", ""])
    return "\n".join(lines)


def _render_report_en(
    facts: KnowledgeFacts, result: ValidationResult, checks: list[dict[str, Any]]
) -> str:
    counts = severity_counts(result)
    links = sum(len(v.get("wired_to") or []) for v in facts.l1_interfaces.values()) // 2
    unwired = _unwired_ports(result)
    lines = [
        "# Formal Verification of the Current Network KG",
        "",
        "## Purpose and model boundary",
        "",
        "This verifier asks whether the network represented by the KG is structurally coherent and whether its derived forwarding and policy behavior satisfies global constraints. It does not use the Containerlab ground truth or runtime observations. The KG and the ontology it imports are translated into a first-order theory (closed world: what the KG does not state is false), and every rule of `kgfv/rules` is a first-order formula that Z3 decides against it.",
        "",
        f"The input contains {len(facts.files)} Turtle files and {facts.triples_count} RDF triples. Vocabulary discovery selected `{facts.vocabulary_namespace}` and extracted a model of {len(facts.physical_chassis)} devices and {links} explicit physical link(s); extraction therefore did not silently pass with an empty model.",
        "",
        "## Result overview",
        "",
        f"The run produced {counts['fail']} failure, {counts['warn']} warning, {counts['unknown']} unknown, {counts['info']} informational and {counts['error']} undecided finding instances, plus {len(result.counterexamples)} concrete counterexamples.",
        "",
        "`FAIL` is a violation Z3 exhibits a counterexample for, `WARN` a violation of a rule whose severity is a warning, `INFO` a rule that does not apply (a role the KG does not define) or an accepted special semantics, and `ERROR` a clause the solver could not decide. `UNKNOWN` remains only in the structural checks of `validators.py`: under the closed world the first-order rules are decided.",
        "",
        "## Verification results",
        "",
    ]
    for check in sorted(checks, key=lambda item: (-SEVERITY_RANK[item["status"]], item["rule_id"])):
        lines.extend([f"### {check['status'].upper()} `{check['rule_id']}` - {check['title']}", ""])
        if not check["findings"]:
            lines.extend(["No violating witness was found in the modeled scope.", ""])
            continue
        for finding in check["findings"]:
            lines.append(f"- {finding['message']}")
            if finding["evidence"]:
                lines.append("  Evidence: " + "; ".join(_triple_text(item) for item in finding["evidence"]))
        lines.append("")
    limitation = (
        f"{unwired} active L1 interface(s) have no `isWiredTo` peer; under the closed world they are uncabled, which the topology rules report. "
        if unwired
        else ""
    )
    lines.extend(["## Limitations", "", limitation + "Closed world: a missing default action, policy or cable is read as its absence (a refusal, no link), never as an unknown. See SEMANTICS.md.", ""])
    return "\n".join(lines)


def _render_report_ko(
    facts: KnowledgeFacts, result: ValidationResult, checks: list[dict[str, Any]]
) -> str:
    counts = severity_counts(result)
    loops = [cx.model for cx in result.counterexamples if cx.rule_id == "DP_FORWARDING_LOOP"]
    links = sum(len(v.get("wired_to") or []) for v in facts.l1_interfaces.values()) // 2
    unwired = _unwired_ports(result)
    shared = sum(1 for f in result.findings if f.rule_id == "IP_MLAG_SHARED_ADDRESS")
    conclusions = [f"MLAG 공유 주소 {shared}개는 공통 MLAG ID를 통해 정상 판정된다."] if shared else []
    conclusions.append(
        f"FIB 수준 포워딩 루프가 {len(loops)}개 발견되었다 (목적지 예 `{loops[0].get('x')}`)."
        if loops
        else "discard route를 포함한 route-table 의미에서 FIB 수준 포워딩 루프는 발견되지 않았다."
    )
    if unwired:
        conclusions.append(
            f"peer가 명시되지 않은 활성 L1 포트가 {unwired}개 있다. 닫힌 세계 가정에서 이 포트들은 연결되지 않은 것으로 판정된다."
        )
    lines = [
        "# 새 지식그래프 기반 고수준 형식검증 상세 보고서",
        "",
        "## 1. 이 보고서가 검증하는 것",
        "",
        "이 검증은 Turtle 파일의 문법만 확인하는 작업이 아니다. KG에 기록된 장비, 인터페이스, IP, route, VLAN, 방화벽, NAT, DHCP, QoS 관계를 네트워크 모델로 다시 구성한 뒤, 그 모델이 만들어 내는 전체 동작을 계산한다.",
        "",
        "예를 들어 `Route A의 next-hop이 존재한다`는 한 개체의 모양 검사다. 반면 `어떤 목적지로 가는 패킷이 두 방화벽 사이를 계속 순환하는가`는 여러 route와 longest-prefix match를 반복 적용해야 발견할 수 있는 전역 속성이다. 후자가 이번 연구에서 말하는 고수준 형식검증의 핵심이다.",
        "",
        "이번 분석은 Ground Truth 설정이나 Containerlab 실행 결과를 정답으로 사용하지 않았다. 오직 현재 KG에 명시된 사실만 사용했으며, 물리 링크도 `isWiredTo`로 직접 기록된 것만 사용했다.",
        "",
        "## 2. 입력과 추출 검증",
        "",
        f"- 입력 파일: {len(facts.files)}개 TTL",
        f"- RDF triple: {facts.triples_count}개",
        f"- 자동 탐지 namespace: `{facts.vocabulary_namespace}`",
    ]
    lines.extend(f"- {name}: {count}개" for name, count in _fact_counts(facts).items())
    lines.extend([
        "",
        "이 수량 확인은 단순 통계가 아니라 검증기의 안전장치다. 이전 검증기는 옛 namespace를 고정 사용해 새 KG에서 장비와 인터페이스를 0개 추출했지만 오류 없이 통과했다. 새 검증기는 namespace를 자동 탐지하고, 핵심 네트워크 엔티티가 0개이면 즉시 실행을 중단한다.",
        "",
        "## 3. 판정 등급",
        "",
        "- **FAIL**: 현재 KG 사실만으로 실제 위반 반례가 만들어졌다.",
        "- **WARN**: 위험하거나 특정 의미 해석에서 위반이지만, 무조건 오류라고 단정할 수 없다.",
        "- **UNKNOWN**: KG에 필요한 관계가 없어 참/거짓을 증명할 수 없다.",
        "- **INFO**: 특수하지만 의도된 의미를 확인했다. MLAG 공유 IP가 대표적이다.",
        "- **PASS**: 해당 검사의 분석 범위에서 위반 반례를 찾지 못했다.",
        "",
        "## 4. 전체 결과 요약",
        "",
        f"- 실패 finding: {counts['fail']}개",
        f"- 경고 finding: {counts['warn']}개",
        f"- 정보 부족 finding: {counts['unknown']}개",
        f"- 정상 특수 의미 finding: {counts['info']}개",
        f"- 생성된 반례: {len(result.counterexamples)}개",
        f"- 판정 불가(solver 오류) finding: {counts['error']}개",
        f"- 명시적 물리 링크: {links}개",
        f"- peer가 명시되지 않은 활성 L1 포트: {unwired}개",
        "",
        "중요한 결론:",
        "",
        *[f"- {c}" for c in conclusions],
        "",
        "## 5. 변환 및 제약식 예시",
        "",
        "### 5.1 RDF에서 정규화된 사실로",
        "",
        "하나의 L3Address가 `ipAttachedTo`로 두 SVI에 연결되면 `이 IP의 attachment 집합은 두 SVI`라는 사실이 된다. 검증기는 각 SVI를 L2 Port-Channel까지 역추적하고 두 경로에 공통 MLAG ID가 있는지 계산한다.",
        "",
        "### 5.2 KG에서 1차 논리 이론으로",
        "",
        "KG와 온톨로지(OWL)는 1차 논리 이론으로 번역된다. 개체는 유한 sort `Ind`의 원소, 클래스는 단항 술어, 속성은 이항 관계가 되며, 닫힌 세계 가정에 따라 각 술어는 Clark completion으로 정의된다. IP와 prefix는 32-bit bit-vector로 해석된다.",
        "",
        "### 5.3 규칙에서 Z3 판정으로",
        "",
        "각 규칙은 닫힌 1차 논리 공식 φ이다. Z3는 이론 Δ와 ¬φ를 함께 풀어 UNSAT이면 PASS(증명), SAT이면 반례(개체와 패킷)를 돌려준다. longest-prefix match, first-match 방화벽 정책, NAT, 경로 전개는 모두 이름 붙은 1차 논리 정의이다.",
        "",
        "## 6. 검사별 상세 결과",
        "",
    ])

    for index, check in enumerate(sorted(checks, key=lambda item: (-SEVERITY_RANK[item["status"]], item["rule_id"])), start=1):
        lines.extend([
            f"### 6.{index} {check['title_ko']} (`{check['rule_id']}`)",
            "",
            f"1. **무엇을 검증하는가:** {check['title_ko']}에 위반되는 네트워크 상태가 존재하는지 검사한다.",
            "",
            "2. **왜 필요한가:** 한 엔티티가 올바르게 생겼더라도 여러 장비와 정책을 결합했을 때 전역 오류가 발생할 수 있기 때문이다.",
            "",
            "3. **사용한 KG 정보:** 아래 evidence에 표시된 엔티티와 관계를 사용한다. finding이 없으면 해당 규칙에 필요한 정규화 사실 전체를 검사했다.",
            "",
            f"4. **계산 방법:** {check['method_ko']}",
            "",
            f"5. **실제 결과:** **{check['status'].upper()}**, finding {check['finding_count']}개.",
            "",
        ])
        if check["findings"]:
            for finding in check["findings"]:
                lines.append(f"- {_finding_ko(finding)}")
                for ev in finding.get("evidence", []):
                    lines.append(f"  - 근거 관계(원본 triple 또는 계산 결과): `{_triple_text(ev)}`")
        else:
            lines.append("- 분석 범위에서 이 규칙을 위반하는 반례가 발견되지 않았다.")
        lines.extend([
            "",
            f"6. **판정 해석:** {_status_interpretation(check['status'])}",
            "",
            f"7. **KG 개선 방향:** {_improvement(check['rule_id'])}",
            "",
        ])

    lines.extend([
        "## 7. 포워딩 루프를 단계별로 해석",
        "",
    ])
    if loops:
        for loop in loops:
            destination, cycle, routes = loop_view(loop)
            lines.extend([
                f"- 대표 목적지 `{destination}`: `{' -> '.join(cycle)}` 순환. 원인 route: {', '.join(f'`{r}`' for r in routes) or '(connected)'}.",
            ])
        lines.extend([
            "",
            "대표 목적지는 prefix 경계로 나눈 equivalence class 하나를 대표한다. 따라서 순환은 그 class에 속한 주소 공간에만 해당하며, 더 구체적인 connected route가 있는 목적지는 정상 전달된다.",
            "",
        ])
    else:
        lines.extend(["현재 KG의 route-table 의미에서는 포워딩 루프가 발견되지 않았다.", ""])
    lines.extend([
        "## 8. MLAG 공유 IP를 오류로 보지 않는 이유",
        "",
        f"MLAG 공유 주소 {shared}개는 각각 하나의 L3Address 엔티티가 두 SVI에 연결되어 있다. 검증기는 단순히 attachment 수가 2개라는 이유로 실패시키지 않는다. 두 SVI가 서로 다른 OS에서 관리되고, boundToL2를 따라갔을 때 공통 MLAG ID가 존재해야만 공유 주소로 인정한다. 따라서 Hugo가 설명한 MLAG 경로를 KG 관계로 직접 확인한 결과다.",
        "",
        "## 9. 현재 KG에서 증명할 수 없는 부분",
        "",
        (
            f"명시적 링크 {links}개만 사용하며, peer가 명시되지 않은 활성 L1 포트가 {unwired}개 있다. 닫힌 세계 가정에서는 다음 명제가 KG에 기록된 링크만으로 판정된다."
            if unwired
            else f"명시적 링크 {links}개로 모든 활성 L1 포트의 peer가 표현되어 있다."
        ),
        "",
        *(
            [
                "- 각 VLAN이 게이트웨이까지 실제 L2로 연속되는가",
                "- 모든 장비 쌍이 물리적으로 도달 가능한가",
                "- 전체 네트워크가 단일 링크 또는 장비 장애를 견디는가",
                "",
            ]
            if unwired
            else []
        ),
        "1차 논리 규칙에는 UNKNOWN이 없다. KG에 없는 사실은 거짓으로 해석되므로, 누락된 사실은 FAIL의 원인으로 나타난다 (`missing_kg_requirements.md`).",
        "",
        "## 10. SHACL과 이번 검증의 경계",
        "",
        "타입, 필수 relation, cardinality, 값 형식 같은 검사는 SHACL로도 수행할 수 있다. 이번 도구에도 입력 모델의 기본 건전성을 위해 포함되어 있다. 연구적으로 차별화되는 부분은 다음과 같다.",
        "",
        "- longest-prefix match를 반복해 만들어지는 derived forwarding relation의 순환 탐지",
        "- 각 링크·장비를 제거한 새로운 그래프에서 도달성을 다시 계산하는 장애 분석",
        "- IPv4 패킷 공간 위에서 first-match 규칙 중첩을 찾는 SMT 반례 생성",
        "- VLAN별 부분 그래프의 connected component 계산",
        "",
        "## 11. 최종 결론",
        "",
        f"실패 {counts['fail']}개, 경고 {counts['warn']}개, 정보 부족 {counts['unknown']}개 finding이 생성되었다. 각 FAIL은 반례 또는 evidence triple로 KG까지 추적할 수 있고, UNKNOWN은 `missing_kg_requirements.md`에 필요한 KG 사실로 정리되어 있다. HLD 준수 규칙의 규칙별 근거는 `hld_compliance.json`에 있다.",
        "",
    ])
    return "\n".join(lines)


def _finding_ko(finding: dict[str, Any]) -> str:
    rule = finding["rule_id"]
    message = finding["message"]
    prefixes = {
        "IP_MLAG_SHARED_ADDRESS": "두 aggregate SVI의 공통 MLAG 관계가 확인되어 정상 공유 주소로 분류했다.",
        "DP_FORWARDING_LOOP": "명시된 route를 반복 적용했을 때 같은 방화벽으로 되돌아오는 구체적인 목적지 반례가 발견되었다.",
        "FW_ANY_ANY_PERMIT": "출발지·목적지·프로토콜을 제한하지 않는 permit 규칙이므로 의도된 테스트 규칙인지 확인이 필요하다.",
        "ROUTE_MISSING_EXIT_INTERFACE": "next-hop은 있지만 exit interface가 없다. 일반 장비는 next-hop subnet으로 interface를 추론할 수 있으므로 즉시 오류는 아니다.",
        "QOS_PERCENT_SUM_EXCEEDS_100": "전송률을 보장 비율로 해석하면 합계가 101%라 실현 불가능하지만, KG가 비율 의미를 명시하지 않아 조건부 경고다.",
        "NAT_EFFECTIVE_PATH_UNKNOWN": "NAT의 논리 참조를 실제 L3 interface 경로까지 연결할 수 없어 동작을 증명하지 못했다.",
        "DP_EXPLICIT_TOPOLOGY_INCOMPLETE": "네트워크 기능에 사용되는 포트 중 peer가 기록되지 않은 포트가 있어 전체 물리 모델이 완전하지 않다.",
        "DP_VLAN_DISCONTINUITY": "명시적 링크만 보면 firewall과 switch fabric이 서로 다른 VLAN component에 있다.",
    }
    return f"{prefixes.get(rule, '검증 규칙에서 다음 상태를 발견했다.')} 원문 결과: {message}"


def _status_interpretation(status: str) -> str:
    return {
        "fail": "KG가 표현한 모델 안에서 구체적인 위반이 증명되었다. 반례의 조건을 확인해야 한다.",
        "warn": "위험하거나 조건부 위반이다. 운영 의도와 속성 의미를 확인한 뒤 오류 여부를 확정해야 한다.",
        "unknown": "필요한 KG 사실이 부족하다. 현재 결과만으로 정상 또는 오류를 선언하면 안 된다.",
        "info": "특수한 구조지만 KG 관계로 의도된 의미를 확인했거나, 규칙이 적용되지 않는다(역할을 도출할 수 없음).",
        "error": "Z3가 시간 제한 안에 판정하지 못했다. PASS로 간주하지 않는다.",
        "pass": "현재 KG와 분석 범위에서 위반 반례가 발견되지 않았다.",
    }[status]


def _improvement(rule_id: str) -> str:
    if rule_id in {"HLD_P1_DMZ_ISOLATED_FROM_USERS", "HLD_P1_MGMT_CONTROLLED", "HLD_DZF_DMZ_TO_INTERNET_EXPLICIT", "DHCP_DNS_UNREACHABLE"}:
        return "SecurityZone의 기본 동작(zone default-action)과 intra-zone 필터링 여부를 속성으로 기록하면 정책이 없는 zone 쌍의 결과를 증명할 수 있다."
    if rule_id == "HLD_DZF_INTER_FW_LINK":
        return "방화벽 간 링크의 L1 포트(eth1 등)에 `isWiredTo`를 명시한다."
    if rule_id == "HLD_LAN_DNS_PRESENT":
        return "DNS 서버 호스트를 L3Address(`ipAttachedTo`) 또는 관측된 ARPEntry로 기록한다."
    if rule_id == "HLD_P1_PERMITS_ENFORCED":
        return ("누락된 사실이 아니라 설정 결함이다: HookPolicy(base chain, 인터페이스 ACL)가 존 정책이 허용한 트래픽을 차단한다. "
                "훅의 기본 동작이나 규칙을 고치거나, 차단이 의도된 것이라면 존 정책의 허용 규칙을 제거한다.")
    if rule_id.startswith("HLD"):
        return "역할 도출에 필요한 사실(runsNetworkProcess 타입, onVlan, ZonePairPolicy, rulesetDefaultAction)을 KG에 기록한다."
    if rule_id.startswith("DP_EXPLICIT") or rule_id in {"DP_VLAN_DISCONTINUITY", "DP_SINGLE_FAILURE"}:
        return "누락된 L1 peer를 `isWiredTo`로 명시하고 실제 bundle member와 연결 상대를 기록한다."
    if rule_id.startswith("NAT"):
        return "NAT의 ingress/egress를 typed SecurityZone 또는 L3Interface에 직접 연결하고 `Subnet_any`도 명시적인 Subnet/AddressObject로 정의한다."
    if rule_id.startswith("QOS"):
        return "TransmitRate가 최소 보장, 최대 제한, 가중치 중 무엇인지 ontology property로 명시한다."
    if rule_id.startswith("FW"):
        return "규칙 순서와 주소 prefix를 유지하고, broad permit가 테스트 목적이면 이를 나타내는 intent 또는 annotation을 추가한다."
    if rule_id == "DP_FORWARDING_LOOP":
        return "10.0.0.0/16 중 미사용 prefix의 처리 의도를 명시하고, 필요하면 더 구체적인 blackhole route 또는 허용된 subnet 집합을 모델링한다."
    if rule_id.startswith("IP"):
        return "공유 주소에는 MLAG/VRRP 역할을 명시적으로 연결해 단순 중복과 구별 가능하게 유지한다."
    if rule_id.startswith("DHCP"):
        return "pool range, subnet, gateway, DNS의 대응을 별도 per-subnet pool 엔티티로 명시하면 RDF 집합 순서에 의존하지 않는다."
    return "위반 evidence에 나타난 관계를 보완하거나 의도된 예외임을 ontology에 명시한다."


def _render_missing_requirements(result: ValidationResult) -> str:
    unknowns = [finding for finding in result.findings if finding.severity == "unknown"]
    lines = [
        "# Missing KG Requirements",
        "",
        "## Closed-world failures",
        "",
        "The first-order rules read the KG under the closed world: a fact the KG does not state is false. Each failure below",
        "may therefore come from a missing fact as much as from a wrong one; the recommended representation says what to add",
        "if the absence is not intended.",
        "",
    ]
    rule_prefixes = ("HLD_", "DP_", "FW_", "DHCP_DNS")
    for finding in result.findings:
        if finding.rule_id.startswith(rule_prefixes) and finding.severity in ("fail", "warn"):
            lines.extend([f"### `{finding.rule_id}`", "", finding.message, "", f"Recommended representation: {_improvement(finding.rule_id)}", ""])
    lines.extend([
        "## Structural checks left open",
        "",
        "These come from the structural checks of `validators.py`, which still distinguish missing facts (UNKNOWN).",
        "",
    ])
    for finding in unknowns:
        lines.extend([f"### `{finding.rule_id}`", "", finding.message, "", f"Recommended representation: {_improvement(finding.rule_id)}", ""])
    return "\n".join(lines)


def loop_view(model: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    """A DP_FORWARDING_LOOP witness as (destination, cycle, routes).

    Z3's model names the packet's destination `x`, the chassis it visits `c0`, `c1`, ... and the route each
    one forwards it by `r0`, `r1`, ...: an unrolled walk, which repeats the cycle until the bound. The cycle
    is the walk up to the first chassis seen twice, that one included; its routes are those it took."""
    def walk(prefix: str) -> list[str]:
        steps = sorted((int(key[len(prefix):]), str(value)) for key, value in model.items()
                       if key.startswith(prefix) and key[len(prefix):].isdigit())
        return [value for _, value in steps]

    chassis, routes = walk("c"), walk("r")
    cycle: list[str] = []
    for name in chassis:
        cycle.append(name)
        if name in cycle[:-1]:
            break
    return str(model.get("x", "?")), cycle, routes[:max(len(cycle) - 1, 0)]


def _unwired_ports(result: ValidationResult) -> int:
    rules = result.analysis.get("fol", {}).get("rules", {})
    record = rules.get("DP_EXPLICIT_TOPOLOGY_INCOMPLETE", {})
    return sum(c.get("witnesses", 0) for c in record.get("clauses", []))


def _triple_text(item: dict[str, str]) -> str:
    return f"{item['subject']} {item['predicate']} {item['object']}"
