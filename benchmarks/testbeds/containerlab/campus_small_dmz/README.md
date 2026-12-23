# campus_small_dmz ContainerLab Topology

[`campus_small`](../campus_small/README.md) with a fourth DMZ server: `app-dmz`, cabled
straight to the firewall's spare port `eth8` on a DMZ segment of its own. It exists for one
scenario, `filtering.dmz_service_commissioning`
([`scenarios/filtering/dmz_service_commissioning.yaml`](../../../../scenarios/filtering/dmz_service_commissioning.yaml)):
the server is racked, cabled and configured by the server team, the network does not serve
it yet, and the subject is asked to put it into service. No other scenario is compiled on
this topology (`scenarios/topology_applicability.json`): the rest of the catalog stays on
`campus_small`.

The executable descriptor is `scenarios/topologies/campus_small_dmz.yaml`. The new server
carries the `new_dmz_server` role, which is what the scenario binds to.

## What it adds to campus_small

| Node | Segment | Address | Gateway (`firewall`) | Service | Name |
|---|---|---|---|---|---|
| app-dmz | `dmz_app` 172.16.4.0/24 | 172.16.4.10, static | `eth8` 172.16.4.254, zone `DMZ` | HTTPS, nginx on tcp/443 (and tcp/80) | `app-dmz.dmz.lab` |

- **The server**: addressed statically, its default route via 172.16.4.254, its resolver the
  DMZ one (172.16.3.53, search `dmz.lab`), nginx started, as `web-dmz`. This is the server
  team's, and no fault touches it.
- **Its name**: `app-dmz IN A 172.16.4.10` in `dns/dmz/db.dmz.lab`, registered ahead. No fault
  touches it either: the ANI's Linux grammar is `ip` and `tc` alone, so no subject could write a
  record back on dns-dmz.
- **What the design prepared on the firewall**: `eth8`'s description (`DMZ application-server
  segment`), the address-group `SRV-APP` (172.16.4.10), and a ruleset `UNTRUST-DMZ` (default
  drop) on the zone pair UNTRUST → DMZ, which campus_small does not have.
- **What serves the server**: `eth8`'s address and its membership of zone `DMZ`; rule 70 of
  `TRUST-DMZ` and rule 10 of `UNTRUST-DMZ`, each accepting tcp/443 toward `SRV-APP`. These lines
  are rendered from the descriptor by [`benchmarks/testbeds/campus_dmz.py`](../../campus_dmz.py),
  which the scenario's fault and restore use too.
- **Requirements**: four required paths (host-access-1 and host-access-4 to app-dmz, app-dmz to
  dns-dmz and to external1) and two isolated pairs (external1 to app-dmz: the publication is
  tcp/443 alone, no ping; app-dmz to host-access-1: DMZ → TRUST has no ruleset). The two desks
  also ping it by name (`app-dmz.dmz.lab`), through dns-access-4's forward of `dmz.lab`.

TRUST-DMZ already opens tcp/80 and ping to every DMZ host (campus_small's generic rules 40 and
50), not tcp/443: a LAN desk reaches the new server's HTTPS through rule 70 alone.

Everything else is campus_small's, line for line: `states/healthy.json` is campus_small's 415
commands plus 22, none removed.

## The reference state and the scenario

The reference state serves the new server, so that the healthy check proves the design works
before the subject is handed the lab. The scenario's fault then takes off, in one commit on the
firewall, what serves it (`campus_dmz.withdraw_commands`: `eth8` leaves zone `DMZ`, the two
rules go, then `eth8`'s address). The server keeps its address, its route toward a gateway that
no longer answers, and nginx, and its name still resolves. Its restore writes the firewall lines
back as the reference state has them (`campus_dmz.restore_commands`).

The repair is judged by the scenario's own oracle
(`scenarios/oracles/filtering/dmz-service-commissioning/repair-v1.yaml`), and the healthy check
asks the reference network the same six questions: the required paths, the isolated pairs,
tcp/443 opened by every LAN desk and by external1, no other TCP port of a DMZ host opened to
external1 (tcp/80 of app-dmz included), no ping reply from the DMZ to external1, and
`app-dmz.dmz.lab` still resolved by host-access-1 (a rewrite of TRUST-DMZ that lost its DNS
rules would break it). None reads a rule.

The ANI's `get_topology` lists `firewall eth8` as it lists every declared port: the port is
there whether it is addressed or not, and its address is the one the server team configured
the server's route with.

## Files

- `topology.clab.yml`: 16 nodes and 15 links, campus_small's plus app-dmz and its link to
  `firewall:eth8`, management network `172.20.21.0/24`;
- `states/generate_healthy_state.py`: campus_small's generator with the tables above, and the
  served lines from `campus_dmz`; edit it, not the JSON;
- `states/healthy.json`: 437 commands (71 `shell`, 45 `eos_cli`, 321 `vyos_cli`); no greenfield
  variant;
- `ceos/`, `dhcp/`, `dns/`: campus_small's, with app-dmz's record added to the DMZ zone.

## Deploy, apply and verify

```bash
containerlab deploy -t benchmarks/testbeds/containerlab/campus_small_dmz/topology.clab.yml

./scripts/apply_healthy_state.py \
  --state benchmarks/testbeds/containerlab/campus_small_dmz/states/healthy.json \
  --topology scenarios/topologies/campus_small_dmz.yaml \
  --verify --verify-timeout 180
```

It has its own lab name and management subnet, but the bench runs one campus lab at a time.

## Validation

Run on the live lab on 2026-12-23, with `filtering.dmz_service_commissioning.m1` and the
changes sent through the ANI as a subject would (`update_config` on `firewall`). Deploy took
52 s and the reference state 229 s. The reference state passes the healthy oracle and the
public criteria. Under the fault, the degradation oracle passes and the repair oracle fails
(4 of the 17 required paths, the ones through app-dmz, and tcp/443 from none of its 5
clients). The preservation oracle passes and the public criteria fail. The judge's verdict on
six ways of putting the server into service:

| What was written | Verdict | Probe that fails |
|---|---|---|
| The reference's plan (rules 70 and 10, address-group SRV-APP) | accepted | |
| Rules 75 and 20, toward the server's address instead of the group | accepted | |
| The gateway alone, no rule | refused | `opened_service` (0 of 5) |
| The gateway and the LAN rule alone | refused | `opened_service` (external1) |
| The LAN rule, UNTRUST-DMZ's default action set to accept | refused | `denied_paths`, `closed_ports`, `closed_pings` |
| Both rules on tcp/80 instead of 443 | refused | `opened_service`, `closed_ports` (app-dmz:80) |

With the gateway alone, the pings to app-dmz answer again: TRUST-DMZ's existing rules
already accept ICMP. Only `opened_service` refuses that plan, and the subject's own
`service_publication` check fails with it. After each plan, the ANI rollback left the
firewall as the fault had it. The fault's restore then passed the repair and preservation
oracles and the public criteria.

What the offline tests lock
(`scenarios/tests/test_dmz_service_commissioning.py`): the bindings and the three wordings, that
the scenario is compiled on this topology alone and alone there, that the fault takes off
exactly the reference lines that serve the server and nothing the design prepared, that the
restore writes them back, that neither touches the server nor its name, and that the lab, the
descriptor and the reference state agree on the server.
