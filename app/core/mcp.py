"""MCP client side of the tool wall (ADR-0008).

The agent never talks to a data source. It gets a Toolbox for one run: an MCP session to each
enabled server, their tools listed as `<server>__<tool>`, and one method to call a tool.
Servers run in-process for now; the same Client accepts a URL when one moves to its own service.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import TextContent

SEPARATOR = "__"


@dataclass(frozen=True)
class ToolSpec:
    name: str  # what the model sees: <server>__<tool>
    server: str
    tool: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool


class Toolbox:
    def __init__(self, clients: Mapping[str, Client], specs: list[ToolSpec]) -> None:
        self._clients = clients
        self.specs = specs
        self._by_name = {spec.name: spec for spec in specs}

    @classmethod
    @asynccontextmanager
    async def open(cls, servers: Mapping[str, MCPServer]) -> AsyncGenerator[Toolbox]:
        """Open one MCP session per server for the length of a run."""
        async with AsyncExitStack() as stack:
            clients: dict[str, Client] = {}
            specs: list[ToolSpec] = []
            for server_name, server in servers.items():
                # "legacy" speaks real MCP JSON-RPC over an in-memory transport.
                client = await stack.enter_async_context(Client(server, mode="legacy"))
                clients[server_name] = client
                for tool in (await client.list_tools()).tools:
                    specs.append(
                        ToolSpec(
                            name=f"{server_name}{SEPARATOR}{tool.name}",
                            server=server_name,
                            tool=tool.name,
                            description=tool.description or "",
                            input_schema=tool.input_schema,
                        )
                    )
            yield cls(clients, specs)

    def llm_tools(self) -> list[dict[str, Any]]:
        """The tools in the function-calling format the LLM API expects."""
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.input_schema,
                },
            }
            for spec in self.specs
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        spec = self._by_name.get(name)
        if spec is None:
            return ToolOutcome(f"Unknown tool: {name}", is_error=True)
        result = await self._clients[spec.server].call_tool(spec.tool, arguments)
        text = "\n".join(block.text for block in result.content if isinstance(block, TextContent))
        return ToolOutcome(text, is_error=result.is_error)
