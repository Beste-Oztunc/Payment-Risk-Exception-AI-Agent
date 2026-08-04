from __future__ import annotations

from typing import Any

from mcp import Client


class MCPToolClient:
    """Adapter around the official MCP Python client."""

    def __init__(self, server_url: str):
        self.server_url = server_url

    async def list_tools(self) -> list[dict[str, Any]]:
        async with Client(self.server_url) as client:
            result = await client.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in result.tools
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        async with Client(self.server_url) as client:
            result = await client.call_tool(name, arguments)
        if result.is_error:
            text = " ".join(getattr(block, "text", "") for block in result.content).strip()
            raise RuntimeError(text or f"MCP tool {name} returned an error")
        if result.structured_content is not None:
            content = result.structured_content
            if isinstance(content, dict) and set(content) == {"result"}:
                return content["result"]
            return content
        return {"content": [getattr(block, "text", "") for block in result.content]}
