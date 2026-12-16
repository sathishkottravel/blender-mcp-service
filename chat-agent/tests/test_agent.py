"""The agent loop: session folder, system prompt and render copies."""

import json

import pytest

from chat_agent import agent
from conftest import FakeClaude, text_response, tool_result, tool_use_response

SID = "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"
CODE = "execute_blender_code"


@pytest.fixture
def claude(monkeypatch):
    def install(*responses):
        fake = FakeClaude(*responses)
        monkeypatch.setattr(agent, "client", fake)
        return fake

    return install


def render_writes(blender_tempdir, data=b"png-data"):
    """A render tool response that writes its file like Blender Lab does."""

    def respond(arguments):
        name = arguments["output_path"].rsplit("/", 1)[-1]
        (blender_tempdir / "blender_mcp" / name).write_bytes(data)
        return tool_result({"status": "ok", "result": {"status": "ok", "filepath": None}})

    return respond


def tool_result_texts(fake_claude, request_index=-1):
    """Texts of the tool results in the last message of a Claude request."""
    blocks = fake_claude.requests[request_index]["messages"][-1]["content"]
    return [[c.get("text") for c in b["content"]] for b in blocks]


# ---------------------------------------------------------------------------
# 3.1 Session folder and system prompt

async def test_folder_is_created_before_claude_and_prompt_names_it(
    claude, mcp_session, output_root
):
    order = []
    mcp_session.on_call = lambda name, args: order.append(("mcp", name))
    fake = claude(text_response("Nothing to do."))
    original_create = fake.create

    async def create(**kwargs):
        order.append(("claude", None))
        return await original_create(**kwargs)

    fake.create = create

    await agent.run_agent("hi", mcp_session, SID)

    assert (output_root / SID).is_dir()
    assert order[0] == ("mcp", CODE)
    assert order.index(("claude", None)) > 0
    system = fake.requests[0]["system"]
    assert f"{output_root.as_posix()}/{SID}/" in system
    assert "keep its file name in that folder" in system


# ---------------------------------------------------------------------------
# 3.2 Render copies

async def test_render_is_copied_and_reported(claude, mcp_session, output_root, blender_tempdir):
    mcp_session.responses["render_thumbnail_to_path"] = [render_writes(blender_tempdir)]
    fake = claude(
        tool_use_response(("render_thumbnail_to_path", {"output_path": "/output/preview.png"})),
        text_response("Rendered."),
    )

    response = await agent.run_agent("render", mcp_session, SID)

    saved = f"{output_root.as_posix()}/{SID}/preview.png"
    assert (output_root / SID / "preview.png").read_bytes() == b"png-data"
    call = response["tool_calls"][0]
    assert call["saved_to"] == saved
    assert call["is_error"] is False
    assert f"Saved to {saved}" in tool_result_texts(fake)[0]


async def test_stale_temp_file_is_cleared_before_the_render(
    claude, mcp_session, output_root, blender_tempdir
):
    stale = blender_tempdir / "blender_mcp" / "preview.png"
    stale.write_bytes(b"old render")
    # The render "succeeds" but writes nothing: the old file must not be copied.
    mcp_session.responses["render_viewport_to_path"] = [tool_result({"status": "ok", "result": {"status": "ok"}})]
    claude(
        tool_use_response(("render_viewport_to_path", {"output_path": "/output/preview.png"})),
        text_response("Done."),
    )

    response = await agent.run_agent("render", mcp_session, SID)

    call = response["tool_calls"][0]
    assert call["is_error"] is True
    assert "rendered file not found" in call["error"]
    assert "saved_to" not in call
    assert not (output_root / SID / "preview.png").exists()


async def test_failed_copy_is_an_error_for_claude(claude, mcp_session, output_root):
    mcp_session.responses["render_thumbnail_to_path"] = [tool_result({"status": "ok", "result": {"status": "ok"}})]
    fake = claude(
        tool_use_response(("render_thumbnail_to_path", {"output_path": "/output/missing.png"})),
        text_response("Sorry."),
    )

    await agent.run_agent("render", mcp_session, SID)

    result_block = fake.requests[-1]["messages"][-1]["content"][0]
    assert result_block["is_error"] is True
    assert any("could not be saved" in (c.get("text") or "") for c in result_block["content"])


async def test_failed_render_is_not_copied(claude, mcp_session, output_root):
    mcp_session.responses["render_thumbnail_to_path"] = [
        tool_result({"status": "error", "message": "no camera"}, is_error=True)
    ]
    claude(
        tool_use_response(("render_thumbnail_to_path", {"output_path": "/output/p.png"})),
        text_response("No camera."),
    )

    response = await agent.run_agent("render", mcp_session, SID)

    codes = [a["code"] for a in mcp_session.calls_to(CODE)]
    assert not any("shutil.copyfile" in code for code in codes)
    assert response["tool_calls"][0] == {
        "tool": "render_thumbnail_to_path",
        "arguments": {"output_path": "/output/p.png"},
        "is_error": True,
    }


async def test_other_tools_get_no_extra_calls(claude, mcp_session, output_root):
    claude(
        tool_use_response(("get_objects_summary", {})),
        text_response("Two objects."),
    )

    response = await agent.run_agent("list", mcp_session, SID)

    # Only: create folder, the tool itself, list files.
    assert [name for name, _ in mcp_session.calls] == [CODE, "get_objects_summary", CODE]
    assert response["tool_calls"] == [{"tool": "get_objects_summary", "arguments": {}, "is_error": False}]


async def test_two_sessions_keep_separate_renders(claude, mcp_session, output_root, blender_tempdir):
    other = "0b9a8c7d-6e5f-4a3b-8c2d-1e0f9a8b7c6d"
    mcp_session.responses["render_thumbnail_to_path"] = [
        render_writes(blender_tempdir, b"first"),
        render_writes(blender_tempdir, b"second"),
    ]
    for sid in (SID, other):
        claude(
            tool_use_response(("render_thumbnail_to_path", {"output_path": "/output/preview.png"})),
            text_response("ok"),
        )
        await agent.run_agent("render", mcp_session, sid)

    assert (output_root / SID / "preview.png").read_bytes() == b"first"
    assert (output_root / other / "preview.png").read_bytes() == b"second"


# ---------------------------------------------------------------------------
# 3.3 Response

async def test_response_shape(claude, mcp_session, output_root, blender_tempdir):
    def export(arguments):
        folder = output_root / SID
        (folder / "textures").mkdir(parents=True, exist_ok=True)
        (folder / "living-room.usdc").write_bytes(b"usd")
        (folder / "textures" / "c.exr").write_bytes(b"exr")
        return tool_result({"status": "ok", "result": {}})

    mcp_session.responses["render_thumbnail_to_path"] = [render_writes(blender_tempdir)]
    claude(
        tool_use_response(("get_objects_summary", {})),
        tool_use_response(("render_thumbnail_to_path", {"output_path": "/output/preview.png"})),
        text_response("Exported and rendered."),
    )
    # The export happens through Claude's own execute_blender_code call in reality;
    # here the objects summary call stands in for it.
    mcp_session.responses["get_objects_summary"] = [export]

    response = await agent.run_agent("export and render", mcp_session, SID)

    base = f"{output_root.as_posix()}/{SID}"
    assert list(response) == ["session_id", "output_dir", "files", "answer", "tool_calls"]
    assert response["session_id"] == SID
    assert response["output_dir"] == base
    assert response["files"] == [
        f"{base}/living-room.usdc",
        f"{base}/preview.png",
        f"{base}/textures/c.exr",
    ]
    assert response["answer"] == "Exported and rendered."
    # Internal snippet calls are not listed.
    assert [c["tool"] for c in response["tool_calls"]] == ["get_objects_summary", "render_thumbnail_to_path"]
    json.dumps(response)  # serializable
