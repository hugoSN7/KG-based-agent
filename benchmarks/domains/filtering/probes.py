"""Policy faults are judged on the permitted flows they cost, and on the denied ones
the repair must not open.

`isolation_matrix` pings the pairs the topology declares in
`isolation_requirements` and counts any reply as a leak, which catches a repair
that widened the policy instead of restoring it -- as far as ICMP can see.
`configuration` is still declared but not executable: reading the zone model back
would also see a widened TCP rule, and `ContainerlabPlatform.run_probe` refuses
that probe type rather than answering it from reachability.
"""

PROBE_TYPES = ("icmp", "isolation_matrix", "configuration")
