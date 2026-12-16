"""Retrieval quality over the real KB (spec phase 4): hit@4 >= 0.85 on question -> doc_id pairs.

The first 15 pairs are the spec set; the rest cover the documents added after phase 4.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.config import Settings
from agent.rag.ingest import build_index, build_static_index
from agent.rag.retriever import HybridRetriever

pytestmark = pytest.mark.rag

PAIRS = [
    ("What is the SLA for EXPRESS within the region?", "sla-policy"),
    ("How many business days does STANDARD delivery take to Vienna?", "sla-policy"),
    ("What should I do when a shipment is delayed by more than 72 hours?", "delay-handling-sop"),
    ("Who do I escalate a CRITICAL delay to and how fast?", "escalation-matrix"),
    (
        "A PLATINUM customer's shipment is 3 days late - what compensation do they get?",
        "customer-compensation-policy",
    ),
    ("What's the policy for damaged shipments?", "claims-process"),
    ("When is a shipment declared lost?", "claims-process"),
    ("Why would a parcel be held at customs between Serbia and the EU?", "customs-guide"),
    ("What does exception code ADDRESS_ISSUE mean?", "exception-codes"),
    ("What is the cut-off time for BalkanLine?", "carrier-balkanline"),
    ("How do I escalate a problem with Alpine Cargo?", "carrier-alpine-cargo"),
    ("Do customers have to pay customs duties?", "faq-customer"),
    ("What happens when a hub is above 90% utilization?", "hub-operations"),
    ("What are the working hours of the Novi Sad hub?", "hub-operations"),
    ("Which delays are excluded from the SLA?", "sla-policy"),
    ("What does the status AT_HUB mean?", "shipment-status-glossary"),
    ("What should I do when a carrier is DEGRADED?", "shipment-status-glossary"),
    ("Can a viewer open an incident, and what fields does an incident need?", "incident-management"),
    ("What is the incident lifecycle from OPEN to CLOSED?", "incident-management"),
    ("What happens after the second failed delivery attempt?", "returns-failed-delivery"),
    ("Who pays for the return when the recipient refuses the parcel?", "returns-failed-delivery"),
    ("What is the maximum weight and size of a parcel?", "packaging-labelling"),
    ("Where should the shipping label go on a multi-parcel shipment?", "packaging-labelling"),
    ("Can we ship lithium batteries?", "dangerous-goods"),
    ("Which items are prohibited?", "dangerous-goods"),
    ("Does the SLA still apply during the Black Friday peak?", "seasonal-operations"),
    ("Is snow on the roads force majeure?", "seasonal-operations"),
    ("Is Orthodox Christmas a business day for deliveries?", "public-holidays"),
    ("How do I count business days for the delivery window?", "public-holidays"),
]


@pytest.fixture(scope="module")
def chroma_retriever(tmp_path_factory: pytest.TempPathFactory) -> HybridRetriever:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    chroma_dir: Path = tmp_path_factory.mktemp("chroma")
    build_index(settings.kb_dir, chroma_dir, settings.embedding_model)
    return HybridRetriever.from_chroma(
        chroma_dir, settings.embedding_model, default_top_k=4, min_score=settings.rag_min_score
    )


@pytest.fixture(scope="module")
def static_retriever(tmp_path_factory: pytest.TempPathFactory) -> HybridRetriever:
    """Serverless backend: precomputed embeddings + ONNX encoder (downloads the ONNX model once)."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    index_dir: Path = tmp_path_factory.mktemp("kb_index")
    build_static_index(settings.kb_dir, index_dir, settings.onnx_model_dir)
    return HybridRetriever.from_static(
        index_dir, model_dir=settings.onnx_model_dir, default_top_k=4, min_score=settings.rag_min_score
    )


@pytest.fixture(scope="module", params=["chroma", "static"])
def retriever(request: pytest.FixtureRequest) -> HybridRetriever:
    fixture: HybridRetriever = request.getfixturevalue(f"{request.param}_retriever")
    return fixture


def test_backends_agree(chroma_retriever: HybridRetriever, static_retriever: HybridRetriever) -> None:
    questions = [q for q, _ in PAIRS] + ["What's the weather in Paris?", "Write me a poem about the sea"]
    for q in questions:
        a, b = chroma_retriever.search(q), static_retriever.search(q)
        assert [r["doc_id"] for r in a["results"]] == [r["doc_id"] for r in b["results"]], q
        assert a.get("note") == b.get("note"), q


def test_hit_at_4(retriever: HybridRetriever) -> None:
    misses = []
    for question, doc_id in PAIRS:
        got = [r["doc_id"] for r in retriever.search(question)["results"]]
        if doc_id not in got:
            misses.append((question, doc_id, got))
    hit_rate = 1 - len(misses) / len(PAIRS)
    assert hit_rate >= 0.85, misses


def test_results_carry_source_and_section(retriever: HybridRetriever) -> None:
    results = retriever.search("What is the SLA for EXPRESS within the region?")["results"]
    assert len(results) == 4
    top = results[0]
    assert top["source"] == "sla-policy.md" and top["section"] and top["text"]


def test_off_topic_returns_no_relevant_documents(retriever: HybridRetriever) -> None:
    for q in ("Give me a recipe for lasagna", "Who won the football world cup?"):
        out = retriever.search(q)
        assert out["results"] == [] and out["note"] == "NO_RELEVANT_DOCUMENTS"


def test_category_filter_and_top_k(retriever: HybridRetriever) -> None:
    out = retriever.search("escalation contact", top_k=2, category="carrier")
    assert len(out["results"]) == 2
    assert all(r["category"] == "carrier" for r in out["results"])


def test_idempotent_ingest(tmp_path: Path) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    first = build_index(settings.kb_dir, tmp_path, settings.embedding_model)
    second = build_index(settings.kb_dir, tmp_path, settings.embedding_model)
    r = HybridRetriever.from_chroma(tmp_path, settings.embedding_model)
    assert len(first) == len(second) == r.count()
