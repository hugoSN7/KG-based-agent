"""How retrieved documents are written for the model, from sparql-llm's `agent/nodes/retrieval_docs.py`.

Copied from sib-swiss/sparql-llm at 42a6f16 (MIT, LICENSE.txt). What changed: a query example's code block carries
no `#+ endpoint:` line, and a class schema names no endpoint. sparql-llm serves several endpoints and asks the model
to name the one a query runs on; this subject queries one graph, and `execute_sparql_query` takes no endpoint. An
update example (KG_sparql_full's `execute_sparql_update`) is in a `sparql` block, as a query example is.
"""
from typing import Any


def _format_doc(doc: dict[str, Any]) -> str:
    """Format a single document, with its answer in a code block for query examples and classes schemas."""
    if doc["answer"]:
        doc_lang = ""
        doc_type = doc["doc_type"].lower()
        if "query" in doc_type or "update" in doc_type:
            doc_lang = "sparql"
        elif "schema" in doc_type:
            doc_lang = "shex"
        return f"\n{doc['question']}:\n\n```{doc_lang}\n{doc['answer']}\n```\n"
    return f"\n{doc['question']}\n"


def format_docs(docs: list[dict[str, Any]] | None) -> str:
    """Format a list of retrieved documents."""
    if not docs:
        return ""
    return "\n\n---\n\n".join(_format_doc(doc) for doc in docs)
