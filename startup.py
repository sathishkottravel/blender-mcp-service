import bpy
import traceback
import sys

# --- Community "MCP for Blender" add-on (ahujasid), replaced by Blender Lab's below ---
# sys.path.insert(0, "/app")
#
# import blender_mcp
#
# blender_mcp.register()
#
#
# def start_server():
#     try:
#         # The add-on reads the port from its preferences (default 9876) and
#         # auto-starts the server; this call is a no-op if it is already serving.
#         bpy.ops.blendermcp.start_server()
#
#         server = getattr(bpy.types, "blendermcp_server", None)
#         if server is not None and server.is_serving():
#             print(f"Blender MCP Service started on {server.host}:{server.port}", flush=True)
#         else:
#             print("Blender MCP Service failed to start", flush=True)
#     except Exception:
#         traceback.print_exc()
#         sys.stdout.flush()
#
#     return None
#
#
# bpy.app.timers.register(
#     start_server,
#     first_interval=3.0
# )


# --- Official Blender Lab MCP add-on (extension id "mcp", installed in the image) ---
import addon_utils

ADDON_MODULE = "bl_ext.user_default.mcp"
START_TIMEOUT = 30.0  # seconds to wait for the bridge before reporting failure
POLL_INTERVAL = 1.0

_waited = 0.0
_start_requested = False


def _bridge_running():
    from bl_ext.user_default.mcp import mcp_to_blender_server
    return mcp_to_blender_server.is_running()


def _prefs():
    return bpy.context.preferences.addons[ADDON_MODULE].preferences


def check_server():
    global _waited, _start_requested
    try:
        if _bridge_running():
            prefs = _prefs()
            print(f"Blender MCP Service (Blender Lab) started on {prefs.host}:{prefs.port}", flush=True)
            return None

        # The add-on auto-starts its bridge after "Auto Start Delay" (1 s).
        # If that hasn't happened after a few seconds, start it explicitly.
        if not _start_requested and _waited >= 5.0:
            _start_requested = True
            bpy.ops.blmcp.server_start()

        _waited += POLL_INTERVAL
        if _waited > START_TIMEOUT:
            print("Blender MCP Service (Blender Lab) failed to start", flush=True)
            return None
        return POLL_INTERVAL
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        return None


try:
    loaded_default, loaded_state = addon_utils.check(ADDON_MODULE)
    if not loaded_state:
        addon_utils.enable(ADDON_MODULE, default_set=True)
except Exception:
    traceback.print_exc()
    sys.stdout.flush()

bpy.app.timers.register(check_server, first_interval=POLL_INTERVAL)
