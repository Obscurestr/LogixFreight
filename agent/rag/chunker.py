"""Markdown chunker: split by H2/H3 headings, max ~400 tokens per chunk, 50-token overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

MAX_TOKENS = 400
OVERLAP_TOKENS = 50
TOKENS_PER_WORD = 4 / 3  # rough English average for sub-word tokenizers

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*$")


@dataclass
class Chunk:
    chunk_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


def parse_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    match = _FRONT_MATTER.match(raw)
    if not match:
        raise ValueError("Missing YAML front matter")
    meta = yaml.safe_load(match.group(1)) or {}
    required = {"title", "doc_id", "category", "last_updated", "version"}
    if missing := required - set(meta):
        raise ValueError(f"Front matter missing fields: {sorted(missing)}")
    return meta, raw[match.end() :]


def estimate_tokens(text: str) -> int:
    return round(len(text.split()) * TOKENS_PER_WORD)


def _sections(body: str) -> list[tuple[str, str]]:
    """Split the body into (section path, text) at H2/H3 headings. H1 is the document title."""
    sections: list[tuple[str, str]] = []
    h2 = h3 = ""
    buf: list[str] = []

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            path = " > ".join(p for p in (h2, h3) if p) or "Introduction"
            sections.append((path, text))
        buf.clear()

    for line in body.splitlines():
        m = _HEADING.match(line)
        if m and len(m.group(1)) in (2, 3):
            flush()
            if len(m.group(1)) == 2:
                h2, h3 = m.group(2), ""
            else:
                h3 = m.group(2)
        elif m:  # H1: skip, the title is in the metadata
            continue
        else:
            buf.append(line)
    flush()
    return sections


def _windows(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    words = text.split(" ")
    max_words = max(1, int(max_tokens / TOKENS_PER_WORD))
    overlap_words = int(overlap_tokens / TOKENS_PER_WORD)
    if len(text.split()) <= max_words:
        return [text]
    out: list[str] = []
    start = 0
    while start < len(words):
        end = min(len(words), start + max_words)
        out.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start = end - overlap_words
    return out


def chunk_markdown(raw: str, source: str) -> list[Chunk]:
    meta, body = parse_front_matter(raw)
    chunks: list[Chunk] = []
    for section, text in _sections(body):
        for i, piece in enumerate(_windows(text, MAX_TOKENS, OVERLAP_TOKENS)):
            chunk_id = f"{meta['doc_id']}::{len(chunks):03d}"
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    text=piece,
                    metadata={
                        "doc_id": str(meta["doc_id"]),
                        "title": str(meta["title"]),
                        "section": section if i == 0 else f"{section} (part {i + 1})",
                        "category": str(meta["category"]),
                        "source": source,
                        "version": str(meta["version"]),
                        "last_updated": str(meta["last_updated"]),
                    },
                )
            )
    return chunks


def load_kb(kb_dir: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(kb_dir.rglob("*.md")):
        source = path.relative_to(kb_dir).as_posix()
        chunks.extend(chunk_markdown(path.read_text(encoding="utf-8"), source))
    return chunks


def embedding_text(chunk: Chunk) -> str:
    """Text that is embedded / indexed: title and section give the chunk context."""
    return f"{chunk.metadata['title']} - {chunk.metadata['section']}\n{chunk.text}"
