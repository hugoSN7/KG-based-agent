# The ontologies of kgfv

Copied on 2026-11-29 from [NetworkManagementOntology](https://github.com/hugoSN7/NetworkManagementOntology).

| file | IRI | from | role |
|---|---|---|---|
| `full/ontologyMultiLayers.ttl` | `…/2026/4/network-management` | `data/ontology/base/` at `9d33216` | the network ontology the KGs import (NetworkManagementOntology's `base` variant) |
| `full/axiome_reasoner.ttl` | `…/2026/4/network-management-axiomes` | `data/ontology/base/` at `9d33216` | its validation axioms: the gUFO Kinds pairwise disjoint |
| `external/gufo/gufo.ttl` | `http://purl.org/nemo/gufo#` | `data/ontology/external/gufo/` at `9d33216` | gUFO, the foundational ontology both build on |
| `simple/ontologySimple.ttl` | `…/2026/4/network-management-simple` | `sut/KG_simple_context/ontology/` (`data/ontology/simple/` at `ae0c12c`) | the simple ontology: the same network as 8 types of object |
| `simple/axiome_reasoner_simple.ttl` | `…/2026/4/network-management-simple-axiomes` | `data/ontology/simple/` at `ae0c12c` | its validation axioms, over its own Kinds |

## full/ and external/: what kgfv verifies against

`ontology-catalog.yml` names these three files. `9d33216` (2026-10-02, "Add MTU to the graph") is the
commit the nested submodule of kg-network-validation-containerlab
(`submodule/containerlab2kg/submodule/NetworkManagementOntology`) was checked out at when kgfv
verified main08 and main09. containerlab2kg pins another commit, `0a6af42`, which is on no remote.
With `9d33216`, campus_small's healthy graph gives 103 pass, 5 info, 7 warn and 4 fail, main08's
lab-built baseline. The `ontologyMultiLayers.ttl` the subjects and the pipeline carry
(`sut/*/ontology/`) is another version of the file: it is not the one to verify against.

Change these files only to verify against another version of the ontology: the counts of the
reports already written were obtained with these.

## simple/: the ontology of the simple subjects

`ontologySimple.ttl` is the copy `sut/KG_simple_context` carries (and, until their removal on
2026-11-30, `kg_simple_constraint_v2` and `kg_simple_direct_read`), identical: NetworkManagementOntology's at `ae0c12c`
(2026-11-24, "Add simple ontology"), with the path in its header comment changed when the subject
left `sut/step-back/`. `axiome_reasoner_simple.ttl` is NetworkManagementOntology's at the same
commit; no subject carries it.

kgfv does not read either, and the catalog does not list them. A KG in the simple ontology is
verified through `kgfv lift-simple`, which rewrites it in the full ontology's terms from what
`kgfv/simple_lift.py` knows of the simple one, then `kgfv verify` on the result.
