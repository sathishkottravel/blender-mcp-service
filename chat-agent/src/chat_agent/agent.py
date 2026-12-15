import logging
import os

from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from mcp import ClientSession
from mcp.types import CallToolResult, ImageContent, TextContent

from chat_agent import session_outputs
from chat_agent.mcp_client import list_tools
from chat_agent.session_outputs import RENDER_TOOLS, SessionOutputError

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
- Save every export and render in {output_dir}/ (this session's output folder).
  If the user gives a path under /output, keep its file name in that folder.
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


async def run_agent(prompt: str, session: ClientSession, session_id: str) -> dict:
    """Run the Claude tool-calling loop against the Blender MCP session.

    Everything the session writes goes to /output/<session_id>/. Returns the
    session folder, the files in it, the final answer and the MCP tool calls
    Claude made.
    """
    output_dir = session_outputs.session_dir(session_id)
    await session_outputs.make_session_dir(session, output_dir)

    tools = await list_tools(session)
    system = SYSTEM_PROMPT.format(output_dir=output_dir)

    messages = [
        {"role": "user", "content": prompt}
    ]
    tool_calls = []

    # Agentic tool-calling loop
    for _ in range(AGENT_TOOL_CALL_LIMIT):

        response = await client.messages.create(
            model=os.environ["CLAUDE_MODEL"],
            max_tokens=4096,
            system=system,
            messages=messages,
            tools=tools
        )

        if response.stop_reason == "end_turn":
            answer = "\n".join(
                block.text
                for block in response.content
                if block.type == "text"
            )
            return {
                "session_id": session_id,
                "output_dir": output_dir,
                "files": await session_outputs.list_files(session, output_dir),
                "answer": answer,
                "tool_calls": tool_calls,
            }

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

            call, content, is_error = await call_tool(session, block, output_dir)
            tool_calls.append(call)

            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": content,
                "is_error": is_error
            })

        messages.append({
            "role": "user",
            "content": results
        })

    raise RuntimeError("Tool call limit exceeded")


async def call_tool(
    session: ClientSession, block, output_dir: str
) -> tuple[dict, list[dict], bool]:
    """Call one MCP tool for Claude.

    Renders are copied from Blender's temp folder into the session folder (the
    Blender Lab render tools ignore the folder in output_path). Returns the
    tool_calls entry, the tool_result content for Claude, and whether it is an
    error.
    """
    output_path = block.input.get("output_path")
    is_render = block.name in RENDER_TOOLS and isinstance(output_path, str)
    if is_render:
        await session_outputs.clear_render(session, output_path)

    logger.info("MCP tool call: %s", block.name)
    result = await session.call_tool(
        block.name,
        arguments=block.input
    )
    content = to_tool_result_content(result)
    is_error = bool(result.isError)
    call = {
        "tool": block.name,
        "arguments": block.input,
        "is_error": is_error,
    }

    if is_render and not is_error and session_outputs.render_succeeded(result):
        try:
            saved_to = await session_outputs.copy_render(
                session, output_path, output_dir, result
            )
        except SessionOutputError as exc:
            reason = f"The render could not be saved to {output_dir}/: {exc}"
            logger.warning(reason)
            is_error = True
            call["is_error"] = True
            call["error"] = reason
            content.append({"type": "text", "text": reason})
        else:
            call["saved_to"] = saved_to
            content.append({"type": "text", "text": f"Saved to {saved_to}"})

    return call, content, is_error
