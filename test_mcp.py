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