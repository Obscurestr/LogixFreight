"""Hybrid retriever: vector similarity (Chroma) + BM25, merged with Reciprocal Rank Fusion."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from agent.rag.ingest import COLLECTION, chroma_client

VECTOR_CANDIDATES = 10
BM25_CANDIDATES = 10
RRF_K = 60
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "my",
        "of",
        "on",
        "or",
        "the",
        "to",
        "what",
        "when",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
    ]
)


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9_]+", text.lower()) if t not in _STOPWORDS]


@dataclass
class _Doc:
    chunk_id: str
    text: str
    metadata: dict[str, Any]


class HybridRetriever:
    def __init__(
        self,
        chroma_dir: Path,
        model_name: str,
        default_top_k: int = 4,
        min_score: float = 0.3,
    ) -> None:
        from sentence_transformers import SentenceTransformer

        self.collection = chroma_client(chroma_dir).get_collection(COLLECTION)
        data = self.collection.get(include=["documents", "metadatas"])
        self.docs = [
            _Doc(cid, doc, dict(meta))
            for cid, doc, meta in zip(data["ids"], data["documents"], data["metadatas"], strict=True)
        ]
        if not self.docs:
            raise RuntimeError("Knowledge-base collection is empty - run `make ingest`.")
        self.model = SentenceTransformer(model_name)
        self.default_top_k = default_top_k
        self.min_score = min_score
        self._bm25_cache: dict[str | None, tuple[BM25Okapi, list[_Doc]]] = {}

    def count(self) -> int:
        return len(self.docs)

    def _bm25(self, category: str | None) -> tuple[BM25Okapi, list[_Doc]]:
        if category not in self._bm25_cache:
            docs = [d for d in self.docs if category is None or d.metadata.get("category") == category]
            corpus = [tokenize(f"{d.metadata['title']} {d.metadata['section']} {d.text}") for d in docs]
            self._bm25_cache[category] = (BM25Okapi(corpus), docs)
        return self._bm25_cache[category]

    def search(self, query: str, top_k: int | None = None, category: str | None = None) -> dict[str, Any]:
        k = top_k or self.default_top_k
        by_id = {d.chunk_id: d for d in self.docs}

        vector = self.model.encode([query], normalize_embeddings=True).tolist()
        res = self.collection.query(
            query_embeddings=vector,
            n_results=VECTOR_CANDIDATES,
            where={"category": category} if category else None,
        )
        vec_ids: list[str] = res["ids"][0]
        similarities = {
            cid: 1.0 - float(dist) for cid, dist in zip(vec_ids, res["distances"][0], strict=True)
        }

        bm25, docs = self._bm25(category)
        tokens = tokenize(query)
        bm25_ids: list[str] = []
        if tokens and docs:
            scores = bm25.get_scores(tokens)
            ranked = sorted(range(len(docs)), key=lambda i: scores[i], reverse=True)
            bm25_ids = [docs[i].chunk_id for i in ranked[:BM25_CANDIDATES] if scores[i] > 0]

        best_similarity = max(similarities.values(), default=0.0)
        if best_similarity < self.min_score:
            return {
                "results": [],
                "note": "NO_RELEVANT_DOCUMENTS",
                "best_similarity": round(best_similarity, 3),
            }

        fused: dict[str, float] = {}
        for ranking in (vec_ids, bm25_ids):
            for rank, cid in enumerate(ranking):
                fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
        top = sorted(fused, key=lambda cid: fused[cid], reverse=True)[:k]
        return {
            "results": [
                {
                    "source": by_id[cid].metadata["source"],
                    "doc_id": by_id[cid].metadata["doc_id"],
                    "title": by_id[cid].metadata["title"],
                    "section": by_id[cid].metadata["section"],
                    "category": by_id[cid].metadata["category"],
                    "text": by_id[cid].text,
                    "score": round(fused[cid], 4),
                }
                for cid in top
            ]
        }
