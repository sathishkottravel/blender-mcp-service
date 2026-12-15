# Blender MCP Service + Docker

A Docker-based Blender MCP service for controlling Blender from AI clients and exporting scenes as USD files.

### Architecture

<table>
  <tr>
    <th width="50%">Communication layer (local)</th>
    <th width="50%">SceneForge frontend and backend</th>
  </tr>
  <tr>
    <td><img src="docs/system/communication_layer.svg" alt="Claude Desktop and the FastAPI chat agent reach the Blender MCP server in the container over MCP stdio (docker exec); the MCP server talks to the Blender add-on on port 9876" width="100%"></td>
    <td><img src="docs/system/frontend_backend.svg" alt="SceneForge Studio calls the SceneForge Blender Service over HTTPS with X-API-Key; the Blender service writes USD to Cloud Storage; OpenTelemetry is planned" width="100%"></td>
  </tr>
</table>

More detail in the [setup guide](docs/blender-mcp-service-setup.md).

### Claude prompts used with Blender MCP for testing

```
Create a simple low poly living room with a sofa and coffee table. 
Export the entire scene to /output/living-room.usdc. using blender
```

```
Can you render it, in a nice angle?
```

### Result

<p align="center">
  <img src="docs/living-room-render.png" alt="Living room render">
</p>

### Startup Docker

Docker Desktop needs at least 4 GB of memory (Settings → Resources).

#### Local: Blender container + Claude Desktop

1. Build the image.
   ```powershell
   docker build -t blender-mcp-service .
   ```
2. Start the container.
   ```powershell
   docker run -d --name blender-mcp-service --shm-size=512m -v "${PWD}/output:/output" blender-mcp-service
   ```
3. Wait for `Blender MCP Service (Blender Lab) started on localhost:9876`.
   ```powershell
   docker logs -f blender-mcp-service
   ```

Next: connect Claude Desktop (below), or run the chat agent on the host ([chat-agent/README.md](chat-agent/README.md)).

#### Local: all-in-one container (Blender + MCP + chat agent)

The same image that runs on Cloud Run. Only port 8080 is exposed.

1. Build both images; `Dockerfile.cloudrun` builds on the first.
   ```powershell
   docker build -t blender-mcp-service .
   docker build -f Dockerfile.cloudrun -t sceneforge-chat-agent .
   ```
2. Stop the Blender container if it's running; two Blenders need too much memory.
   ```powershell
   docker stop blender-mcp-service
   ```
3. Start the container. Use your Anthropic key and choose your own API keys.
   ```powershell
   docker run -d --name sceneforge-chat-agent -p 8080:8080 --shm-size=512m `
     -v "${PWD}/output:/output" `
     -e ANTHROPIC_API_KEY=<anthropic-key> `
     -e CLAUDE_MODEL=claude-sonnet-5-5 `
     -e API_KEYS=<key1>,<key2> `
     sceneforge-chat-agent
   ```

   Or store the environment variables in a local `.env` file and use `--env-file`:

   ```dotenv
   ANTHROPIC_API_KEY=<anthropic-key>
   CLAUDE_MODEL=claude-sonnet-5-5
   API_KEYS=<key1>,<key2>
   ```

   ```powershell
   docker run -d --name sceneforge-chat-agent -p 8080:8080 --shm-size=512m `
     -v "${PWD}/output:/output" `
     --env-file .env `
     sceneforge-chat-agent
   ```
4. Wait until it's healthy (about 15 s).
   ```powershell
   Invoke-RestMethod http://127.0.0.1:8080/health
   ```
5. Send a prompt, or open <http://127.0.0.1:8080/docs> and click **Authorize**.
   ```powershell
   Invoke-RestMethod -Method Post http://127.0.0.1:8080/chat `
     -Headers @{ "X-API-Key" = "<key1>" } -ContentType "application/json" `
     -Body '{"message": "Add a red cube and export the scene to /output/cube.usdc"}'
   ```

#### Deploy to Cloud Run

`deploy/cloud-run/deploy.sh` builds the image locally, pushes it to Artifact Registry with a versioned tag (`<chat-agent version>-<git commit>`) and deploys it. Settings and runtime parameters come from one `.env` file; `ANTHROPIC_API_KEY` and `API_KEYS` go to Secret Manager. Run it from Git Bash on Windows, or bash on Linux or macOS, with Docker and the [gcloud CLI](https://cloud.google.com/sdk/docs/install) logged in (`gcloud auth login`).

1. Create the configuration and fill in the project, region and keys.
   ```bash
   cp deploy/cloud-run/.env.example deploy/cloud-run/.env
   ```
2. Check what will happen, then deploy.
   ```bash
   bash deploy/cloud-run/deploy.sh --dry-run
   bash deploy/cloud-run/deploy.sh
   ```
3. Test it with the printed URL. The first request after idle takes about 30 s (cold start).
   ```bash
   curl -H "X-API-Key: <key1>" "<service-url>/tools"
   ```

Options, tags, secrets and rollback are described in [deploy/cloud-run/README.md](deploy/cloud-run/README.md). The equivalent manual `gcloud` commands and background are in [§8 of the setup guide](docs/blender-mcp-service-setup.md#8-cloud-run-compatibility).

<!-- Community "MCP for Blender" add-on test (no longer installed in the image):
```
docker exec blender-mcp-service python3 /app/test_mcp.py --export
```
-->

### Test docker build
Test the official Blender Lab MCP server (scene info, then a USD export to `output/test.usdc`):

```
docker exec blender-mcp-service python3 /app/test_lab_mcp.py
docker exec blender-mcp-service python3 /app/test_lab_mcp.py --export
```

### Configure Claude Desktop
Claude Desktop (`claude_desktop_config.json`), runs the MCP server inside the container:

```json
{
  "mcpServers": {
    "sceneforge-blender": {
      "command": "docker",
      "args": ["exec", "-i", "blender-mcp-service", "/opt/blender-lab-mcp/bin/blender-mcp"]
    }
  }
}
```

Note: start the container and wait until `docker logs blender-mcp-service` shows
`Blender MCP Service (Blender Lab) started on localhost:9876` before opening Claude Desktop.
If Claude Desktop tried to connect earlier (container missing or still starting), it stops
retrying and keeps showing the server as failed. Fully quit Claude Desktop from the
system tray icon (closing the window is not enough) and reopen it.

With the Microsoft Store install of Claude Desktop the config file is at
`%LOCALAPPDATA%\Claude-Data\claude_<id>\claude_desktop_config.json` and the MCP logs are in
`%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Local\Claude\logs\mcp-server-sceneforge-blender.log`.


### Useful links and information

- Blender 5.3.1 is used in docker mode
- Official blender mcp version v1.0.3 is used
- Find more information in
  - https://www.blender.org/lab/mcp-server/
  - https://aztech3d.com/en/guides/blender-official-mcp-setup/
  - https://projects.blender.org/lab/blender_mcp.git
