# Proposal

## Why

Renders requested through `/chat` never reach `/output`. The Blender Lab MCP render tools (`render_thumbnail_to_path`, `render_viewport_to_path`) keep only the file name of `output_path` and save into Blender's temporary folder (`<bpy.app.tempdir>/blender_mcp/<name>`), yet report success. On Cloud Run that folder lives in instance memory, so a render is lost when the instance stops, and the next render with the same name overwrites it. This happened on the first Cloud Run deploy: `/output/preview.png` was reported as written, but only the USD export reached the bucket. The agent currently relies on Claude noticing and copying the file itself, which doesn't happen reliably.

At the same time, all requests write into the root of `/output`, so outputs from different clients and conversations mix and overwrite each other (`living-room.usdc`, `preview.png`). Each conversation needs its own folder.

## What Changes

- **Session output folder:** every `/chat` request belongs to a session with its own folder, `/output/<session-id>/`, where `<session-id>` is a UUID.
  - `POST /chat` accepts an optional `session_id`. With one, outputs go to that session's folder, so several messages ("create a living room", then "render it") share a folder. Without one, the server creates a new UUID.
  - The `session_id` must be a UUID; anything else is rejected with 422, which also rules out path traversal.
  - The response adds `session_id`, `output_dir` and `files` (the files in the session folder after the request).
- **Claude is told where to write:** the system prompt for each request names the session folder and asks Claude to save all exports and renders there. A path the user gives under `/output` keeps its file name but moves into the session folder.
- **Renders are copied into the session folder:** after each successful `render_thumbnail_to_path` or `render_viewport_to_path` call, the agent copies the rendered file from Blender's temporary folder to `/output/<session-id>/<file name>`. It runs the copy inside Blender through the MCP `execute_blender_code` tool, so it works both on Cloud Run (direct mode) and locally (docker-exec mode). Claude receives the real saved path in the tool result.
- **Visible in the response:** each tool call in `tool_calls` that produced a copied file lists the saved path as `saved_to`; a failed copy is reported as an error on that tool call.
- Update the chat-agent README, the example prompts and `examples/chat_examples.py`, which check fixed paths such as `/output/chat-test.usdc`.

**BREAKING (minor):** files that were written to the root of `/output` now land in `/output/<session-id>/`. Clients that read fixed paths must use `output_dir` or `files` from the response.

## Capabilities

### New Capabilities
- `chat-session-outputs`: How `/chat` groups everything a conversation writes into a per-session folder under `/output`, how sessions are identified (`session_id`), and how files rendered by the MCP tools end up there and are reported back to the client.

### Modified Capabilities
<!-- None: openspec/specs/ has no main specs yet. The cloud-run-deployment
     capability (change add-cloud-run-deploy-script, not archived yet) is not
     affected. -->

## Impact

- **Code:** `chat-agent/src/chat_agent/main.py` (request and response models), `agent.py` (per-request system prompt, post-render copy, file listing), possibly a new small module for the session-folder helpers.
- **API:** `POST /chat` gets an optional request field and three response fields; existing fields are unchanged.
- **Tests:** chat-agent has no tests yet; add pytest with a fake MCP session, plus `pytest` as a dev dependency.
- **Docs and examples:** `chat-agent/README.md`, `examples/chat_examples.py`, the `/docs` example prompts.
- **No change** to the images, `entrypoint.sh`, the deploy script, or the Blender Lab MCP server.
- **Storage:** on Cloud Run the session folders are prefixes in the output bucket (`gs://<bucket>/<session-id>/...`). Nothing deletes old sessions; a lifecycle rule is a possible follow-up.
