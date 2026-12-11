# campus_small device records

What `get_running_config(format=json)` returned for each device of the campus_small lab: one gzipped JSON record per
device, `{name, kind, host, roles, running, state, documents, ...}`. This is the evidence the kg2network compiler reads
before it writes anything (`kg2network.prepare.native_evidence`). `tests/test_graph_compile.py` uses it.

| Directory | Source | Content |
|---|---|---|
| `healthy/` | manual run `connectivity-remove_ip-m1-seed419730746/20261209T131052Z-6271`, snapshot `after_sut` | the 15 devices, healthy (the subject had restored the one address the fault removed) |
| `remove_ip_firewall_eth2_140/` | same run, snapshot `before_sut` | the firewall with `10.0.4.1/24` removed from `eth2.140` |
| `remove_ip_wan-edge_eth2/` | manual run `connectivity-remove_ip-m1-seed446564138/20261208T215359Z-ca35`, snapshot `before_sut` | wan-edge with `10.1.0.1/24` removed from `eth2` |

These reports live under `reports/manual/`, which git ignores.

## What was removed

These subtrees hold key material or credentials. The compiler reads none of them:

- `running.pki`: the lab CA and the device's private key (VyOS);
- `running.service.https`: the API keys (VyOS);
- `running.system.login`: the user password hashes (VyOS).

Everything else is as the lab returned it. That includes the MAC addresses, which change from one deployment to the
next, so a record and a graph from two different runs disagree on them.
