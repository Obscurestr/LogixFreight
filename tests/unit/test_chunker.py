from __future__ import annotations

from pathlib import Path

import pytest

from agent.rag.chunker import (
    MAX_TOKENS,
    chunk_markdown,
    embedding_text,
    estimate_tokens,
    load_kb,
    parse_front_matter,
)

DOC = """---
title: Test Doc
doc_id: test-doc
category: policy
last_updated: 2026-01-01
version: 1.0
---

# Test Doc

Intro paragraph.

## Section A

Alpha text.

### Sub A1

Alpha one text.

## Section B

Beta text.
"""


def test_front_matter_required() -> None:
    with pytest.raises(ValueError, match="Missing YAML"):
        parse_front_matter("# no front matter")
    with pytest.raises(ValueError, match="missing fields"):
        parse_front_matter("---\ntitle: x\n---\nbody")


def test_chunks_follow_headings() -> None:
    chunks = chunk_markdown(DOC, "test-doc.md")
    assert [c.metadata["section"] for c in chunks] == [
        "Introduction",
        "Section A",
        "Section A > Sub A1",
        "Section B",
    ]
    assert chunks[2].text == "Alpha one text."
    meta = chunks[0].metadata
    assert meta["doc_id"] == "test-doc" and meta["category"] == "policy" and meta["source"] == "test-doc.md"
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert embedding_text(chunks[1]).startswith("Test Doc - Section A\n")


def test_long_section_is_windowed_with_overlap() -> None:
    words = [f"w{i}" for i in range(700)]
    doc = DOC.replace("Beta text.", " ".join(words))
    chunks = [c for c in chunk_markdown(doc, "x.md") if c.metadata["section"].startswith("Section B")]
    assert len(chunks) >= 3
    assert chunks[1].metadata["section"] == "Section B (part 2)"
    assert all(estimate_tokens(c.text) <= MAX_TOKENS + 2 for c in chunks)
    first, second = chunks[0].text.split(), chunks[1].text.split()
    overlap = set(first) & set(second)
    assert 30 <= len(overlap) <= 40  # ~50 tokens
    assert chunks[-1].text.split()[-1] == "w699"


def test_real_kb_is_valid() -> None:
    chunks = load_kb(Path("data/kb"))
    docs = {c.metadata["doc_id"] for c in chunks}
    assert {"sla-policy", "claims-process", "customer-compensation-policy", "carrier-balkanline"} <= docs
    assert len(docs) >= 10
    assert all(estimate_tokens(c.text) <= MAX_TOKENS + 2 for c in chunks)
