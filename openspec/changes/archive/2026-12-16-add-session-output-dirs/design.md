# Design

## Context

- `/chat` (`chat-agent/src/chat_agent/main.py`) takes `{"message"}`, holds `blender_lock` (one request at a time), opens an MCP stdio session and runs `run_agent` (`agent.py`): a Claude tool loop with a fixed `SYSTEM_PROMPT` that says "Save exports and renders under /output". It returns `{"answer", "tool_calls"}`; each tool call has `tool`, `arguments` and `is_error`.
- The MCP server (Blender Lab MCP 1.0.3) runs either in the agent's container (direct mode, Cloud Run) or in the `blender-mcp-service` container through `docker exec` (agent on the host). The agent process can only see `/output` in direct mode; Blender can always see both its temp folder and `/output`.
- Render tools: `blmcp/tools/render_*_to_path_toolcode.py` computes `os.path.join(bpy.app.tempdir, "blender_mcp", os.path.basename(params.output_path))`, renders there and returns `Result(status="ok", filepath=<that path>)`. Blender runs with a UI under Xvfb, so the tools use deferred completion: the call returns only after the file is written (Cloud Run log: the call at 14:09:41, file saved at 14:11:36, next call at 14:11:46).
- `execute_blender_code(code)` runs Python in Blender and returns `{"status", "result", "stdout", ...}`.
- On Cloud Run `/output` is a Cloud Storage FUSE mount; a non-sequential write there logged `OutOfOrderError` during a USD export.
- See proposal.md for motivation; requirements are in `specs/chat-session-outputs/spec.md`.

## Goals / Non-Goals

**Goals:**
- Renders reliably end up in the session folder, without depending on Claude.
- One mechanism for both MCP modes.
- Small, testable change contained in the chat agent.

**Non-Goals:**
- Server-side session state: conversation history, per-session Blender scenes, or session expiry. A session is only a folder name; the Blender scene is still shared and in memory (one instance, concurrency 1).
- Enforcing where `execute_blender_code` writes: Claude is instructed, not sandboxed. Files written elsewhere are not moved.
- Download URLs, signed URLs or serving files from the API.
- Deleting old session folders (possible follow-up: a bucket lifecycle rule).
- Patching the Blender Lab MCP server.

## Decisions

### 1. Session id: optional client-supplied UUID, server-generated otherwise

`ChatRequest.session_id: uuid.UUID | None`. Pydantic validates it (422 for anything else) and normalizes it to canonical lowercase form, which is the folder name. Accepting the client's id lets a conversation span several requests (the "create, then render it" flow); generating one keeps simple clients working.

Considered: always server-generated per request (can't group follow-up messages), a separate `POST /sessions` endpoint (extra round trip and state for no benefit now), free-form ids (path traversal risk and folder-name rules).

### 2. Blender does all file work, through `execute_blender_code`

Creating the folder, copying renders and listing files all run as short Python snippets through the MCP session's `execute_blender_code` tool. Blender sees its own temp folder and `/output` in both modes, so there is no `docker cp` or `docker exec` path in the agent, and no difference between local and Cloud Run.

Considered: `shutil` in the agent process (works only in direct mode); `docker cp` / `docker exec` in docker-exec mode (two code paths, and it needs the docker CLI from the agent); pointing Blender's temp directory at `/output` (all of Blender's temp files would go to the bucket, with names like `blender_XXXX/blender_mcp/`); patching the MCP tool code in the image (breaks on upgrade).

These internal calls are not shown to Claude and are not listed in `tool_calls`; they are logged.

### 3. Copy source computed in Blender, cross-checked with the tool result

The copy snippet computes the source the same way the tool does (`bpy.app.tempdir` + `blender_mcp` + basename of the requested `output_path`). If the tool's result includes a `filepath`, that value is used instead. That keeps working if a later MCP version returns a different path, and still works if the result's shape (`Result` serialized as an object or a list) is not what we expect. Right before the render call, a snippet deletes any earlier file at the computed temp path, so after the call the file's existence proves it is fresh. Comparing modification times instead would compare the agent's clock with the container's, which can drift in docker-exec mode. If the source is missing after the call, the snippet returns an error, which becomes the tool call's error.

The copy uses `shutil.copyfile` (a single sequential write, fine on the FUSE mount) into `/output/<session>/<basename>`. An existing file with the same name in the session folder is replaced, consistent with "render it again".

### 4. Rewrite the tool result Claude sees

After a successful copy, the agent appends a text block to the render tool's result: `Saved to /output/<session>/preview.png`. Without it Claude would see the temp path and might copy the file again or report the temp path to the user. On a failed copy, the tool result gets `is_error: true` and the reason.

### 5. Per-request system prompt

`SYSTEM_PROMPT` becomes a template filled with the session folder:
"Save every export and render in /output/<session>/. If the user gives a path under /output, keep its file name in that folder." The rest of the prompt is unchanged. The system prompt is the only prompt Claude gets per request, so it is a natural place for it.

### 6. Response shape

```json
{
  "session_id": "3f1c2d9e-…",
  "output_dir": "/output/3f1c2d9e-…",
  "files": ["/output/3f1c2d9e-…/living-room.usdc", "/output/3f1c2d9e-…/preview.png"],
  "answer": "…",
  "tool_calls": [{"tool": "render_thumbnail_to_path", "arguments": {…}, "is_error": false, "saved_to": "/output/3f1c2d9e-…/preview.png"}]
}
```

`files` comes from one `os.walk` snippet at the end of the request (also on errors that still return a response). Paths are container paths; on Cloud Run they map to `gs://<bucket>/<session>/…`, locally to `output/<session>/…` on the host. Adding fields keeps existing clients working; only the location of files changes (proposal: BREAKING minor).

### 7. Code structure

A new module `chat_agent/session_outputs.py` holds the folder rules (`OUTPUT_ROOT = "/output"`, overridable with `OUTPUT_ROOT` env for tests), the snippet builders, and `RENDER_TOOLS = {"render_thumbnail_to_path", "render_viewport_to_path"}`. `run_agent` gets the session folder and calls a hook after each tool call. Snippets pass values with `json.dumps`/`repr` into the code, never string-concatenated user input.

### 8. Tests

pytest (new dev dependency group in `chat-agent/pyproject.toml`) with a fake MCP session that records `call_tool` calls and returns canned results, and a stubbed Anthropic client that replays scripted responses. A test can also run the generated snippets with plain Python against a temp directory standing in for `bpy.app.tempdir` and `/output` (with `bpy` stubbed), so the copy and listing logic is tested for real, not just their text.

## Risks / Trade-offs

- [Claude ignores the instruction and writes an export outside the session folder] → The prompt is explicit and names the folder; `files` shows the client what is actually in the session folder. Enforcement is a non-goal.
- [Two clients guess or share the same `session_id`] → Random UUIDs are unguessable in practice; whoever holds the API key and id can write there by design.
- [A stale file from an earlier render gets copied] → The temp file is deleted before each render call, so only a freshly written file is copied; a missing file is reported as an error.
- [The tool's result `filepath` points somewhere other than the computed path] → That path is used for the copy, but it was not cleared beforehand; freshness then relies on the tool, as today.
- [The scene is shared across sessions] → Unchanged from today (one Blender scene per instance); documented in the README so "session" isn't mistaken for an isolated scene.
- [Extra MCP round trips per request] → A few small snippets (create folder, clear and copy per render, list), each milliseconds compared with a render of minutes.
- [Old session folders accumulate in the bucket] → Out of scope; note a lifecycle rule in the README.

## Migration Plan

1. Deploy as usual (`deploy/cloud-run/deploy.sh`); no infrastructure change.
2. Clients that read fixed `/output/<file>` paths switch to `output_dir`/`files`. Existing files in the bucket root stay where they are.
3. Rollback: redeploy the previous image tag with `--skip-build --tag`.
