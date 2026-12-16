# chat-session-outputs Specification

## Purpose

Keeps everything a chat conversation writes (exports, renders) together in its own folder under `/output`, makes sure rendered images actually land there, and tells the client where to find them.

## Requirements

### Requirement: Session identifier
`POST /chat` SHALL accept an optional `session_id` field. When it is present, it SHALL be a UUID in canonical form; the request SHALL be rejected with HTTP 422 otherwise. When it is absent, the server SHALL create a new random UUID for the request.

#### Scenario: New session
- **WHEN** a client sends `{"message": "Add a cube"}` without `session_id`
- **THEN** the response contains a new `session_id` that is a UUID

#### Scenario: Continue a session
- **WHEN** a client sends `{"message": "Render it", "session_id": "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"}`
- **THEN** the response contains the same `session_id`

#### Scenario: Invalid identifier
- **WHEN** a client sends `"session_id": "../etc"` or `"session_id": "abc"`
- **THEN** the server responds with 422 and does not call Claude or Blender

### Requirement: Session output folder
Each session SHALL have the output folder `/output/<session_id>/`. The folder SHALL exist before Claude starts working on the request, and the response SHALL return it as `output_dir`.

#### Scenario: Folder created
- **WHEN** a request for session `S` starts
- **THEN** `/output/S/` exists in the Blender container and the response has `"output_dir": "/output/S"`

#### Scenario: Shared across requests
- **WHEN** two requests use the same `session_id`
- **THEN** both write into the same folder and files from the first request remain

### Requirement: Claude writes into the session folder
For every request, the instructions given to Claude SHALL name the session folder as the place for all exports and renders. When the user names a path under `/output`, Claude SHALL be instructed to keep that file name inside the session folder.

#### Scenario: Export path from the user
- **WHEN** the user asks to "export the scene to /output/living-room.usdc" in session `S`
- **THEN** the export is written to `/output/S/living-room.usdc`

### Requirement: Rendered files are copied into the session folder
After a successful call to `render_thumbnail_to_path` or `render_viewport_to_path`, the agent SHALL copy the file the tool rendered into the session folder under the file name from the call's `output_path`, before Claude receives the tool result. The tool result given to Claude SHALL state the saved path.

#### Scenario: Thumbnail lands in the session folder
- **WHEN** Claude calls `render_thumbnail_to_path` with `output_path` `/output/S/preview.png` and the tool succeeds
- **THEN** `/output/S/preview.png` exists after the request, and Claude's tool result says it was saved there

#### Scenario: Directory in output_path ignored
- **WHEN** Claude calls a render tool with `output_path` `/tmp/x/preview.png` in session `S`
- **THEN** the file is saved as `/output/S/preview.png`

#### Scenario: Two renders with the same name in different sessions
- **WHEN** sessions `A` and `B` each render `preview.png`
- **THEN** `/output/A/preview.png` and `/output/B/preview.png` are separate files

#### Scenario: Copy fails
- **WHEN** the rendered file cannot be found or copied
- **THEN** the tool call is reported to Claude and in `tool_calls` as an error with the reason, and the request continues

#### Scenario: Failed render
- **WHEN** a render tool call returns an error
- **THEN** no copy is attempted

### Requirement: Response lists the outputs
The `/chat` response SHALL include `session_id`, `output_dir`, and `files`: the paths of all files in the session folder after the request, sorted, including files in subfolders. Each entry in `tool_calls` for a render whose file was copied SHALL include `saved_to` with the saved path. Existing response fields (`answer`, `tool_calls`) SHALL keep their meaning.

#### Scenario: Files reported
- **WHEN** a request in session `S` exports `living-room.usdc` with a `textures/` folder and renders `preview.png`
- **THEN** `files` lists `/output/S/living-room.usdc`, `/output/S/preview.png` and the files under `/output/S/textures/`

#### Scenario: Render call shows where it was saved
- **WHEN** a render tool call's file was copied to `/output/S/preview.png`
- **THEN** that entry in `tool_calls` has `"saved_to": "/output/S/preview.png"`

### Requirement: Works in both MCP modes
Session folders, render copies and file listings SHALL work the same whether the MCP server runs in the same container as the agent (direct mode, Cloud Run) or is started with `docker exec` (agent on the host). The paths in responses SHALL be paths inside the Blender container.

#### Scenario: Local docker-exec mode
- **WHEN** the agent runs on the host with `BLENDER_CONTAINER=blender-mcp-service` and a request renders `preview.png` in session `S`
- **THEN** the file is in the container at `/output/S/preview.png`, which is `output/S/preview.png` on the host

#### Scenario: Cloud Run
- **WHEN** the same request runs on Cloud Run with the output bucket mounted at `/output`
- **THEN** the file is in the bucket at `S/preview.png`
