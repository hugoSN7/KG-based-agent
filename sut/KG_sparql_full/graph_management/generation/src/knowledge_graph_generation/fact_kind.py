#!/usr/bin/env python3
"""
Mark every individual of the graph with the provenance of its fact (`:factKind`).

Why: `instances_L2.ttl` and `instances_L3.ttl` mix what an operator decided (VLANs,
addresses, routes, rules) with what the device learned on its own (MAC and ARP
tables). Both look alike once in the graph, but they do not compare the same way:
regenerate a second graph of the same network and the configuration must be
identical down to the triple, whereas the learned tables may legitimately differ —
a MAC table depends on the traffic that went through, an ARP entry on a DHCP lease
that expires. Without a marker, a diff between two graphs cannot tell the
expected deviation from a conversion bug, and every difference then calls for
a human decision.

The marking happens here rather than in the RML mappings for two reasons: the
provenance is entirely determined by the class (verified: no individual is both
configured and observed, since table entries store their data as literals rather
than as links to the configuration nodes), and declaring it once avoids one of the
~38 TriplesMaps forgetting it. This is the same point of the pipeline that already
adds the OWL header.
"""

from rdflib import Graph, Literal, Namespace, RDF, URIRef

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"

CONFIGURATION = "configuration"
OBSERVED = "observed"
# What the inventory states and no device does (baseV2, 2.0.0-lot2): a user
# endpoint, its chassis and its port. Set by the L1 mapping, never by class here.
INVENTORY = "inventory"
# What follows from how the lab was instantiated rather than from a network
# decision. The KG -> containerlab converter emits some (MLAG peer-link, control
# VLAN); so does this pipeline now, from :NetworkOS — see below.
DEPLOYMENT_DEFAULT = "deployment-default"

# Classes whose individuals describe state learned at runtime. Everything else
# describes a configuration intent.
OBSERVED_CLASSES = {
    "MACTable",
    "MACTableEntry",
    "ARPTable",
    "ARPEntry",
}

# The OS and its version are neither configured nor observed at runtime: nobody
# "decided" 4.36.1F, it came with the ceos:4.36.1F image, and the value does not age
# out the way an ARP entry does. It is the observable shadow of the deployment
# choice. Intended consequence for the round trip: these triples escape the strict
# comparison of configuration facts, so an image upgrade no longer surfaces as a
# conversion bug.
# Granularity is the individual, not the triple: marking the node also sweeps in its
# :osVendor, which arguably belongs to the vendor rather than to the deployment.
DEPLOYMENT_DEFAULT_CLASSES = {
    "NetworkOS",
}


def tag_fact_kind(g: Graph, base_iri: str = BASE_IRI) -> tuple[int, int]:
    """
    Add a `:factKind` to every typed individual of the graph.

    Returns (n_configuration, n_observed, n_deployment_default).
    """
    base = Namespace(base_iri)
    fact_kind = base["factKind"]

    kinds: dict[URIRef, str] = {}
    for subject, _, cls in g.triples((None, RDF.type, None)):
        if not str(cls).startswith(base_iri):
            continue  # owl:NamedIndividual, owl:Ontology… : not a domain class
        local = str(cls).split("#")[-1]
        # A marking class wins over a neutral one carried alongside it.
        if local in OBSERVED_CLASSES:
            kinds[subject] = OBSERVED
        elif local in DEPLOYMENT_DEFAULT_CLASSES:
            kinds[subject] = DEPLOYMENT_DEFAULT
        else:
            kinds.setdefault(subject, CONFIGURATION)

    # A mapping that knows better has already said: a connected route is observed
    # in the table (ConnectedRouteShape), an endpoint known to the inventory alone is
    # "inventory" (DeviceOSShape). :factKind has one value per node.
    kinds = {subject: kind for subject, kind in kinds.items()
             if (subject, fact_kind, None) not in g}
    for subject, kind in kinds.items():
        g.add((subject, fact_kind, Literal(kind)))

    n_obs = sum(1 for k in kinds.values() if k == OBSERVED)
    n_dep = sum(1 for k in kinds.values() if k == DEPLOYMENT_DEFAULT)
    return len(kinds) - n_obs - n_dep, n_obs, n_dep
