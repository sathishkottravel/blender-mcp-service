# Blender MCP Service + Docker

A Docker-based Blender MCP service for controlling Blender from AI clients and exporting scenes as USD files.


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

```
docker build -t blender-mcp-service .
```

```
docker run -d --name blender-mcp-service --shm-size=512m -v "${PWD}/output:/output" blender-mcp-service
```

```
docker logs -f blender-mcp-service
```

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
