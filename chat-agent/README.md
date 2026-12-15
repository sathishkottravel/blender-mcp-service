# chat-agent

FastAPI service that takes a chat message, runs a Claude tool-calling loop, and drives Blender through the Blender MCP server running in the `blender-mcp-service` Docker container.

## Project layout

```text
chat-agent/
├── pyproject.toml          # dependencies and the `chat-agent` script
├── uv.lock                 # locked dependency versions (commit this)
├── examples/
│   └── chat_examples.py    # example prompts, checked against the Docker MCP
├── tests/                  # pytest tests with a fake MCP session and Claude client
├── .python-version         # Python 3.13
├── .env.example            # template for .env (committed)
├── .env                    # local settings and secrets (git-ignored)
└── src/
    └── chat_agent/
        ├── __init__.py
        ├── main.py         # FastAPI app (`app`) and `run()` entry point
        ├── auth.py         # API key check (X-API-Key header)
        ├── agent.py        # Claude tool-calling loop over MCP tools
        ├── session_outputs.py  # per-session folders under /output, render copies
        └── mcp_client.py   # how to start the Blender MCP stdio server
```

The project uses the `src` layout expected by the `uv_build` backend: the package name `chat-agent` maps to the module `src/chat_agent/`. Always import through the package, for example `from chat_agent.agent import run_agent`.

## Prerequisites

- [uv](https://docs.astral.sh/uv/)
- Docker, with the `blender-mcp-service` container built from the repository `Dockerfile` and running (see `../docs/blender-mcp-service-setup.md`)
- An Anthropic API key

## Setup

```powershell
cd chat-agent
uv sync
```

`uv sync` creates `.venv`, installs the locked dependencies and installs `chat_agent` itself in editable mode, so code changes apply without reinstalling.

Create `.env` from the template, then set `ANTHROPIC_API_KEY` and `API_KEYS`:

```powershell
Copy-Item .env.example .env
```

`.env` is git-ignored; `.env.example` is committed and must never contain real secrets.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | yes | — | Claude API key |
| `CLAUDE_MODEL` | yes | — | Claude model ID |
| `API_KEYS` | yes, while auth is on | — | Comma-separated keys accepted in the `X-API-Key` header |
| `API_KEY_AUTH_ENABLED` | no | `true` | `false` disables the API key check (local development only) |
| `AGENT_TOOL_CALL_LIMIT` | no | `20` | Maximum Claude turns per request |
| `BLENDER_CONTAINER` | no | `blender-mcp-service` | Container that `docker exec` targets. Empty selects direct mode (see below) |
| `BLENDER_BRIDGE_HOST` / `BLENDER_BRIDGE_PORT` | no | `127.0.0.1` / `9876` | Blender bridge that `/health` checks in direct mode |
| `BLENDER_MCP_COMMAND` | no | `/opt/blender-lab-mcp/bin/blender-mcp` | MCP stdio server inside the container |
| `HOST` / `PORT` | no | `127.0.0.1` / `8000` | Bind address for `uv run chat-agent` |

## Run the server

Development, with auto-reload on code changes:

```powershell
uv run uvicorn chat_agent.main:app --reload --port 8000
```

Or use the project script, which reads `HOST` and `PORT` (no reload):

```powershell
uv run chat-agent
```

Both run inside the project's `.venv`; `uv run` syncs the environment first if `pyproject.toml` or `uv.lock` changed. Don't run `python main.py` or `uvicorn main:app` directly: the app lives in the `chat_agent` package, so the import path is `chat_agent.main:app`.

To listen on all interfaces (for example inside a container), pass `--host 0.0.0.0` or set `HOST=0.0.0.0`.

Open the interactive API docs at <http://127.0.0.1:8000/docs>. Click **Authorize** and enter one of your API keys first. Under **POST /chat** → **Try it out**, the **Examples** dropdown has two sample prompts: *Inspect the scene* (read-only) and *Add a cube and export USD*. They are defined in `CHAT_EXAMPLES` in `src/chat_agent/main.py`.

## Authentication

| Endpoint | Access |
|---|---|
| `GET /health` | Public |
| `GET /tools` | API key |
| `POST /chat` | API key |
| `/docs`, `/openapi.json` | Public |

Clients send a key in the `X-API-Key` header. `API_KEYS` takes several comma-separated keys, so each client can have its own key, and you can rotate keys by adding the new one before removing the old one. Spaces around keys are ignored. Generate a key with:

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
```

- **Enabled** (`API_KEY_AUTH_ENABLED=true`, the default): requests without a key, or with an unknown key, get `401`. Swagger UI shows an **Authorize** button, and keeps the key across page reloads. If `API_KEYS` is empty, the server refuses to start, so it can't run unprotected by accident.
- **Disabled** (`API_KEY_AUTH_ENABLED=false`): no key is needed, and the **Authorize** button disappears. Use this only for local development: `/chat` can run arbitrary Python in Blender.

The check is in `src/chat_agent/auth.py`. Protected routes use `dependencies=protected`.

## Check the server and the Blender MCP connection

Public health check, which doesn't touch Blender:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health    # {"status": "ok"}
```

List the tools the MCP server in the container exposes:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/tools -Headers @{ "X-API-Key" = "<your-key>" }
```

```json
{ "container": "blender-mcp-service", "count": 26, "tools": [{ "name": "execute_blender_code", "description": "..." }] }
```

Or, without starting the server, list the tools and print a scene summary:

```powershell
uv run python -m chat_agent.mcp_client
```

## Send a message

PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/chat `
  -Headers @{ "X-API-Key" = "<your-key>" } `
  -ContentType "application/json" `
  -Body '{"message": "Create a cube and export the scene to /output/cube.usdc"}'
```

curl:

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "X-API-Key: <your-key>" \
  -H "Content-Type: application/json" \
  -d '{"message": "Create a cube and export the scene to /output/cube.usdc"}'
```

The response contains the session, the files in its output folder, Claude's answer and every Blender MCP tool call made in the Docker container:

```json
{
  "session_id": "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f",
  "output_dir": "/output/3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f",
  "files": ["/output/3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f/cube.usdc"],
  "answer": "Added a cube and exported the scene to /output/3f1c2d9e-…/cube.usdc.",
  "tool_calls": [
    { "tool": "execute_blender_code", "arguments": { "code": "..." }, "is_error": false }
  ]
}
```

### Sessions and output folders

Everything a session writes goes to its own folder, `/output/<session_id>/` (`output/<session_id>/` on the host; `gs://<bucket>/<session_id>/` on Cloud Run).

- Leave out `session_id` to start a new session; the response returns its id.
- Send that `session_id` with the next message to keep writing to the same folder, e.g. "create a living room", then "render a thumbnail":

  ```powershell
  Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/chat `
    -Headers @{ "X-API-Key" = "<your-key>" } -ContentType "application/json" `
    -Body '{"message": "Render a thumbnail to /output/preview.png", "session_id": "3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f"}'
  ```

- `session_id` must be a UUID (`xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`); anything else gets `422`.
- A path you name under `/output` keeps its file name inside the session folder: "export to /output/cube.usdc" writes `/output/<session_id>/cube.usdc`.
- `files` lists everything in the session folder after the request, including subfolders such as `textures/`.
- **Renders:** the Blender Lab render tools (`render_thumbnail_to_path`, `render_viewport_to_path`) keep only the file name and save into Blender's temporary folder. After each successful render, the agent copies the file into the session folder and tells Claude where it went. The tool call in the response shows it as `"saved_to"`; if the copy fails, the call has `"is_error": true` and an `"error"` message.
- A session is only a folder. The Blender scene is still shared by all sessions and stays in memory between requests.
- Nothing deletes old session folders.

> **Changed:** files used to be written to the root of `/output`. Read the paths from `output_dir` or `files` instead of fixed `/output/<file>` paths.

How a request flows:

1. `/chat` opens an MCP session with `docker exec -i blender-mcp-service /opt/blender-lab-mcp/bin/blender-mcp` (`mcp_client.blender_session()`).
2. `list_tools()` converts the container's MCP tools into Claude tool definitions.
3. The session folder `/output/<session_id>/` is created in the container, and Claude is called with a Blender system prompt naming that folder, plus those tools. Every `tool_use` is executed in the container with `session.call_tool()`, and text and image results go back to Claude. Renders are copied into the session folder.
4. The loop ends when Claude finishes, or fails after `AGENT_TOOL_CALL_LIMIT` turns.

Requests are handled one at a time, because they all share one Blender scene. The server log prints each `MCP tool call: <name>`.

## Example prompts

`examples/chat_examples.py` sends example prompts to `/chat`. It then confirms each one ran through the Blender MCP server in Docker:

1. **MCP tool calls:** the `/chat` response lists the Blender MCP tools Claude called in the container.
2. **File in the session folder:** the response's `files` lists it, and `docker exec blender-mcp-service ls -l /output/<session_id>/<file>` finds it. All examples run in one session (set `SESSION_ID` to reuse one).
3. **Scene in Docker:** a direct MCP call to the container finds the objects the prompt asked for.

| # | Prompt | Checks |
|---|---|---|
| 1 | What objects are in the Blender scene? List each with its type. | tool calls |
| 2 | Add a red cube named ChatCube at (0, 3, 0), then export the scene to /output/chat-test.usdc | tool calls, `chat-test.usdc`, `ChatCube` |
| 3 | Create a simple living room: a floor, a sofa named Sofa and a coffee table named CoffeeTable in front of it. Export the entire scene to /output/living-room.usdc | tool calls, `living-room.usdc`, `Sofa`, `CoffeeTable` |
| 4 | Add a UV sphere named ChatSphere at (0, -3, 1) and render a thumbnail of the scene to /output/chat-render.png | tool calls, `chat-render.png`, `ChatSphere` |

With the server running (`uv run chat-agent`), in a second terminal:

```powershell
uv run python examples/chat_examples.py          # all examples
uv run python examples/chat_examples.py 2 3      # selected examples
uv run python examples/chat_examples.py --list   # print the prompts
```

Set `CHAT_URL` if the server isn't on `http://127.0.0.1:8000/chat`. The script sends `CHAT_API_KEY` as the API key, or else the first key in `API_KEYS` from `.env`. It exits with code 1 if any check fails.

Example output:

```text
=== Example 2 ===
Prompt: Add a red cube named ChatCube at (0, 3, 0), then export the scene to /output/chat-test.usdc

Answer (8s):
The scene is exported to /output/chat-test.usdc. A cube named ChatCube was already there, so I didn't add a second one ...

  [PASS] MCP tool calls in Docker: get_objects_summary, get_object_detail_summary, execute_blender_code, execute_blender_code
  [PASS] File in response: /output/3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f/chat-test.usdc
  [PASS] File in container: -rwxr-xr-x 1 root root 4253 Dec 15 09:58 /output/3f1c2d9e-8b7a-4c6d-9e0f-1a2b3c4d5e6f/chat-test.usdc
  [PASS] Objects in container scene: ChatCube
```

Notes:

- The scene stays in Blender's memory between requests, so the examples build on each other. Reset it with `docker restart blender-mcp-service`.
- Example 4 renders with software OpenGL, which needs memory. With Docker limited to about 1.5 GB, rendering after example 3's living room got the container OOM-killed (exit code 137), and `/chat` returned `502 Lost the Blender MCP connection`. On a fresh scene it passed in about 2 minutes. With about 4 GB, all four examples passed in a row, with peak memory around 1.8 GiB. Give Docker 4 GB or more (Docker Desktop → Settings → Resources, or `memory=` in `%UserProfile%\.wslconfig` with the WSL 2 backend), matching the planned Cloud Run memory.
- The Blender Lab render tools save to a temporary folder rather than the path you give them; the agent copies the render into the session folder (see [Sessions and output folders](#sessions-and-output-folders)).

## Running in the same container as Blender (Cloud Run)

| Mode | `BLENDER_CONTAINER` | How the MCP server starts | Used for |
|---|---|---|---|
| docker-exec | container name (default `blender-mcp-service`) | `docker exec -i <container> blender-mcp` | Agent on the host (this README) |
| direct | empty | `blender-mcp` as a child process | Agent inside the Blender container (`Dockerfile.cloudrun`) |

In direct mode, `/health` returns 503 until the Blender bridge accepts connections. `GET /tools` reports the active `mcp_mode`.

The repository root's `Dockerfile.cloudrun` builds the combined image, and `entrypoint.sh` runs Blender and this service together. Build, run and deploy steps are in [§8 of the setup guide](../docs/blender-mcp-service-setup.md#8-cloud-run-compatibility).

To run the example prompts against that container, point the checks at it:

```powershell
$env:CHAT_URL = "http://127.0.0.1:8080/chat"
$env:BLENDER_CONTAINER = "sceneforge-chat-agent"   # for the docker exec checks
uv run python examples/chat_examples.py
```

## Tests

```powershell
uv run pytest
```

The tests use a fake MCP session and a fake Claude client, so they need neither Blender, Docker nor an API key. The code the agent runs in Blender for session folders is executed with plain Python against temporary folders.

## Managing dependencies

```powershell
uv add <package>          # add a runtime dependency
uv add --dev <package>    # add a development-only dependency
uv remove <package>
uv lock --upgrade         # upgrade locked versions
```
