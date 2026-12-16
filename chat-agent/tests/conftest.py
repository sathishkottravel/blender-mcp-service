"""Test fixtures: a fake MCP session and a fake Claude client.

Nothing here talks to Blender, Docker or the Claude API.
"""

import json
import os
import sys
import types
from dataclasses import dataclass, field

# Settings the chat_agent modules read at import time. Set before importing
# them; load_dotenv() does not override variables that are already set.
os.environ["API_KEY_AUTH_ENABLED"] = "false"
os.environ["ANTHROPIC_API_KEY"] = "test-key"
os.environ["CLAUDE_MODEL"] = "test-model"
os.environ["BLENDER_CONTAINER"] = ""

import pytest  # noqa: E402
from mcp.types import CallToolResult, TextContent  # noqa: E402


def tool_result(data: object, is_error: bool = False) -> CallToolResult:
    """An MCP tool result whose text content is *data* as JSON."""
    text = data if isinstance(data, str) else json.dumps(data)
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=is_error)


class FakeMcpSession:
    """Stands in for mcp.ClientSession.

    Records every call_tool call. By default, execute_blender_code runs the
    code with plain Python (against a stub `bpy`), the way the Blender add-on
    does: the code sets a `result` dict, and an exception becomes an error.
    Other tools answer from `responses` (tool name -> list of results, used in
    order) or with {"status": "ok"}.
    """

    def __init__(self, blender_tempdir: str | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.responses: dict[str, list] = {}
        self.blender_tempdir = blender_tempdir
        self.on_call = None  # optional hook(name, arguments) run before answering

    async def list_tools(self):
        return types.SimpleNamespace(tools=[])

    async def call_tool(self, name: str, arguments: dict | None = None) -> CallToolResult:
        arguments = arguments or {}
        self.calls.append((name, arguments))
        if self.on_call is not None:
            self.on_call(name, arguments)
        queued = self.responses.get(name)
        if queued:
            response = queued.pop(0)
            return response(arguments) if callable(response) else response
        if name == "execute_blender_code":
            return run_blender_code(arguments["code"], self.blender_tempdir)
        return tool_result({"status": "ok", "result": {}})

    def calls_to(self, name: str) -> list[dict]:
        return [arguments for called, arguments in self.calls if called == name]


def run_blender_code(code: str, tempdir: str | None) -> CallToolResult:
    """Run a snippet the way the Blender add-on does, with a stub bpy module."""
    bpy = types.ModuleType("bpy")
    bpy.app = types.SimpleNamespace(tempdir=tempdir or "", background=False)
    saved = sys.modules.get("bpy")
    sys.modules["bpy"] = bpy
    namespace: dict = {"result": {}}
    try:
        exec(code, namespace)  # noqa: S102 - test stand-in for Blender
    except Exception as exc:  # noqa: BLE001 - mirrors the add-on's behavior
        return tool_result({"status": "error", "message": f"{type(exc).__name__}: {exc}"})
    finally:
        if saved is None:
            sys.modules.pop("bpy", None)
        else:
            sys.modules["bpy"] = saved
    return tool_result({"status": "ok", "result": namespace["result"]})


@dataclass
class FakeBlock:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)


def text_response(text: str):
    return types.SimpleNamespace(stop_reason="end_turn", content=[FakeBlock("text", text=text)])


def tool_use_response(*calls: tuple[str, dict]):
    blocks = [
        FakeBlock("tool_use", id=f"toolu_{i}", name=name, input=arguments)
        for i, (name, arguments) in enumerate(calls)
    ]
    return types.SimpleNamespace(stop_reason="tool_use", content=blocks)


class FakeClaude:
    """Stands in for AsyncAnthropic: replays scripted responses and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.messages = self

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        if not self.responses:
            raise AssertionError("FakeClaude ran out of scripted responses")
        return self.responses.pop(0)


@pytest.fixture
def output_root(tmp_path, monkeypatch):
    """A temp directory standing in for /output."""
    from chat_agent import session_outputs

    root = tmp_path / "output"
    root.mkdir()
    monkeypatch.setattr(session_outputs, "OUTPUT_ROOT", root.as_posix())
    return root


@pytest.fixture
def blender_tempdir(tmp_path):
    """A temp directory standing in for Blender's bpy.app.tempdir."""
    path = tmp_path / "blender_tmp"
    (path / "blender_mcp").mkdir(parents=True)
    return path


@pytest.fixture
def mcp_session(blender_tempdir):
    return FakeMcpSession(blender_tempdir=str(blender_tempdir))
