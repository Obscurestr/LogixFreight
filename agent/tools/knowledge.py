"""search_knowledge_base: hybrid RAG over the Logix Freight knowledge base."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from agent.tools.registry import Tool, ToolContext

Category = Literal["policy", "procedure", "carrier", "customs", "operations", "customer", "reference"]


class KnowledgeInput(BaseModel):
    query: str = Field(min_length=2, max_length=500, description="Natural-language search query.")
    top_k: int | None = Field(
        default=None, ge=1, le=10, description="Number of chunks to return (default 4)."
    )
    category: Category | None = Field(default=None, description="Optional document category filter.")


async def search_knowledge_base(args: KnowledgeInput, ctx: ToolContext) -> dict[str, Any]:
    if ctx.retriever is None:
        return {
            "error": "KNOWLEDGE_BASE_UNAVAILABLE",
            "message": "The knowledge base index is not available.",
        }
    return ctx.retriever.search(args.query, top_k=args.top_k, category=args.category)


TOOLS = [
    Tool(
        name="search_knowledge_base",
        description=(
            "Search the internal Logix Freight knowledge base (SLA policy, delay-handling SOP, escalation "
            "matrix, compensation policy, claims, customs, carrier guides, exception codes, hub operations, "
            "customer FAQ). Returns text chunks with doc_id and section. ALWAYS call this before answering "
            "any question about rules, policies or procedures, e.g. 'What is the SLA for EXPRESS?'."
        ),
        input_model=KnowledgeInput,
        handler=search_knowledge_base,
    )
]
