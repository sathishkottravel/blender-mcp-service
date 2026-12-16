"""Session folder rules and the snippets that run in Blender.

The snippets are executed with plain Python against temp directories (see
FakeMcpSession), so these tests check what they do, not just their text.
"""

import pytest

from chat_agent import session_outputs as so
from conftest import FakeMcpSession, tool_result

SID = "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"


def render_ok(filepath: str | None = None):
    inner = {"status": "ok"}
    if filepath:
        inner["filepath"] = filepath
    return tool_result({"status": "ok", "result": inner})


# ---------------------------------------------------------------------------
# Folder rules

def test_session_dir_is_under_output_root(output_root):
    assert so.session_dir(SID) == f"{output_root.as_posix()}/{SID}"


def test_session_dir_lowercases_the_uuid(output_root):
    assert so.session_dir(SID.upper()).endswith(SID)


@pytest.mark.parametrize("bad", ["../etc", "abc", "", f"{SID}/..", f"../{SID}", SID.replace("-", "")])
def test_session_dir_rejects_non_uuids(bad):
    with pytest.raises(ValueError):
        so.session_dir(bad)


def test_default_output_root_is_output():
    assert so.OUTPUT_ROOT == "/output"


# ---------------------------------------------------------------------------
# Snippets

async def test_make_dir_creates_the_folder(output_root, mcp_session):
    folder = so.session_dir(SID)
    await so.make_session_dir(mcp_session, folder)
    assert (output_root / SID).is_dir()
    await so.make_session_dir(mcp_session, folder)  # idempotent


async def test_copy_render_uses_the_tools_temp_path(output_root, blender_tempdir, mcp_session):
    (blender_tempdir / "blender_mcp" / "preview.png").write_bytes(b"png-data")
    saved = await so.copy_render(mcp_session, "/output/x/preview.png", so.session_dir(SID), render_ok())
    assert saved == f"{output_root.as_posix()}/{SID}/preview.png"
    assert (output_root / SID / "preview.png").read_bytes() == b"png-data"


async def test_copy_render_keeps_only_the_file_name(output_root, blender_tempdir, mcp_session):
    (blender_tempdir / "blender_mcp" / "preview.png").write_bytes(b"x")
    saved = await so.copy_render(mcp_session, "/tmp/x/preview.png", so.session_dir(SID), render_ok())
    assert saved.endswith(f"/{SID}/preview.png")


async def test_copy_render_prefers_the_reported_filepath(output_root, tmp_path, mcp_session):
    elsewhere = tmp_path / "elsewhere.png"
    elsewhere.write_bytes(b"reported")
    saved = await so.copy_render(
        mcp_session, "/output/preview.png", so.session_dir(SID), render_ok(str(elsewhere))
    )
    assert saved.endswith("/preview.png")
    assert (output_root / SID / "preview.png").read_bytes() == b"reported"


async def test_copy_render_missing_source_raises(output_root, mcp_session):
    with pytest.raises(so.SessionOutputError, match="rendered file not found"):
        await so.copy_render(mcp_session, "/output/none.png", so.session_dir(SID), render_ok())
    assert not (output_root / SID / "none.png").exists()


async def test_copy_render_without_file_name_raises(output_root, mcp_session):
    with pytest.raises(so.SessionOutputError, match="no file name"):
        await so.copy_render(mcp_session, "/output/", so.session_dir(SID), render_ok())
    assert mcp_session.calls == []


async def test_clear_render_removes_a_stale_file(blender_tempdir, mcp_session):
    stale = blender_tempdir / "blender_mcp" / "preview.png"
    stale.write_bytes(b"old")
    await so.clear_render(mcp_session, "/output/preview.png")
    assert not stale.exists()
    await so.clear_render(mcp_session, "/output/preview.png")  # nothing to remove: fine


async def test_list_files_is_sorted_and_recursive(output_root, mcp_session):
    folder = output_root / SID
    (folder / "textures").mkdir(parents=True)
    for name in ("b.usdc", "a.png", "textures/c.exr"):
        (folder / name).write_bytes(b"")
    files = await so.list_files(mcp_session, so.session_dir(SID))
    base = f"{output_root.as_posix()}/{SID}"
    assert files == [f"{base}/a.png", f"{base}/b.usdc", f"{base}/textures/c.exr"]


async def test_list_files_of_missing_folder_is_empty(output_root, mcp_session):
    assert await so.list_files(mcp_session, so.session_dir(SID)) == []


async def test_snippets_embed_values_safely(output_root, mcp_session):
    tricky = "/output/it's \"quoted\"\nimport os; os.remove('x').png"
    code = so.code_clear_render(tricky)
    compile(code, "<snippet>", "exec")  # still valid Python
    assert "\nimport os; os.remove" not in code


# ---------------------------------------------------------------------------
# Reading tool results

def test_render_succeeded():
    assert so.render_succeeded(render_ok())
    assert not so.render_succeeded(tool_result({"status": "error", "message": "x"}))
    assert not so.render_succeeded(tool_result({"status": "ok", "result": {"status": "error"}}))
    assert not so.render_succeeded(tool_result({"status": "ok"}, is_error=True))
    assert so.render_succeeded(tool_result("plain text"))


def test_reported_filepath():
    assert so.reported_filepath(render_ok("/tmp/b/preview.png")) == "/tmp/b/preview.png"
    assert so.reported_filepath(tool_result({"status": "ok", "filepath": "/p.png"})) == "/p.png"
    assert so.reported_filepath(render_ok()) is None
    assert so.reported_filepath(tool_result("not json")) is None


async def test_run_code_error_message_is_the_last_line():
    session = FakeMcpSession()
    session.responses["execute_blender_code"] = [
        tool_result({"status": "error", "message": "Traceback...\n  line 1\nOSError: disk full"})
    ]
    with pytest.raises(so.SessionOutputError, match="^OSError: disk full$"):
        await so.run_code(session, "pass")
