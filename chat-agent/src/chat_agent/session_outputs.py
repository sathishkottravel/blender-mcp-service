"""Per-session output folders under /output.

Every /chat request belongs to a session, and everything it writes goes to
/output/<session-id>/. The file work runs inside Blender through the MCP
`execute_blender_code` tool, because Blender sees both its own temp folder and
/output whether the MCP server runs in this container (direct mode) or in
another one (docker exec).

The Blender Lab render tools keep only the file name of `output_path` and
render into `<bpy.app.tempdir>/blender_mcp/<name>`; the agent copies that file
into the session folder.
"""

import json
import logging
import os
import posixpath
import re

from mcp import ClientSession
from mcp.types import CallToolResult, TextContent

logger = logging.getLogger("uvicorn.error")

# Paths are paths inside the Blender container, so always POSIX.
OUTPUT_ROOT = os.getenv("OUTPUT_ROOT", "/output").rstrip("/") or "/output"

CODE_TOOL = "execute_blender_code"
RENDER_TOOLS = frozenset({"render_thumbnail_to_path", "render_viewport_to_path"})

UUID_PATTERN = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
_UUID_RE = re.compile(UUID_PATTERN)


class SessionOutputError(RuntimeError):
    """A snippet run in Blender failed."""


def session_dir(session_id: str) -> str:
    """The output folder of a session; *session_id* must be a canonical UUID."""
    if not _UUID_RE.match(session_id):
        raise ValueError(f"not a UUID: {session_id!r}")
    return posixpath.join(OUTPUT_ROOT, session_id.lower())


def render_file_name(output_path: str) -> str:
    """The file name the render tools keep from *output_path*."""
    return posixpath.basename(output_path)


# ---------------------------------------------------------------------------
# Snippets run in Blender. Values are embedded with repr(), never pasted in as
# raw text. Each snippet sets the `result` dict; an exception becomes an error.

def code_make_dir(path: str) -> str:
    return (
        "import os\n"
        f"os.makedirs({path!r}, exist_ok=True)\n"
        f"result = {{'dir': {path!r}}}\n"
    )


_RENDER_TEMP_PATH = (
    "src = os.path.join(bpy.app.tempdir, 'blender_mcp', os.path.basename({output_path!r}))\n"
)


def code_clear_render(output_path: str) -> str:
    """Delete an earlier file at the render tool's temp path, so the file
    found after the render is known to be fresh."""
    return (
        "import os\n"
        "import bpy\n"
        + _RENDER_TEMP_PATH.format(output_path=output_path)
        + "removed = os.path.isfile(src)\n"
        "if removed:\n"
        "    os.remove(src)\n"
        "result = {'path': src, 'removed': removed}\n"
    )


def code_copy_render(output_path: str, dest: str, source: str | None = None) -> str:
    """Copy the rendered file to *dest*. *source* is the path the tool
    reported, if any; otherwise the path is computed like the tool does."""
    if source:
        locate = f"src = {source!r}\n"
    else:
        locate = _RENDER_TEMP_PATH.format(output_path=output_path)
    return (
        "import os\n"
        "import shutil\n"
        "import bpy\n"
        + locate
        + "if not os.path.isfile(src):\n"
        "    raise FileNotFoundError('rendered file not found: ' + src)\n"
        f"os.makedirs(os.path.dirname({dest!r}), exist_ok=True)\n"
        f"shutil.copyfile(src, {dest!r})\n"
        f"result = {{'saved_to': {dest!r}, 'source': src, 'bytes': os.path.getsize({dest!r})}}\n"
    )


def code_list_files(path: str) -> str:
    return (
        "import os\n"
        "files = []\n"
        f"for folder, _dirs, names in os.walk({path!r}):\n"
        "    for name in names:\n"
        "        files.append(os.path.join(folder, name).replace(os.sep, '/'))\n"
        "result = {'files': sorted(files)}\n"
    )


# ---------------------------------------------------------------------------
# Talking to Blender

def tool_json(result: CallToolResult) -> dict | None:
    """The JSON object an MCP tool returned, or None if there isn't one."""
    data = result.structuredContent
    if data is None:
        for item in result.content:
            if isinstance(item, TextContent):
                try:
                    data = json.loads(item.text)
                except ValueError:
                    return None
                break
    if not isinstance(data, dict):
        return None
    # FastMCP wraps some return types as {"result": ...}.
    if "status" not in data and isinstance(data.get("result"), dict):
        data = data["result"]
    return data


async def run_code(session: ClientSession, code: str) -> dict:
    """Run a snippet in Blender and return its `result` dict."""
    result = await session.call_tool(CODE_TOOL, arguments={"code": code})
    data = tool_json(result)
    if result.isError or data is None or data.get("status") != "ok":
        message = (data or {}).get("message") or _text_of(result) or "no response"
        raise SessionOutputError(str(message).strip().splitlines()[-1])
    inner = data.get("result")
    return inner if isinstance(inner, dict) else {}


def _text_of(result: CallToolResult) -> str:
    return " ".join(item.text for item in result.content if isinstance(item, TextContent))


def render_succeeded(result: CallToolResult) -> bool:
    """Whether a render tool call reports success, also inside its result."""
    if result.isError:
        return False
    data = tool_json(result)
    if data is None:
        return True  # nothing to contradict the MCP-level success
    if data.get("status") == "error":
        return False
    inner = data.get("result")
    return not (isinstance(inner, dict) and inner.get("status") == "error")


def reported_filepath(result: CallToolResult) -> str | None:
    """The `filepath` a render tool reported, if its result has one."""
    data = tool_json(result)
    inner = (data or {}).get("result")
    for candidate in (inner, data):
        if isinstance(candidate, dict) and isinstance(candidate.get("filepath"), str):
            return candidate["filepath"]
    return None


async def make_session_dir(session: ClientSession, path: str) -> None:
    await run_code(session, code_make_dir(path))
    logger.info("Session folder ready: %s", path)


async def clear_render(session: ClientSession, output_path: str) -> None:
    try:
        await run_code(session, code_clear_render(output_path))
    except SessionOutputError as exc:
        # Not fatal: the copy still checks that the file exists.
        logger.warning("Could not clear the render temp file for %s: %s", output_path, exc)


async def copy_render(
    session: ClientSession, output_path: str, folder: str, result: CallToolResult
) -> str:
    """Copy a render into *folder*; return the saved path.

    Raises SessionOutputError with the reason when it fails.
    """
    name = render_file_name(output_path)
    if not name:
        raise SessionOutputError(f"output_path {output_path!r} has no file name")
    dest = posixpath.join(folder, name)
    copied = await run_code(session, code_copy_render(output_path, dest, reported_filepath(result)))
    logger.info("Copied render %s to %s", copied.get("source"), dest)
    return dest


async def list_files(session: ClientSession, folder: str) -> list[str]:
    try:
        listing = await run_code(session, code_list_files(folder))
    except SessionOutputError as exc:
        logger.warning("Could not list %s: %s", folder, exc)
        return []
    files = listing.get("files")
    return [f for f in files if isinstance(f, str)] if isinstance(files, list) else []
