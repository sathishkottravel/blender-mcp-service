import asyncio
import os
import uuid
from typing import Annotated

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Response
from mcp.shared.exceptions import McpError
from pydantic import BaseModel, Field

from chat_agent.agent import run_agent
from chat_agent.auth import protected
from chat_agent.session_outputs import UUID_PATTERN
from chat_agent.mcp_client import (
    BLENDER_CONTAINER,
    MCP_MODE,
    blender_session,
    bridge_is_up,
    describe_target,
    list_tools,
)

app = FastAPI(
    title="SceneForge chat agent",
    # Keep the key entered with "Authorize" across page reloads.
    swagger_ui_parameters={"persistAuthorization": True},
)

# One Blender scene in the container: handle one MCP session at a time.
blender_lock = asyncio.Lock()


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = Field(
        default=None,
        pattern=UUID_PATTERN,
        description=(
            "Session to continue: outputs go to /output/<session_id>/. "
            "Omit it to start a new session; the response returns its id."
        ),
        examples=["3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"],
    )


# Sample prompts shown in the Swagger UI (/docs) "Examples" dropdown.
CHAT_EXAMPLES = {
    "inspect_scene": {
        "summary": "Inspect the scene",
        "description": "Read-only: Claude lists the objects through the Blender MCP.",
        "value": {
            "message": "What objects are in the Blender scene? "
                       "List each with its type."
        },
    },
    "add_and_export": {
        "summary": "Add a cube and export USD (new session)",
        "description": "Changes the scene and writes chat-test.usdc to a new "
                       "session folder, /output/<session_id>/ (output/ on the "
                       "host). The response returns the session_id.",
        "value": {
            "message": "Add a red cube named ChatCube at (0, 3, 0), "
                       "then export the scene to /output/chat-test.usdc"
        },
    },
    "render_in_session": {
        "summary": "Render a thumbnail (continue a session)",
        "description": "Renders preview.png into an existing session's folder. "
                       "Replace session_id with one from an earlier response.",
        "value": {
            "message": "Render a thumbnail of the scene to /output/preview.png",
            "session_id": "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f",
        },
    },
}


@app.get("/health")
async def health(response: Response):
    """Public health check for load balancers and Cloud Run probes.

    In direct mode (Blender in this container), also checks that the Blender
    bridge accepts connections, and returns 503 while it doesn't.
    """
    if MCP_MODE == "direct" and not await bridge_is_up():
        response.status_code = 503
        return {"status": "unavailable", "blender_bridge": "down"}

    return {"status": "ok"}


@app.get("/tools", dependencies=protected)
async def tools():
    """List the Blender MCP tools exposed by the Blender MCP server."""
    async with blender_lock:
        tool_list = await list_tools()

    return {
        "mcp_mode": MCP_MODE,
        "container": BLENDER_CONTAINER or None,
        "count": len(tool_list),
        "tools": [
            {"name": t["name"], "description": t["description"]}
            for t in tool_list
        ],
    }


@app.post("/chat", dependencies=protected)
async def chat(
    request: Annotated[ChatRequest, Body(openapi_examples=CHAT_EXAMPLES)],
):
    """Send a message to Claude, which drives Blender through the Docker MCP.

    Outputs go to /output/<session_id>/. Pass the session_id from an earlier
    response to keep writing to the same folder.
    """

    session_id = (request.session_id or str(uuid.uuid4())).lower()

    async with blender_lock:
        try:
            async with blender_session() as session:
                return await run_agent(request.message, session, session_id)
        except Exception as exc:
            mcp_error = find_mcp_error(exc)
            if mcp_error is None:
                raise
            if MCP_MODE == "docker-exec":
                hint = (
                    f"Check `docker ps -a` and `docker logs {BLENDER_CONTAINER}` "
                    f"(exit code 137 means out of memory)."
                )
            else:
                hint = "Check the container logs; Blender may have run out of memory."
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Lost the Blender MCP connection to {describe_target()}: "
                    f"{mcp_error}. {hint}"
                ),
            ) from exc


def find_mcp_error(exc: BaseException) -> McpError | None:
    """Find an McpError, which anyio task groups may wrap in an ExceptionGroup."""
    if isinstance(exc, McpError):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for inner in exc.exceptions:
            if (found := find_mcp_error(inner)) is not None:
                return found
    return None


def run() -> None:
    """Entry point for `uv run chat-agent`."""
    uvicorn.run(
        "chat_agent.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
    )
