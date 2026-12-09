# sparql_llm: the parts of sparql-llm KG_sparql_full runs

Copied from [sib-swiss/sparql-llm](https://github.com/sib-swiss/sparql-llm) at commit
`42a6f16167969cf40d8adb479604b8c2e4385a9e` (2026-11-29), under its MIT licence ([LICENSE.txt](LICENSE.txt)),
on 2026-12-06.

**Why a copy.** The `sparql-llm` package declares `rdflib>=7.6`. morph-kgc, which the graph pipeline's `kg` stage
runs (`sut/KG_full_context/graph_management/generation/src/knowledge_graph_generation/generate_kg_*.py`), declares
`rdflib<7.3`, and that stage runs in this repository's one virtualenv (`build.KG_PYTHON`). The parts copied here run
on rdflib 7.2; their own dependencies (`curies`, `beautifulsoup4`, `fastembed`, `py-rust-stemmers`) are in
`requirements.txt`.

| Here | sparql-llm | Changes |
|---|---|---|
| `../verifications/syntaxical/validate_sparql.py` (moved there with the subject's syntactic check, 2026-12-08) | `src/sparql_llm/validate_sparql.py` | imports made relative; no VoID description is fetched (upstream fetched one for every endpoint a pattern names, and named one for a FILTER EXISTS and a GRAPH <iri>, an HTTP request to that IRI): every pattern is checked against the subject's schema; a type left to a variable (`?x a ?class`) is not checked, where upstream reported every predicate of `?x`; a step walked backwards (`?x ^:p ?y`) is checked as `?y :p ?x`, where upstream read it as a predicate named `~p` (2026-12-08), and a negated step (`!:p`) is not checked |
| `utils.py` | `src/sparql_llm/utils.py` | the endpoints metadata manager and its cache file left out |
| `loaders/sparql_examples_loader.py` | `src/sparql_llm/loaders/sparql_examples_loader.py` | each example keeps its IRI (`iri`), which the record names it by |
| `loaders/sparql_void_shapes_loader.py` | `src/sparql_llm/loaders/sparql_void_shapes_loader.py` | `labels_file`: the classes' labels read from a Turtle file instead of the endpoint |
| `vectordb.py` | `src/sparql_llm/vectordb.py` | without LanceDB since 2026-12-07 (its binary needs AVX2): the documents in `docs.json` and `vectors.npy`, the hybrid search (L2 vectors, BM25 with LanceDB's analyser, RRF k=60) in numpy; path, embedding model and cache as arguments instead of `settings`; the `entities` table left out |
| `formatting.py` | `src/sparql_llm/agent/nodes/retrieval_docs.py` (`_format_doc`, `format_docs`) | no `#+ endpoint:` line: the subject queries one graph |

Not copied: sparql-llm's agent loop (`agent/`), its MCP server (`mcp_server.py`) and the tools of the SIB resources
(`tools/`). KG_sparql_full keeps the loop every subject of this repository shares (`sut/common/langchain/`), runs the
`retrieve` step before the first turn, and writes the MCP server's three SPARQL tools in its own adapter
([../README.md](../README.md)).

A change made upstream is not followed: copy it here by hand, and say so in this table.
