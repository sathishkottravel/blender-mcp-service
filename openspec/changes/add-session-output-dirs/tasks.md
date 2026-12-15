# Tasks

## 1. Test setup

- [x] 1.1 Add a `dev` dependency group with `pytest` and `pytest-asyncio` to `chat-agent/pyproject.toml`, update `uv.lock`, and add `chat-agent/tests/conftest.py` with a fake MCP session (records `call_tool` calls, returns scripted `CallToolResult`s) and a fake Anthropic client (replays scripted responses); verify `uv run pytest` in `chat-agent/` collects and passes an initial smoke test

## 2. Session id and folder rules

- [x] 2.1 Create `chat_agent/session_outputs.py` with `OUTPUT_ROOT` (default `/output`, overridable by env for tests), `session_dir(session_id)`, `RENDER_TOOLS`, and snippet builders for: create folder, clear the temp render path, copy a render, list files (values embedded with `repr()`, never concatenated); verify with unit tests that run each snippet with plain Python against temp directories and a stubbed `bpy.app.tempdir` (create, copy, missing-source error, `/tmp/x/preview.png` saved by basename, nested listing sorted)
- [x] 2.2 Add an optional `session_id` to `ChatRequest`, validated as a canonical UUID string (`uuid.UUID` would also accept forms like 32 hex digits without dashes, which the spec rules out) in `main.py`, generate `uuid4()` when missing, and pass the canonical string to the agent; verify with FastAPI `TestClient` tests that `"../etc"` and `"abc"` return 422 without calling the fake MCP or Claude, a missing id yields a new UUID, and a given id is echoed back

## 3. Agent changes

- [x] 3.1 Turn `SYSTEM_PROMPT` into a per-request template naming `/output/<session>/` and the "keep the file name in that folder" rule, and create the session folder through `execute_blender_code` before the first Claude call; verify with tests that the system prompt sent to the fake Claude contains the session folder and that the create-folder snippet runs before the first model call
- [x] 3.2 Around each successful `render_thumbnail_to_path` / `render_viewport_to_path` call: clear the computed temp path before the call, copy after it (using the result's `filepath` when present), append "Saved to …" to the tool result Claude sees, set `saved_to` on the `tool_calls` entry, and turn a failed copy into `is_error` with the reason; skip the copy when the render itself failed; verify with fake-session tests for success, copy failure, failed render, and a non-render tool (no extra calls)
- [x] 3.3 Return `session_id`, `output_dir` and `files` (from the list snippet, sorted, including subfolders) alongside `answer` and `tool_calls`; keep internal snippet calls out of `tool_calls` and log them; verify with a test of the full `/chat` response shape against design Decision 6

## 4. Documentation and examples

- [x] 4.1 Update `chat-agent/README.md`: session folders and `session_id`, the new response fields with an example, that the Blender scene is still shared between sessions, the render-copy behavior (replacing the note that "Claude usually notices and copies the file"), and the BREAKING path change; verify the README's curl/PowerShell examples match the new request and response
- [x] 4.2 Update the `/docs` example prompts in `main.py` and `examples/chat_examples.py` to read `output_dir`/`files` from the response instead of fixed `/output/<file>` paths, and reuse one `session_id` across the examples; verify `uv run python examples/chat_examples.py --list` runs and the checks look for files inside the session folder

## 5. Integration checks

- [ ] 5.1 Run the agent locally against the `blender-mcp-service` container (docker-exec mode) with two requests in one session: an export, then "render a thumbnail"; verify `output/<session>/` on the host has the `.usdc` and the `.png`, and the response lists both in `files` with `saved_to` on the render call
- [ ] 5.2 Deploy to Cloud Run with `deploy/cloud-run/deploy.sh` and repeat 5.1 through the service URL; verify the objects appear under `gs://<bucket>/<session>/` and a second session's `preview.png` does not overwrite the first

## Workflow follow-up

- Archive the change with `/opsx:archive` after review.
- Consider a bucket lifecycle rule to delete old session folders.
