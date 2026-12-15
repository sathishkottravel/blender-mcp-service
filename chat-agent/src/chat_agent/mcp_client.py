"""Connection to the Blender Lab MCP server running inside the Docker container.

The MCP server is a stdio process, started on demand with
`docker exec -i <container> <command>`. It talks to the Blender add-on's bridge
on localhost:9876 inside the container, so that port never leaves the container.
"""

import asyncio
import os
import shlex
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

# By default, start the Blender Lab MCP stdio server inside the running
# "blender-mcp-service" container (see the repository README and Dockerfile).
BLENDER_CONTAINER = os.getenv("BLENDER_CONTAINER", "blender-mcp-service")
BLENDER_MCP_COMMAND = os.getenv(
    "BLENDER_MCP_COMMAND", "/opt/blender-lab-mcp/bin/blender-mcp"
)

server_params = StdioServerParameters(
    command="docker",
    args=[
        "exec", "-i",
        BLENDER_CONTAINER,
        *shlex.split(BLENDER_MCP_COMMAND)
    ]
)


@asynccontextmanager
async def blender_session() -> AsyncGenerator[ClientSession]:
    """Open an initialized MCP session to Blender in the Docker container."""
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


def to_claude_tools(mcp_tools) -> list[dict]:
    """Convert MCP tool definitions to Claude API tool definitions."""
    return [
        {
            "name": tool.name,
            "description": tool.description or "",
            "input_schema": tool.inputSchema,
        }
        for tool in mcp_tools
    ]


async def list_tools(session: ClientSession | None = None) -> list[dict]:
    """List the Blender MCP tools as Claude tool definitions.

    Uses the given session, or opens a short-lived one to the container.
    """
    if session is not None:
        return to_claude_tools((await session.list_tools()).tools)

    async with blender_session() as new_session:
        return to_claude_tools((await new_session.list_tools()).tools)


async def main():
    async with blender_session() as session:

        # Discover available tools
        tools = await list_tools(session)
        print(f"{len(tools)} tools from container '{BLENDER_CONTAINER}':")
        for tool in tools:
            print(" -", tool["name"])

        # Execute a Blender tool (Blender Lab MCP tool names)
        result = await session.call_tool(
            "get_objects_summary",
            arguments={}
        )

        print(result.content)


if __name__ == "__main__":
    asyncio.run(main())
