"""
Smoke test for the official Blender Lab MCP server.

Starts the stdio MCP server (/opt/blender-lab-mcp/bin/blender-mcp), which
connects to the Blender add-on's bridge on localhost:9876, then:
  1. initialize
  2. tools/list
  3. tools/call execute_blender_code (scene info, or a USD export with --export)

Usage (inside the container):
  python3 /app/test_lab_mcp.py
  python3 /app/test_lab_mcp.py --export
"""

import json
import subprocess
import sys

SERVER = ["/opt/blender-lab-mcp/bin/blender-mcp", "--transport", "stdio"]

SCENE_INFO_CODE = """
import bpy
scene = bpy.context.scene
print("Blender", bpy.app.version_string)
print("Scene:", scene.name)
for obj in scene.objects:
    print(" -", obj.name, obj.type, tuple(round(v, 3) for v in obj.location))
"""

EXPORT_CODE = """
import bpy

bpy.ops.mesh.primitive_cube_add(
    location=(2, 0, 0)
)

bpy.ops.wm.usd_export(
    filepath="/output/test.usdc"
)
print("Exported /output/test.usdc")
"""


def main():
    code = EXPORT_CODE if "--export" in sys.argv else SCENE_INFO_CODE

    proc = subprocess.Popen(
        SERVER,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    next_id = 0

    def send(method, params=None, notify=False):
        nonlocal next_id
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            next_id += 1
            msg["id"] = next_id
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if notify:
            return None
        # Skip notifications/log messages until our response arrives.
        while True:
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server exited unexpectedly")
            reply = json.loads(line)
            if reply.get("id") == msg["id"]:
                if "error" in reply:
                    raise RuntimeError(f"{method} failed: {reply['error']}")
                return reply["result"]

    try:
        init = send("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test_lab_mcp", "version": "1.0"},
        })
        info = init.get("serverInfo", {})
        print(f"Connected to {info.get('name')} {info.get('version', '')}")
        send("notifications/initialized", notify=True)

        tools = send("tools/list", {})["tools"]
        print(f"{len(tools)} tools:", ", ".join(t["name"] for t in tools))

        result = send("tools/call", {
            "name": "execute_blender_code",
            "arguments": {"code": code},
        })
        print("execute_blender_code result:")
        for item in result.get("content", []):
            if item.get("type") == "text":
                print(item["text"])
            else:
                print(f"[{item.get('type')} content]")
        if result.get("isError"):
            sys.exit(1)
    finally:
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    main()
