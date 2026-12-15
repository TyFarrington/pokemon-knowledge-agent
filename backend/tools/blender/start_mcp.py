# Run by Blender at launch: start BlenderMCP's socket server once the UI is up
# (same as clicking "Connect to Claude" in the sidebar).
import bpy


def _start():
    try:
        bpy.ops.blendermcp.start_server()
        print("BlenderMCP server started")
    except Exception as exc:  # noqa: BLE001 - report and keep Blender open
        print("BlenderMCP start failed:", exc)


bpy.app.timers.register(_start, first_interval=2.0)
