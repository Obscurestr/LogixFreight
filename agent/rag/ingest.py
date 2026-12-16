"""Build the knowledge-base index (`make ingest`). Idempotent: drops and rebuilds the collection."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings

from agent.config import get_settings
from agent.rag.chunker import Chunk, embedding_text, load_kb

COLLECTION = "logix_kb"


def chroma_client(path: Path) -> Any:
    return chromadb.PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))


def build_index(kb_dir: Path, chroma_dir: Path, model_name: str) -> list[Chunk]:
    from sentence_transformers import SentenceTransformer

    chunks = load_kb(kb_dir)
    if not chunks:
        raise RuntimeError(f"No knowledge-base documents found in {kb_dir}")
    model = SentenceTransformer(model_name)
    texts = [embedding_text(c) for c in chunks]
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()

    client = chroma_client(chroma_dir)
    with contextlib.suppress(Exception):  # the collection may not exist yet
        client.delete_collection(COLLECTION)
    collection = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
    collection.add(
        ids=[c.chunk_id for c in chunks],
        documents=[c.text for c in chunks],
        embeddings=vectors,
        metadatas=[c.metadata for c in chunks],
    )
    return chunks


def main() -> None:
    settings = get_settings()
    chunks = build_index(settings.kb_dir, settings.chroma_dir, settings.embedding_model)
    docs = sorted({c.metadata["doc_id"] for c in chunks})
    print(f"Indexed {len(chunks)} chunks from {len(docs)} documents into {settings.chroma_dir}")


if __name__ == "__main__":
    main()
