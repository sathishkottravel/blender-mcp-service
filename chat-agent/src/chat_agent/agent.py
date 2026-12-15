import logging
import os

from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.types import CallToolResult, ImageContent, TextContent

from chat_agent.mcp_client import list_tools

# Load .env before creating the client, which reads ANTHROPIC_API_KEY.
load_dotenv()

logger = logging.getLogger("uvicorn.error")

client = AsyncAnthropic()

AGENT_TOOL_CALL_LIMIT = int(os.getenv("AGENT_TOOL_CALL_LIMIT", 20))

SYSTEM_PROMPT = """\
You control a running Blender instance through the Blender MCP tools.
Blender runs headless inside a Docker container (Linux, no GPU).

- Always use the tools to inspect or change the scene; never guess its contents.
- Use execute_blender_code to run bpy Python for creating, editing or exporting.
- Inspect the scene (for example with get_objects_summary) before and after changes.
- Save exports and renders under /output, which is shared with the host.
- Finish with a short summary of what you changed and any files you wrote.
"""


def to_tool_result_content(result: CallToolResult) -> list[dict]:
    """Convert MCP tool output into Claude tool_result content blocks."""
    blocks = []
    for item in result.content:
        if isinstance(item, TextContent):
            blocks.append({"type": "text", "text": item.text})
        elif isinstance(item, ImageContent):
            blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": item.mimeType,
                    "data": item.data,
                },
            })
        else:
            blocks.append({"type": "text", "text": item.model_dump_json()})
    return blocks or [{"type": "text", "text": "(no output)"}]


async def run_agent(prompt: str, session: ClientSession) -> dict:
    """Run the Claude tool-calling loop against the Blender MCP session.

    Returns the final answer and the MCP tool calls that were made.
    """
    tools = await list_tools(session)

    messages = [
        {"role": "user", "content": prompt}
    ]
    tool_calls = []

    # Agentic tool-calling loop
    for _ in range(AGENT_TOOL_CALL_LIMIT):

        response = await client.messages.create(
            model=os.environ["CLAUDE_MODEL"],
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            messages=messages,
            tools=tools
        )

        if response.stop_reason == "end_turn":
            answer = "\n".join(
                block.text
                for block in response.content
                if block.type == "text"
            )
            return {"answer": answer, "tool_calls": tool_calls}

        if response.stop_reason != "tool_use":
            raise RuntimeError(response.stop_reason)

        messages.append({
            "role": "assistant",
            "content": response.content
        })

        results = []

        for block in response.content:

            if block.type != "tool_use":
                continue

            logger.info("MCP tool call: %s", block.name)
            result = await session.call_tool(
                block.name,
                arguments=block.input
            )
            tool_calls.append({
                "tool": block.name,
                "arguments": block.input,
                "is_error": bool(result.isError),
            })

            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": to_tool_result_content(result),
                "is_error": bool(result.isError)
            })

        messages.append({
            "role": "user",
            "content": results
        })

    raise RuntimeError("Tool call limit exceeded")
