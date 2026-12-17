# FreecadMCP: start the MCP bridge when the FreeCAD GUI opens.
# FreeCAD runs this file with exec(), so __file__ is not set. Build the folder path from the user Mod dir.
import os
import sys

import FreeCAD

_mod_dir = os.path.join(FreeCAD.getUserAppDataDir(), "Mod", "FreecadMCP")
if _mod_dir not in sys.path:
    sys.path.insert(0, _mod_dir)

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
