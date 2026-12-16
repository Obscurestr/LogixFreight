"""Hybrid retriever: vector similarity + BM25, merged with Reciprocal Rank Fusion.

The vector side is pluggable: Chroma + sentence-transformers locally (`make ingest`), or a static
index (precomputed embeddings + ONNX query encoder) for the serverless deployment. Both use the same
model and cosine similarity, so ranking and the relevance threshold behave the same.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from rank_bm25 import BM25Okapi

STATIC_CHUNKS = "chunks.json"
STATIC_EMBEDDINGS = "embeddings.npy"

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


class VectorIndex(Protocol):
    def query(self, text: str, n: int, category: str | None) -> list[tuple[str, float]]:
        """Return up to `n` (chunk_id, cosine similarity) pairs, best first."""
        ...


class ChromaVectorIndex:
    def __init__(self, collection: Any, model: Any) -> None:
        self.collection = collection
        self.model = model

    def query(self, text: str, n: int, category: str | None) -> list[tuple[str, float]]:
        vector = self.model.encode([text], normalize_embeddings=True).tolist()
        res = self.collection.query(
            query_embeddings=vector, n_results=n, where={"category": category} if category else None
        )
        pairs = zip(res["ids"][0], res["distances"][0], strict=True)
        return [(cid, 1.0 - float(dist)) for cid, dist in pairs]


class Encoder(Protocol):
    def encode(self, texts: list[str]) -> Any: ...


class StaticVectorIndex:
    """Exact cosine search over a small in-memory matrix of normalised embeddings."""

    def __init__(self, ids: list[str], categories: list[str], matrix: Any, encoder: Encoder) -> None:
        self.ids = ids
        self.categories = np.array(categories)
        self.matrix = np.asarray(matrix, dtype=np.float32)
        self.encoder = encoder

    def query(self, text: str, n: int, category: str | None) -> list[tuple[str, float]]:
        q = np.asarray(self.encoder.encode([text]), dtype=np.float32)[0]
        sims = self.matrix @ q
        candidates = np.flatnonzero(self.categories == category) if category else np.arange(len(self.ids))
        best = candidates[np.argsort(-sims[candidates], kind="stable")[:n]]
        return [(self.ids[i], float(sims[i])) for i in best]


def export_static_index(chunks: list[Any], vectors: Any, out_dir: Path) -> None:
    """Write the chunk texts/metadata and their embeddings for `HybridRetriever.from_static`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [{"chunk_id": c.chunk_id, "text": c.text, "metadata": c.metadata} for c in chunks]
    (out_dir / STATIC_CHUNKS).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    np.save(out_dir / STATIC_EMBEDDINGS, np.asarray(vectors, dtype=np.float32))


class HybridRetriever:
    def __init__(
        self,
        docs: list[_Doc],
        vector_index: VectorIndex,
        default_top_k: int = 4,
        min_score: float = 0.3,
    ) -> None:
        if not docs:
            raise RuntimeError("Knowledge-base collection is empty - run `make ingest`.")
        self.docs = docs
        self.vector_index = vector_index
        self.default_top_k = default_top_k
        self.min_score = min_score
        self._bm25_cache: dict[str | None, tuple[BM25Okapi, list[_Doc]]] = {}

    @classmethod
    def from_chroma(
        cls, chroma_dir: Path, model_name: str, default_top_k: int = 4, min_score: float = 0.3
    ) -> HybridRetriever:
        from sentence_transformers import SentenceTransformer

        from agent.rag.ingest import COLLECTION, chroma_client

        collection = chroma_client(chroma_dir).get_collection(COLLECTION)
        data = collection.get(include=["documents", "metadatas"])
        docs = [
            _Doc(cid, doc, dict(meta))
            for cid, doc, meta in zip(data["ids"], data["documents"], data["metadatas"], strict=True)
        ]
        index = ChromaVectorIndex(collection, SentenceTransformer(model_name))
        return cls(docs, index, default_top_k=default_top_k, min_score=min_score)

    @classmethod
    def from_static(
        cls,
        index_dir: Path,
        encoder: Encoder | None = None,
        model_dir: Path | None = None,
        default_top_k: int = 4,
        min_score: float = 0.3,
    ) -> HybridRetriever:
        rows = json.loads((index_dir / STATIC_CHUNKS).read_text(encoding="utf-8"))
        matrix = np.load(index_dir / STATIC_EMBEDDINGS)
        if len(rows) != len(matrix):
            raise RuntimeError(
                f"Static index in {index_dir} is inconsistent: {len(rows)} chunks, {len(matrix)} vectors"
            )
        if encoder is None:
            from agent.rag.encoder import OnnxSentenceEncoder

            if model_dir is None:
                raise ValueError("from_static needs an encoder or a model_dir")
            encoder = OnnxSentenceEncoder(model_dir)
        docs = [_Doc(r["chunk_id"], r["text"], dict(r["metadata"])) for r in rows]
        index = StaticVectorIndex(
            [d.chunk_id for d in docs], [str(d.metadata.get("category", "")) for d in docs], matrix, encoder
        )
        return cls(docs, index, default_top_k=default_top_k, min_score=min_score)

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

        hits = self.vector_index.query(query, VECTOR_CANDIDATES, category)
        vec_ids = [cid for cid, _ in hits]
        similarities = dict(hits)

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
