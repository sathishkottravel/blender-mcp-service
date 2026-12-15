"""Connection to the Blender Lab MCP server.

The MCP server is a stdio process, started on demand for each session. It talks
to the Blender add-on's bridge on localhost:9876, which never leaves the
container. Two modes:

- docker-exec (default, agent on the host): BLENDER_CONTAINER names the
  container, and the server starts with `docker exec -i <container> <command>`.
- direct (agent in the same container as Blender, e.g. Cloud Run): set
  BLENDER_CONTAINER to an empty string, and <command> starts as a child process.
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
# An empty value (BLENDER_CONTAINER=) selects direct mode.
BLENDER_CONTAINER = os.getenv("BLENDER_CONTAINER", "blender-mcp-service").strip()
BLENDER_MCP_COMMAND = os.getenv(
    "BLENDER_MCP_COMMAND", "/opt/blender-lab-mcp/bin/blender-mcp"
)
MCP_MODE = "docker-exec" if BLENDER_CONTAINER else "direct"

# Blender add-on bridge, checked by /health in direct mode.
BLENDER_BRIDGE_HOST = os.getenv("BLENDER_BRIDGE_HOST", "127.0.0.1")
BLENDER_BRIDGE_PORT = int(os.getenv("BLENDER_BRIDGE_PORT", "9876"))

_command = shlex.split(BLENDER_MCP_COMMAND)

if MCP_MODE == "docker-exec":
    server_params = StdioServerParameters(
        command="docker",
        args=["exec", "-i", BLENDER_CONTAINER, *_command],
    )
else:
    server_params = StdioServerParameters(command=_command[0], args=_command[1:])


def describe_target() -> str:
    """Human-readable description of where the MCP server runs."""
    if MCP_MODE == "docker-exec":
        return f"container '{BLENDER_CONTAINER}' (docker exec)"
    return "this container (direct)"


async def bridge_is_up(timeout: float = 2.0) -> bool:
    """Whether the Blender add-on bridge accepts TCP connections."""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(BLENDER_BRIDGE_HOST, BLENDER_BRIDGE_PORT),
            timeout,
        )
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    await writer.wait_closed()
    return True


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
        print(f"{len(tools)} tools from {describe_target()}:")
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
