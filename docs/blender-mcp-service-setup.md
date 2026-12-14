# SceneForge Studio — Blender MCP + Xvfb in Docker

Quick local compatibility test for a separately deployable `sceneforge-blender-service` repository. The aim is to run Blender and its existing MCP add-on without a physical display or GPU, and export USD for Needle USD Viewer.

```text
Claude / MCP Client
        ↓
Docker Container
 ├── Blender MCP Server
 ├── Blender
 ├── Xvfb (Virtual Display)
 └── Mesa (Software OpenGL)
        ↓
    USD Export
```

No FastAPI, frontend or cloud deployment is required for the initial test.

## 1. Create a test directory

Open PowerShell with Docker Desktop running in Linux container mode.

```powershell
mkdir sceneforge-blender-service
cd sceneforge-blender-service
mkdir output
```

Create the following three files:

```text
sceneforge-blender-service/
├── Dockerfile
├── startup.py
├── test_mcp.py
└── output/
```

## 2. Dockerfile

Use Ubuntu with Blender, Xvfb and Mesa software rendering.

```dockerfile
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV LIBGL_ALWAYS_SOFTWARE=1
ENV GALLIUM_DRIVER=llvmpipe
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    xauth \
    xz-utils \
    libgl1 \
    libegl1 \
    libgl1-mesa-dri \
    libglu1-mesa \
    libxi6 \
    libxxf86vm1 \
    libxfixes3 \
    libxrender1 \
    libxkbcommon0 \
    libxkbcommon-x11-0 \
    libsm6 \
    libice6 \
    libx11-xcb1 \
    libwayland-client0 \
    libwayland-cursor0 \
    libwayland-egl1 \
    libdecor-0-0 \
    mesa-utils \
    python3 \
    python3-requests \
    tini \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Official Blender build from blender.org (Ubuntu's package lacks USD support)
ARG BLENDER_VERSION=5.3.1
RUN BLENDER_SERIES="${BLENDER_VERSION%.*}" \
    && curl -fL "https://download.blender.org/release/Blender${BLENDER_SERIES}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
    | tar -xJ -C /opt \
    && ln -s "/opt/blender-${BLENDER_VERSION}-linux-x64/blender" /usr/local/bin/blender

WORKDIR /app

RUN curl -fL \
    https://raw.githubusercontent.com/ahujasid/mcp-for-blender/main/addon.py \
    -o /app/blender_mcp.py

COPY startup.py test_mcp.py /app/

RUN mkdir -p /output

CMD ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24", "blender", "--factory-startup", "--python", "/app/startup.py"]
```

**Important:** Do not use `blender -b`. Xvfb provides the virtual display required by Blender's graphical event loop.

## 3. startup.py

Automatically register Blender MCP and start its socket server.

```python
import bpy
import sys

sys.path.insert(0, "/app")

import blender_mcp

blender_mcp.register()


def start_server():
    bpy.context.scene.blendermcp_port = 9876

    bpy.ops.blendermcp.start_server()

    print("SceneForge Blender MCP started", flush=True)

    return None


bpy.app.timers.register(
    start_server,
    first_interval=3.0
)
```

The `blendermcp.start_server` operator is provided by the existing add-on.

## 4. test_mcp.py

Test the Blender add-on socket directly, without Claude or API credits. This is a raw socket smoke test, not yet a full MCP protocol test.

```python
import socket
import json
import sys

command = {
    "type": "get_scene_info",
    "params": {}
}

if "--export" in sys.argv:
    command = {
        "type": "execute_code",
        "params": {
            "code": """
import bpy

bpy.ops.mesh.primitive_cube_add(
    location=(2, 0, 0)
)

bpy.ops.wm.usd_export(
    filepath="/output/test.usdc"
)
"""
        }
    }

with socket.create_connection(
    ("127.0.0.1", 9876), timeout=30
) as sock:

    sock.sendall(json.dumps(command).encode())

    data = b""

    while True:
        chunk = sock.recv(65536)

        if not chunk:
            raise RuntimeError("Connection closed")

        data += chunk

        try:
            result = json.loads(data)
            print(json.dumps(result, indent=2))
            break
        except json.JSONDecodeError:
            continue
```

## 5. Build and run

Execute in PowerShell:

```powershell
docker build -t sceneforge-blender .
```

```powershell
docker run -d --name sceneforge-blender --shm-size=512m -v "${PWD}/output:/output" sceneforge-blender
```

Check startup logs:

```powershell
docker logs -f sceneforge-blender
```

Expected startup messages (exact wording may vary):

```text
BlenderMCP server started on localhost:9876
SceneForge Blender MCP started
```

Press Ctrl+C to exit the log stream; the container continues running.

## 6. Test connectivity and USD generation

### Test 1 — Inspect scene

```powershell
docker exec sceneforge-blender python3 /app/test_mcp.py
```

You should receive JSON containing Blender scene information. Check that the response indicates success.

### Test 2 — Generate USD

```powershell
docker exec sceneforge-blender python3 /app/test_mcp.py --export
```

Check the output directory:

```powershell
dir output
```

Expected file:

```text
output/test.usdc
```

### Test 3 — Visualize USD

Open [Needle USD Viewer](https://usd-viewer.needle.tools/) and load `test.usdc`.

If this works, you have demonstrated Blender scene manipulation and USD generation entirely inside Docker.

## 7. Connect Claude Desktop — next step

After the socket tests pass, add the official MCP server package to the container.

Add the following to the Dockerfile before `CMD`:

```dockerfile
RUN apt-get update && apt-get install -y python3-venv

RUN python3 -m venv /opt/mcp

RUN /opt/mcp/bin/pip install mcp-for-blender
```

Rebuild and recreate the container:

```powershell
docker build -t sceneforge-blender .
docker rm -f sceneforge-blender
docker run -d --name sceneforge-blender --shm-size=512m -v "${PWD}/output:/output" sceneforge-blender
```

Add this MCP configuration to Claude Desktop (merge with any existing MCP server configuration):

```json
{
  "mcpServers": {
    "sceneforge-blender": {
      "command": "docker",
      "args": [
        "exec",
        "-i",
        "sceneforge-blender",
        "/opt/mcp/bin/mcp-for-blender"
      ]
    }
  }
}
```

Restart Claude Desktop and test:

> Create a simple living room with a sofa and coffee table. Export the entire scene to /output/living-room.usdc.

Refer to the [upstream Blender MCP repository](https://github.com/ahujasid/mcp-for-blender) for the package name and executable if they differ in the version you install.

## 8. Cloud Run compatibility

Once the above works, the container becomes the foundation for a separately deployed Blender service.

```mermaid
flowchart TD
    A[SceneForge Studio web application] -->|Authenticated HTTPS / MCP| B
    subgraph CR[Cloud Run — Blender service]
        B[FastAPI + OpenTelemetry] --> C[MCP server — localhost]
        C --> D[Blender + Xvfb + Mesa]
    end
    D --> E[Cloud Storage — USD assets]
    B --> F[Existing OpenTelemetry server]
```

Suggested initial Cloud Run configuration:

| Setting | Value |
|---|---|
| CPU | 2 vCPU |
| Memory | 4 GB |
| GPU | None |
| Concurrency | 1 |
| Maximum instances | 1 |
| Minimum instances | 0 |
| Request timeout | 300 seconds |
| Architecture | Linux AMD64 |

You will still need to add a thin authenticated HTTP or Streamable HTTP MCP interface, listening on `0.0.0.0:$PORT` (normally 8080), process supervision, readiness checks and persistent asset storage. The current Dockerfile is a local compatibility test, not yet a Cloud Run-ready HTTP service.

Keep Blender's raw execution socket private. Persist USD and dependent assets outside the container because Cloud Run instances are ephemeral. Do not rely on an in-memory Blender scene surviving across requests or instance restarts.

Repository separation:

| Repository | Responsibility |
|---|---|
| `sceneforge-studio` | React, Needle USD Viewer, Claude chat, orchestration, custom USD MCP |
| `sceneforge-blender-service` | Blender, Xvfb, Blender MCP, USD export, catalog rendering |

## 9. Checklist

- [ ] Docker image builds
- [ ] Blender starts with Xvfb
- [ ] Blender MCP socket starts
- [ ] Scene information returned
- [ ] USD exported
- [ ] USD opens in Needle
- [ ] Claude Desktop connects through Docker
- [ ] Claude generates furnished room
- [ ] Add OpenTelemetry instrumentation
- [ ] Add FastAPI and deploy to Cloud Run

**Focus on steps 1–6 first.** No Claude API key is required for these tests. Enable OpenTelemetry in the MCP client as early as possible, using the existing collector; this sample does not yet include instrumentation.

## Limitations

This setup is a proposed compatibility test and has not been executed end to end. Potential blockers include Blender version compatibility, upstream add-on changes, Python dependencies, Mesa software rendering and memory constraints. Pin compatible Blender and MCP versions after the initial test succeeds. Cloud Run compatibility is not established by the local smoke test alone. Never publicly expose port 9876: the Blender add-on can execute arbitrary Python code.

## References

- [Blender MCP](https://github.com/ahujasid/mcp-for-blender)
- [Needle USD Viewer](https://github.com/needle-tools/usd-viewer)
- [Blender USD documentation](https://docs.blender.org/manual/en/latest/files/import_export/usd.html)
- [Cloud Run container runtime contract](https://cloud.google.com/run/docs/container-contract)
- [OpenTelemetry Python exporters](https://opentelemetry.io/docs/languages/python/exporters/)
