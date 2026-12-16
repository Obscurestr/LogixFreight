"""Tool catalogue."""

from __future__ import annotations

from agent.tools import actions, carriers, delays, disruptions, knowledge, orders, shipments, warehouses
from agent.tools.registry import Tool, ToolContext, ToolOutcome, ToolRegistry

ALL_TOOLS: list[Tool] = [
    *shipments.TOOLS,
    *orders.TOOLS,
    *delays.TOOLS,
    *carriers.TOOLS,
    *disruptions.TOOLS,
    *warehouses.TOOLS,
    *knowledge.TOOLS,
    *actions.TOOLS,
]


def build_registry() -> ToolRegistry:
    return ToolRegistry(ALL_TOOLS)


__all__ = ["ALL_TOOLS", "Tool", "ToolContext", "ToolOutcome", "ToolRegistry", "build_registry"]
