"""The retrieval's store without LanceDB: its analyser, BM25, the RRF fusion and what a search refuses."""
from __future__ import annotations

import numpy as np
import pytest
from langchain_core.documents import Document

from sut.KG_sparql_full.sparql_llm import vectordb


class AxisEmbedding:
    """Each text is the unit vector of the axis its first word names (`x`, `y`, `z`), or the diagonal."""
    name = "axes"

    def generate_embeddings(self, texts):
        axes = {"x": [1.0, 0.0, 0.0], "y": [0.0, 1.0, 0.0], "z": [0.0, 0.0, 1.0]}
        return [np.asarray(axes.get(text.split()[0], [0.577, 0.577, 0.577]), dtype=np.float32) for text in texts]


def doc(question: str, answer: str, doc_type: str = "example") -> Document:
    return Document(page_content=question, metadata={"doc_type": doc_type, "answer": answer, "iri": answer})


@pytest.fixture
def stored(tmp_path):
    vectordb.index_docs([
        doc("x the firewall rules of a ruleset", "q1"),
        doc("y routes of the router", "q2"),
        doc("z interfaces that are down", "q3"),
        doc("x firewall zones", "q4", doc_type="class"),
    ], tmp_path, AxisEmbedding())
    return tmp_path


def test_the_analyser_stems_drops_stop_words_and_long_words():
    assert vectordb.tokens("The Interfaces of the Firewall were running") == ["interfac", "firewal", "run"]
    assert vectordb.tokens("eth2.120 admin_state") == ["eth2", "120", "admin", "state"]
    assert vectordb.tokens("a" * 40 + " ok") == ["ok"]
    assert vectordb.tokens("Café réseau") == ["cafe", "reseau"]


def test_the_stop_words_are_lancedbs_english_list():
    assert len(vectordb.STOP_WORDS) == 149
    assert {"ourselves", "should've", "that'll"} <= vectordb.STOP_WORDS
    # NLTK's negations are not in it.
    assert not {"not", "no", "nor", "mightn't", "wouldn't"} & vectordb.STOP_WORDS


def test_a_search_fuses_vectors_and_full_text_by_rrf(stored):
    hits = vectordb.search_docs(["x firewall"], stored, AxisEmbedding(), limit=4)
    # By vector q1 and q4 are both at distance 0: q1 first, in the index's order. By BM25 the shorter q4 is first.
    # Each scores 1/61 + 1/62, and the tie keeps the vector order: q1, then q4.
    assert [item["answer"] for item in hits[:2]] == ["q1", "q4"]
    assert hits[0]["_relevance_score"] == hits[1]["_relevance_score"] == float(np.float32(1 / 61 + 1 / 62))
    # The others only by vector, at ranks 3 and 4.
    assert [item["answer"] for item in hits[2:]] == ["q2", "q3"]
    assert hits[2]["_relevance_score"] == float(np.float32(1 / 63))
    assert set(hits[0]) == {"doc_type", "question", "answer", "endpoint_url", "iri", "_relevance_score"}


def test_full_text_finds_only_what_holds_a_word_of_the_query(stored):
    by_text = vectordb._text_ranks(vectordb._stored(stored), [0, 1, 2, 3], "router routes", 10)
    assert by_text == [1]


def test_where_keeps_its_documents_and_limit_bounds_each_search(stored):
    hits = vectordb.search_docs(["y routes"], stored, AxisEmbedding(), where=lambda row: row["doc_type"] == "class")
    assert [item["answer"] for item in hits] == ["q4"]
    assert len(vectordb.search_docs(["z down"], stored, AxisEmbedding(), limit=2)) == 2


def test_a_search_is_deduplicated_across_its_queries(stored):
    hits = vectordb.search_docs(["x firewall", "x firewall rules"], stored, AxisEmbedding(), limit=1)
    assert [item["answer"] for item in hits] == ["q1"]


def test_an_index_searched_with_another_model_or_missing_is_refused(stored, tmp_path):
    class Other(AxisEmbedding):
        name = "other"

    with pytest.raises(LookupError, match="embedded with 'axes'"):
        vectordb.search_docs(["x"], stored, Other())
    with pytest.raises(LookupError, match="empty"):
        vectordb.search_docs(["x"], tmp_path / "none", AxisEmbedding())
    assert vectordb.count_docs(stored) == 4
    assert vectordb.count_docs(tmp_path / "none") == 0
