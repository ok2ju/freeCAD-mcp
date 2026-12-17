"""MCP server (stdio) that forwards each tool call to the FreecadMCP bridge add-on inside FreeCAD.

Never write to stdout here: stdout carries the MCP protocol.
"""

import base64
import json
import os
import socket
from pathlib import Path
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError

HOME = Path(os.environ.get("FREECAD_MCP_HOME") or Path.home() / ".freecad-mcp")
SOCKET_TIMEOUT = 310  # the bridge waits up to 300 s for the main thread / confirm dialog

INSTRUCTIONS = """\
Drives the model open in the user's FreeCAD GUI. All tools act on the active document.
- After every change, check the `invalid` list in the result. Fix broken objects before you continue.
- Attach sketches to origin planes or datum planes, never to generated faces like `Face13`. Face names change when the model recomputes.
- Drive dimensions through spreadsheet aliases (`Params.width`) and change them with `set_parameters`, not by editing many objects.
- Each run_python call is one undo step, and the user must approve it in FreeCAD.
- Use screenshot to look at the result after geometry changes.
"""

mcp = MCPServer("freecad", instructions=INSTRUCTIONS)


def _call(method: str, **params):
    try:
        conn = json.loads((HOME / "connection.json").read_text())
        with socket.create_connection(("127.0.0.1", conn["port"]), timeout=SOCKET_TIMEOUT) as s:
            request = {"token": conn["token"], "method": method, "params": params}
            s.sendall((json.dumps(request) + "\n").encode())
            line = s.makefile("rb").readline()
    except (FileNotFoundError, ConnectionRefusedError):
        raise ToolError("FreeCAD bridge is not running. Start FreeCAD with the FreecadMCP add-on installed.")
    except TimeoutError:
        raise ToolError("FreeCAD bridge did not answer in time")
    except (OSError, ValueError, KeyError) as exc:
        raise ToolError(f"cannot reach the FreeCAD bridge ({type(exc).__name__}). Restart FreeCAD.")
    if not line:
        raise ToolError("FreeCAD bridge closed the connection without a reply")
    try:
        reply = json.loads(line)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise ToolError("FreeCAD bridge sent a malformed reply. Restart FreeCAD.")
    if not reply.get("ok"):
        raise ToolError(reply.get("error") or "unknown bridge error")
    return reply["result"]


@mcp.tool()
def list_objects() -> dict:
    """List the objects of the active document: name, label, type, valid, status, and bbox [xmin, ymin, zmin, xmax, ymax, zmax] plus volume for shapes."""
    return _call("list_objects")


@mcp.tool()
def get_object(name: str) -> dict:
    """Get one object by its internal Name: the list_objects entry plus all property values and its expressions [property, expression]."""
    return _call("get_object", name=name)


@mcp.tool()
def set_parameters(sheet: str, values: dict[str, str | float | int]) -> dict:
    """Set spreadsheet cells by alias, e.g. sheet="Params", values={"width": 25}, then recompute. One undo step.
    If any alias does not exist, nothing changes. Check `invalid` in the result."""
    return _call("set_parameters", sheet=sheet, values=values)


@mcp.tool()
def run_python(code: str, label: str = "MCP run_python") -> dict:
    """Run Python inside FreeCAD as one undo step named `label`. The user sees the code and must click Run.
    Names available: App, FreeCAD, Gui. print() output comes back in `stdout`.
    On an exception the whole step is rolled back. Call doc.recompute() after changes.
    Returns stdout, added and removed object names (Doc.Object), and `invalid` objects. Check `invalid`."""
    return _call("run_python", code=code, label=label)


@mcp.tool()
def screenshot(
    view: Literal["current", "iso", "front", "top", "right", "rear", "left", "bottom"] = "iso",
    width: int = 1000,
    height: int = 750,
) -> Image:
    """PNG of the 3D view. Any view other than "current" moves the user's camera and fits all. Size is clamped to 100..2000 px."""
    result = _call("screenshot", view=view, width=width, height=height)
    return Image(data=base64.b64decode(result["png_base64"]), format="png")


@mcp.tool()
def export(objects: list[str], format: Literal["step", "stl", "3mf"]) -> dict:
    """Export objects (internal Names) to a new file under $FREECAD_MCP_HOME/exports (default ~/.freecad-mcp/exports). Returns the path and size in bytes."""
    return _call("export", objects=objects, format=format)


if __name__ == "__main__":
    mcp.run()
