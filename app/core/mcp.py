"""MCP client side of the tool wall (ADR-0008).

The agent never talks to a data source. It gets a Toolbox for one run: an MCP session to each
enabled server, their tools listed as `<server>__<tool>`, and one method to call a tool.
Servers run in-process for now; the same Client accepts a URL when one moves to its own service.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

from mcp import Client
from mcp.server.lowlevel import Server
from mcp.server.mcpserver import MCPServer
from mcp_types import TextContent, TextResourceContents

logger = logging.getLogger(__name__)

# What the toolbox can connect to in-process: a high-level or a low-level MCP server.
ServerLike = Server[Any] | MCPServer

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
    content: str  # for the model
    is_error: bool
    # What the browser may see instead of `content`, if the server provides it (its
    # structured result's "display" entry). Lets a server keep raw results and error details
    # away from the page.
    display: dict[str, Any] | None = None


class Toolbox:
    def __init__(
        self, clients: Mapping[str, Client], specs: list[ToolSpec], context: str = ""
    ) -> None:
        self._clients = clients
        self.specs = specs
        # The servers' resources (e.g. a table schema), added to the system prompt each run.
        self.context = context
        self._by_name = {spec.name: spec for spec in specs}

    @classmethod
    @asynccontextmanager
    async def open(cls, servers: Mapping[str, ServerLike]) -> AsyncGenerator[Toolbox]:
        """Open one MCP session per server for the length of a run."""
        async with AsyncExitStack() as stack:
            clients: dict[str, Client] = {}
            specs: list[ToolSpec] = []
            context: list[str] = []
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
                context.extend(await _read_resources(server_name, client))
            yield cls(clients, specs, "\n\n".join(context))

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
        structured: object = result.structured_content
        display: object = (
            cast(dict[str, object], structured).get("display")
            if isinstance(structured, dict)
            else None
        )
        return ToolOutcome(
            text,
            is_error=result.is_error,
            display=cast(dict[str, Any], display) if isinstance(display, dict) else None,
        )


async def _read_resources(server_name: str, client: Client) -> list[str]:
    """The text of every resource a server offers. A server without resources, or one whose
    resources can't be read right now, contributes nothing: chat still works without them."""
    try:
        listed = await client.list_resources()
        texts: list[str] = []
        for resource in listed.resources:
            read = await client.read_resource(resource.uri)
            texts.extend(c.text for c in read.contents if isinstance(c, TextResourceContents))
        return texts
    except Exception as error:
        logger.warning(
            "mcp_resources_unavailable",
            extra={"server": server_name, "error_type": type(error).__name__},
        )
        return []
