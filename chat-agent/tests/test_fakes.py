"""The test stand-ins behave like the Blender add-on."""

import json

from conftest import FakeMcpSession


async def test_fake_session_runs_code_and_returns_result():
    session = FakeMcpSession(blender_tempdir="/blender-tmp")
    result = await session.call_tool(
        "execute_blender_code",
        {"code": "import bpy\nresult = {'tempdir': bpy.app.tempdir}"},
    )
    assert json.loads(result.content[0].text) == {
        "status": "ok",
        "result": {"tempdir": "/blender-tmp"},
    }


async def test_fake_session_reports_exceptions_as_errors():
    session = FakeMcpSession()
    result = await session.call_tool("execute_blender_code", {"code": "raise ValueError('boom')"})
    data = json.loads(result.content[0].text)
    assert data["status"] == "error"
    assert "boom" in data["message"]
