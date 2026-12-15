"""POST /chat: session_id validation and the response."""

import re
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from chat_agent import agent, main
from conftest import FakeClaude, text_response

SID = "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@pytest.fixture
def api(monkeypatch, mcp_session, output_root):
    claude = FakeClaude()
    monkeypatch.setattr(agent, "client", claude)

    @asynccontextmanager
    async def fake_blender_session():
        yield mcp_session

    monkeypatch.setattr(main, "blender_session", fake_blender_session)
    return TestClient(main.app), claude, mcp_session


@pytest.mark.parametrize("bad", ["../etc", "abc", SID.replace("-", ""), f"{SID}/x", ""])
def test_invalid_session_id_is_rejected_before_any_work(api, bad):
    client, claude, mcp_session = api
    response = client.post("/chat", json={"message": "hi", "session_id": bad})
    assert response.status_code == 422
    assert claude.requests == []
    assert mcp_session.calls == []


def test_missing_session_id_starts_a_new_session(api, output_root):
    client, claude, _ = api
    claude.responses.append(text_response("hello"))
    body = client.post("/chat", json={"message": "hi"}).json()
    assert UUID_RE.match(body["session_id"])
    assert body["output_dir"] == f"{output_root.as_posix()}/{body['session_id']}"
    assert (output_root / body["session_id"]).is_dir()


def test_given_session_id_is_echoed_in_lowercase(api, output_root):
    client, claude, _ = api
    claude.responses.extend([text_response("one"), text_response("two")])
    first = client.post("/chat", json={"message": "one", "session_id": SID.upper()}).json()
    second = client.post("/chat", json={"message": "two", "session_id": SID}).json()
    assert first["session_id"] == second["session_id"] == SID
    assert first["output_dir"] == second["output_dir"]


def test_files_from_earlier_requests_remain(api, output_root):
    client, claude, _ = api
    claude.responses.extend([text_response("one"), text_response("two")])
    client.post("/chat", json={"message": "one", "session_id": SID})
    (output_root / SID / "first.usdc").write_bytes(b"x")
    body = client.post("/chat", json={"message": "two", "session_id": SID}).json()
    assert body["files"] == [f"{output_root.as_posix()}/{SID}/first.usdc"]


def test_response_keeps_existing_fields(api):
    client, claude, _ = api
    claude.responses.append(text_response("hello"))
    body = client.post("/chat", json={"message": "hi"}).json()
    assert body["answer"] == "hello"
    assert body["tool_calls"] == []
    assert set(body) == {"session_id", "output_dir", "files", "answer", "tool_calls"}
