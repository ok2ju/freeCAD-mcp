# FreecadMCP: start the MCP bridge when the FreeCAD GUI opens.
# FreeCAD puts this folder on sys.path before it runs this file, both for a plain
# Mod/FreecadMCP copy and for an Addon Manager clone (package.xml <subdirectory>).
import FreeCAD

try:
    from PySide import QtCore

    import freecad_mcp_bridge

    freecad_mcp_bridge.start()  # logs "FreecadMCP bridge listening on 127.0.0.1:<port>"
    # Keep the timer on the module so it is not garbage-collected.
    freecad_mcp_bridge._timer = QtCore.QTimer()
    freecad_mcp_bridge._timer.timeout.connect(freecad_mcp_bridge.drain)
    freecad_mcp_bridge._timer.start(50)
except Exception as exc:
    FreeCAD.Console.PrintError(f"FreecadMCP bridge failed to start: {exc}\n")
