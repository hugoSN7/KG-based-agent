"""Human-readable metadata for aggregate verification results."""

from __future__ import annotations


RULES: dict[str, dict[str, str]] = {
    "IP_DUPLICATE_ASSIGNMENT": {
        "category": "IP/MLAG",
        "title": "Accidental duplicate IP assignment",
        "title_ko": "의도되지 않은 중복 IP 할당",
        "method_ko": "같은 IPv4 값의 주소를 가진 두 L3 인터페이스가 공통 MLAG ID와 서로 다른 관리 OS를 갖지 않는 경우가 없음을 1차 논리 식으로 쓰고 Z3로 검사한다.",
    },
    "IP_MLAG_SHARED_ADDRESS": {
        "category": "IP/MLAG",
        "title": "MLAG shared gateway address",
        "title_ko": "MLAG 공유 게이트웨이 주소",
        "method_ko": "하나의 L3Address가 두 SVI에 연결된 경우 두 SVI가 공통 MLAG bundle을 통과하는지 역추적한다.",
    },
    "DP_EXPLICIT_TOPOLOGY_INCOMPLETE": {
        "category": "Topology",
        "title": "Explicit topology completeness",
        "title_ko": "명시적 물리 토폴로지 완전성",
        "method_ko": "VLAN이나 L3 기능에 실제 사용되는 L2 인터페이스를 L1까지 역추적하고 isWiredTo가 없는 활성 포트를 찾는다.",
    },
    "DP_FORWARDING_LOOP": {
        "category": "Dataplane",
        "title": "FIB forwarding-loop freedom",
        "title_ko": "FIB 포워딩 루프 부재",
        "method_ko": "모든 prefix 경계로 목적지 equivalence class를 만들고, 장비별 longest-prefix match를 반복해 같은 장비가 다시 등장하는지 검사한다.",
    },
    "DHCP_DNS_UNREACHABLE": {
        "category": "DHCP",
        "title": "DHCP-advertised DNS server reachability",
        "title_ko": "DHCP가 알려 주는 DNS 서버 도달성",
        "method_ko": "pool 서브넷의 게이트웨이에서 DNS 서버까지 FIB 경로를 따라가고, 경로 위 각 방화벽 정책이 udp/53 패킷을 하나라도 허용하는지 Z3로 검사한다.",
    },
    "FW_FIRST_MATCH_CONFLICT": {
        "category": "Firewall",
        "title": "Ordered first-match policy conflict",
        "title_ko": "방화벽 first-match 충돌",
        "method_ko": "source/destination IPv4, protocol, port를 Z3 변수로 만들고 서로 다른 action의 두 규칙을 동시에 만족하는 패킷을 탐색한다.",
    },
    "FW_RULE_SHADOWED": {
        "category": "Firewall",
        "title": "Fully shadowed firewall rule",
        "title_ko": "완전히 가려진 방화벽 규칙",
        "method_ko": "같은 first-match 목록(ruleset)에서 fw_order가 앞선 같은 action 규칙의 패킷 집합이 뒤 규칙의 패킷 집합 전체를 포함하는지 Z3로 검사한다.",
    },
    "FW_POLICY_CONFLICT": {
        "category": "Firewall",
        "title": "Contradictory firewall rules",
        "title_ko": "모순된 방화벽 규칙",
        "method_ko": "같은 first-match 목록에서 반대 action 규칙이 다른 규칙의 패킷 집합 전체를 먼저 덮어 그 규칙이 절대 적용되지 않는지 Z3로 검사한다.",
    },
    "FW_ANY_ANY_PERMIT": {
        "category": "Firewall",
        "title": "Broad any-to-any permit",
        "title_ko": "광범위한 any-to-any 허용",
        "method_ko": "accept 규칙의 매칭 조건을 Z3로 부정해, 그 규칙을 벗어나는 패킷이 하나도 없는지(UNSAT) 검사한다.",
    },
    "NAT_EFFECTIVE_PATH_UNKNOWN": {
        "category": "NAT",
        "title": "NAT effective-path resolvability",
        "title_ko": "NAT 실제 경로 결정 가능성",
        "method_ko": "NAT의 from/to zone을 실제 security zone과 L3 interface에 연결하고 egress 경로를 만들 수 있는지 검사한다.",
    },
    "DHCP_RANGE_STATIC_COLLISION": {
        "category": "DHCP",
        "title": "DHCP/static-address separation",
        "title_ko": "DHCP 동적 범위와 정적 IP 분리",
        "method_ko": "각 subnet별 low-high 구간을 IP 정수 구간으로 변환하고 모든 정적 L3Address와 교차하는지 검사한다.",
    },
    "DHCP_GATEWAY_SUBNET_MISMATCH": {
        "category": "DHCP",
        "title": "DHCP gateway/subnet coherence",
        "title_ko": "DHCP 게이트웨이와 서브넷 정합성",
        "method_ko": "각 관리 subnet에 정확히 하나의 gateway가 포함되고 동적 할당 범위 밖에 있는지 검사한다.",
    },
    "QOS_PERCENT_SUM_EXCEEDS_100": {
        "category": "QoS",
        "title": "QoS shaping-budget feasibility",
        "title_ko": "QoS shaping 예산 실현 가능성",
        "method_ko": "같은 shaper를 공유하는 transmit rate를 정수 제약으로 만들고 보장 비율로 해석할 때 합계가 100% 이내인지 검사한다.",
    },
    "DP_SINGLE_FAILURE": {
        "category": "Resilience",
        "title": "Single link/device failure tolerance",
        "title_ko": "단일 링크·장비 장애 내성",
        "method_ko": "각 명시적 링크와 장비를 하나씩 제거한 뒤 baseline에서 가능했던 모든 장비 쌍 경로를 다시 계산한다.",
    },
    "DP_VLAN_DISCONTINUITY": {
        "category": "Layer 2",
        "title": "Per-VLAN L2 continuity",
        "title_ko": "VLAN별 L2 연속성",
        "method_ko": "각 VLAN을 운반하는 장비와 링크만 남긴 부분 그래프에서 connected component를 계산한다.",
    },
}


# "error": the solver could not decide a clause (never counted as a pass).
SEVERITY_RANK = {"error": 5, "fail": 4, "warn": 3, "unknown": 2, "info": 1, "pass": 0}

# Every rule below is executed by the structural validators (validators.py).
# Including clean rules in checks.json prevents a report from looking as though
# only findings were evaluated. The first-order rules (FOL_RULE_IDS) are
# reported with the status of the run that decided them, and only when it did.
EVALUATED_RULE_IDS = {
    "TOPO_L1_MISSING_OWNER", "TOPO_L1_MULTIPLE_OWNERS", "TOPO_MULTI_ATTACHMENT",
    "TOPO_UNKNOWN_PEER", "TOPO_SELF_LINK", "TOPO_ASYMMETRIC_LINK", "TOPO_SAME_CHASSIS_LINK",
    "MAP_L2_MISSING_MANAGER", "MAP_L2_UNKNOWN_MANAGER", "MAP_L2_UNKNOWN_L1",
    "MAP_L2_L1_CHASSIS_MISMATCH", "MAP_L3_MISSING_MANAGER", "MAP_L3_UNKNOWN_MANAGER",
    "MAP_L3_UNKNOWN_L2", "MAP_L3_L2_MANAGER_MISMATCH", "IP_INVALID_SUBNET",
    "IP_INVALID_ADDRESS", "IP_MISSING_INTERFACE", "IP_UNKNOWN_INTERFACE",
    "IP_MISSING_SUBNET_MEMBERSHIP", "IP_UNKNOWN_SUBNET", "IP_SUBNET_MISMATCH",
    "IP_MULTIPLE_ADDRESSES_ON_INTERFACE",
    "ROUTE_TABLE_MISSING_OWNER", "ROUTE_TABLE_UNKNOWN_OWNER", "ROUTE_MISSING_TABLE",
    "ROUTE_UNKNOWN_TABLE", "ROUTE_MISSING_TARGET", "ROUTE_UNKNOWN_TARGET",
    "ROUTE_MISSING_FORWARDING_HINT", "ROUTE_MISSING_EXIT_INTERFACE",
    "ROUTE_UNKNOWN_NEXT_HOP", "ROUTE_NEXT_HOP_UNREACHABLE", "FW_MISSING_FROM_ZONE",
    "FW_MISSING_TO_ZONE", "FW_MISSING_ACTION", "FW_UNKNOWN_FROM_ZONE", "FW_UNKNOWN_TO_ZONE",
    "FW_UNKNOWN_ACTION", "FW_MISSING_ORDER", "FW_INVALID_ORDER", "FW_DUPLICATE_ORDER", "FW_INVALID_PORT",
    "NAT_MISSING_TYPE", "NAT_UNKNOWN_TYPE",
    "NAT_UNKNOWN_REFERENCE", "NAT_MISSING_ACTION",
    "NAT_UNKNOWN_ACTION", "QOS_MISSING_ACTIVATION_TARGET", "QOS_UNKNOWN_L2_TARGET",
    "QOS_UNKNOWN_L3_TARGET", "QOS_MISSING_DISCRIMINANT", "QOS_INVALID_PRIORITY",
    "QOS_MISSING_TRANSMIT_RATE", "QOS_INVALID_TRANSMIT_RATE", "QOS_INVALID_SHAPING_RATE",
    "QOS_PERCENT_SUM_EXCEEDS_100", "QOS_MULTIPLE_REMAINDER_RATES",
    "DHCP_SERVICE_MISSING_POOL", "DHCP_SERVICE_UNKNOWN_POOL", "DHCP_POOL_INCOMPLETE",
    "DHCP_RANGE_SUBNET_AMBIGUOUS", "DHCP_RANGE_REVERSED", "DHCP_RANGE_STATIC_COLLISION",
    "DHCP_GATEWAY_SUBNET_MISMATCH", "DHCP_GATEWAY_IN_DYNAMIC_RANGE", "DHCP_POOL_OVERLAP",
    "NAT_EFFECTIVE_PATH_UNKNOWN", "IP_MLAG_SHARED_ADDRESS",
}

# The generic first-order rules (kgfv/rules/topology.py, forwarding.py,
# firewall.py, addressing.py), in the order they are decided; the HLD rules follow.
FOL_GENERIC_RULE_IDS = (
    "DP_EXPLICIT_TOPOLOGY_INCOMPLETE",
    "DP_FORWARDING_LOOP",
    "DHCP_DNS_UNREACHABLE",
    "FW_ANY_ANY_PERMIT",
    "FW_POLICY_CONFLICT",
    "FW_RULE_SHADOWED",
    "FW_FIRST_MATCH_CONFLICT",
    "FW_ORDER_DEPENDENT",
    "DP_SINGLE_FAILURE",
    "DP_VLAN_DISCONTINUITY",
    "IP_DUPLICATE_ASSIGNMENT",
)


# HLD configuration-compliance rules. ``source`` is the rule text as given in
# the HLD (or the lab requirement); kgfv/logic/run.py records it with every
# verdict so a result can be read against the rule it checks.
_HLD = "HLD compliance"
HLD_RULES: dict[str, dict[str, str]] = {
    "HLD_SEPARATION_OF_FUNCTIONS": {
        "title": "Separation of functions",
        "title_ko": "기능 분리",
        "source": "Separation of Functions: user traffic, application services, management operations, and internet access each have distinct pathways and security controls.",
    },
    "HLD_P1_DEFAULT_DENY": {
        "title": "Least privilege by default (all firewalls)",
        "title_ko": "기본 거부 기반 최소 권한 (전체 방화벽)",
        "source": "Principle 1: Network segmentation enforces least-privilege by default. User Services Firewall security policy: Least-privilege model with default deny. DMZ and Internet Firewall security policy: DMZ-to-DMZ default deny with explicit permits; DMZ-to-internet requires explicit policies.",
    },
    "HLD_P1_POPULATIONS_EXPLICIT": {
        "title": "Populations communicate only through explicit policy",
        "title_ko": "명시적 정책 없이는 사용자 집단 간 통신 불가",
        "source": "Principle 1: Populations cannot communicate without explicit firewall policy. User Services Firewall security policy: All inter-population traffic blocked unless permitted.",
    },
    "HLD_P1_LEAST_PRIVILEGE_BROAD": {
        "title": "Broad inter-population permits",
        "title_ko": "사용자 집단 간 광범위 허용 규칙",
        "source": "Principle 1: Least Privilege Access (explicit permits limited in scope).",
    },
    "HLD_P1_PERMITS_ENFORCED": {
        "title": "Explicit permits enforced by the firewall",
        "title_ko": "명시적 허용 규칙의 실제 적용",
        "source": "User Services Firewall security policy: Explicit permits for business requirements (e.g., Corporate Users to AD DMZ). DMZ and Internet Firewall security policy: DMZ-to-DMZ default deny with explicit permits. Security Segmentation Philosophy: explicit permits only when business requirement exists.",
    },
    "HLD_P1_DMZ_ISOLATED_FROM_USERS": {
        "title": "DMZ isolated from user networks",
        "title_ko": "DMZ와 사용자 네트워크 격리",
        "source": "Principle 1: DMZ zones are isolated from user networks.",
    },
    "HLD_P1_MGMT_CONTROLLED": {
        "title": "Management access strictly controlled",
        "title_ko": "관리망 접근의 엄격한 통제",
        "source": "Principle 1: Management networks are strictly controlled with bastion host access patterns.",
    },
    "HLD_RAT_SECURITY_ISOLATION": {
        "title": "User Services firewall isolated from the DMZ",
        "title_ko": "사용자 서비스 방화벽과 DMZ 격리",
        "source": "Function Separation Rationale: Security Isolation - User Services firewall isolated from DMZ attack vectors.",
    },
    "HLD_USF_DEFAULT_GATEWAY": {
        "title": "User Services firewall is the gateway of every population VLAN",
        "title_ko": "모든 사용자 VLAN의 기본 게이트웨이",
        "source": "User Services Firewall: Default gateway for all population VLANs.",
    },
    "HLD_USF_INTER_POP_ROUTING": {
        "title": "Inter-population routing under policy on the User Services firewall",
        "title_ko": "정책 기반 사용자 집단 간 라우팅",
        "source": "User Services Firewall: Inter-population routing with security policy enforcement.",
    },
    "HLD_USF_INTERNET_GATEWAY": {
        "title": "User internet access through the User Services firewall",
        "title_ko": "사용자 인터넷 접근 게이트웨이",
        "source": "User Services Firewall: User internet access gateway.",
    },
    "HLD_USF_QOS": {
        "title": "QoS enforced on the User Services firewall",
        "title_ko": "사용자 서비스 방화벽의 QoS 적용",
        "source": "User Services Firewall: QoS policy enforcement.",
    },
    "HLD_USF_NAT": {
        "title": "User traffic translated by the User Services or the DMZ/Internet firewall",
        "title_ko": "사용자 트래픽 NAT",
        "source": "User Services Firewall: NAT translation for user traffic.",
    },
    "HLD_DZF_DMZ_TERMINATION": {
        "title": "DMZ subnets terminate in security zones of the DMZ/Internet firewall",
        "title_ko": "DMZ 서브넷의 보안 존 종단",
        "source": "DMZ and Internet Firewall: Security zone termination for all DMZ VLANs.",
    },
    "HLD_DZF_INTERNET_EDGE": {
        "title": "Internet connectivity only on the DMZ/Internet firewall",
        "title_ko": "인터넷 연결의 DMZ/인터넷 방화벽 집중",
        "source": "DMZ and Internet Firewall: Internet connectivity for all links.",
    },
    "HLD_DZF_INTER_DMZ_ENFORCEMENT": {
        "title": "Inter-DMZ communication enforced by policy",
        "title_ko": "DMZ 간 통신 정책 적용",
        "source": "DMZ and Internet Firewall: Inter-DMZ communication enforcement. DMZ and Internet Firewall security policy: DMZ-to-DMZ default deny with explicit permits (the default itself is checked by HLD_P1_DEFAULT_DENY).",
    },
    "HLD_DZF_DEDICATED_DMZ_INTERFACE": {
        "title": "Dedicated interface per DMZ",
        "title_ko": "DMZ별 전용 인터페이스",
        "source": "DMZ and Internet Firewall interfaces: Dedicated interface per DMZ zone.",
    },
    "HLD_DZF_INTER_FW_LINK": {
        "title": "Inter-firewall link to the User Services firewall",
        "title_ko": "방화벽 간 링크",
        "source": "DMZ and Internet Firewall interfaces: Inter-firewall link to User Services firewall.",
    },
    "HLD_DZF_MGMT_INTERFACE": {
        "title": "Dedicated management interface on each firewall",
        "title_ko": "방화벽 전용 관리 인터페이스",
        "source": "DMZ and Internet Firewall interfaces: Management interface to Firewall OOB DMZ.",
    },
    "HLD_DZF_USER_TO_DMZ_BOTH_FW": {
        "title": "User-to-DMZ traffic crosses both firewalls and is controlled at the DMZ/Internet firewall",
        "title_ko": "사용자-DMZ 트래픽의 DMZ/인터넷 방화벽 통제",
        "source": "DMZ and Internet Firewall security policy: User-to-DMZ controlled via both firewalls.",
    },
    "HLD_DZF_DMZ_TO_INTERNET_EXPLICIT": {
        "title": "DMZ-to-internet requires explicit policies",
        "title_ko": "DMZ-인터넷 트래픽의 명시적 정책",
        "source": "DMZ and Internet Firewall security policy: DMZ-to-internet requires explicit policies.",
    },
    "HLD_LAN_DNS_PRESENT": {
        "title": "DNS server present in the user network",
        "title_ko": "사용자 네트워크 내 DNS 존재",
        "source": "Présence d'un DNS dans le réseau utilisateurs.",
    },
    "HLD_LAN_DHCP_ENABLED": {
        "title": "DHCP active on the user network",
        "title_ko": "사용자 네트워크 DHCP 활성화",
        "source": "Activation du DHCP sur le réseau des utilisateurs.",
    },
}
for _rule_id, _meta in HLD_RULES.items():
    RULES[_rule_id] = {"category": _HLD, **_meta}
HLD_RULE_IDS = tuple(HLD_RULES)
FOL_RULE_IDS = FOL_GENERIC_RULE_IDS + HLD_RULE_IDS


# Diagnostics of the KG -> OWL -> first-order translation (kgfv/logic). They
# are reported like rule findings (a diagnostic that does not occur is a pass).
_TRANSLATION = "KG/OWL translation"
TRANSLATION_RULES: dict[str, dict[str, str]] = {
    "KG_IMPORT_MISSING": {"title": "KG declares no owl:imports", "title_ko": "KG에 owl:imports 없음"},
    "KG_IMPORT_IRI_MISMATCH": {"title": "KG imports the ontology's namespace instead of its IRI", "title_ko": "온톨로지 IRI 대신 namespace를 import"},
    "KG_IMPORT_UNRESOLVED": {"title": "Imported ontology not found in the catalog", "title_ko": "카탈로그에 없는 import 온톨로지"},
    "KG_UNDECLARED_TERM": {"title": "Term used by the KG but declared by no imported ontology", "title_ko": "선언되지 않은 KG 용어"},
    "KG_DEPRECATED_TERM": {"title": "Deprecated ontology term used by the KG", "title_ko": "사용 중단된 온톨로지 용어"},
    "KG_LABEL_INTERPRETED": {"title": "Values read from rdfs:label (no typed property)", "title_ko": "rdfs:label에서 읽은 값"},
    "KG_UNINTERPRETED_LITERAL": {"title": "Literal its interpretation cannot read", "title_ko": "해석할 수 없는 리터럴"},
    "KG_ILL_TYPED_TRIPLE": {"title": "Object property with a literal, or data property with a resource", "title_ko": "잘못된 타입의 triple"},
    "THEORY_INCONSISTENT": {"title": "First-order theory of the KG is unsatisfiable", "title_ko": "KG 1차 논리 이론 불만족"},
    "THEORY_NOT_CLOSED": {"title": "Closed model violates a Horn axiom of the ontology", "title_ko": "Horn 공리 위반"},
    "OWL_FUNCTIONAL_VIOLATION": {"title": "owl:FunctionalProperty violated", "title_ko": "함수 속성 위반"},
    "OWL_INVERSE_FUNCTIONAL_VIOLATION": {"title": "owl:InverseFunctionalProperty violated", "title_ko": "역함수 속성 위반"},
    "OWL_IRREFLEXIVE_VIOLATION": {"title": "owl:IrreflexiveProperty violated", "title_ko": "비반사 속성 위반"},
    "OWL_ASYMMETRIC_VIOLATION": {"title": "owl:AsymmetricProperty violated", "title_ko": "비대칭 속성 위반"},
    "OWL_DISJOINT_VIOLATION": {"title": "Disjoint classes share an individual", "title_ko": "서로소 클래스 위반"},
    "OWL_UNION_DOMAIN_VIOLATION": {"title": "Property used outside its union domain", "title_ko": "합집합 정의역 위반"},
    "OWL_HASKEY_VIOLATION": {"title": "owl:hasKey violated", "title_ko": "키 위반"},
}
for _rule_id, _meta in TRANSLATION_RULES.items():
    RULES[_rule_id] = {"category": _TRANSLATION, "method_ko": "KG와 온톨로지를 1차 논리 이론으로 번역하고 Z3로 검사한다.", **_meta}
