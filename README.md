# freecad-mcp

Lets Claude Code inspect, edit, screenshot and export the model open in FreeCAD 26.3 (macOS) through six MCP tools.

Two processes:

- `server.py` is the MCP server. Claude Code starts it over stdio.
- `addon/FreecadMCP` is a FreeCAD add-on. It starts a bridge inside FreeCAD on `127.0.0.1`, on a port the OS picks, and runs every request on FreeCAD's main thread.

The add-on writes the port and a fresh random token to `~/.freecad-mcp/connection.json` (folder mode `0700`, file mode `0600`) each time FreeCAD starts. `server.py` reads that file for every call. Set `FREECAD_MCP_HOME` to use another folder (both sides read it).

## Install

Requirements: FreeCAD 26.3 in `/Applications`, and [uv](https://docs.astral.sh/uv/).

1. Copy the add-on into FreeCAD's user Mod folder. Copy it, do not symlink it:

   ```sh
   mkdir -p "$HOME/Library/Application Support/FreeCAD/v26-3/Mod"
   cp -R addon/FreecadMCP "$HOME/Library/Application Support/FreeCAD/v26-3/Mod/"
   ```

   Without the `mkdir`, a missing `Mod` folder makes `cp` create `Mod` itself as the copy, and FreeCAD loads nothing. The result must be `Mod/FreecadMCP/InitGui.py`.

2. Restart FreeCAD. The Report view (View → Panels → Report view) shows:

   ```
   FreecadMCP bridge listening on 127.0.0.1:<port>
   ```

The bridge starts every time FreeCAD opens. To stop it, quit FreeCAD. To disable it, delete the `FreecadMCP` folder from the Mod folder. After you change files in `addon/`, copy them again and restart FreeCAD.

## Connect Claude Code

```sh
claude mcp add --scope user freecad -- uv run --directory /path/to/freecad-mcp server.py
```

Replace `/path/to/freecad-mcp` with the absolute path of this repo. Then make Claude Code ask before every `run_python` call. Add this to `~/.claude/settings.json`:

```json
{
  "permissions": {
    "ask": ["mcp__freecad__run_python"]
  }
}
```

Check with `/mcp` in Claude Code: `freecad` is connected with 6 tools.

The `run_python` confirm dialog in FreeCAD waits up to 300 s. If Claude Code reports a timeout while that dialog is open, raise its MCP tool timeout, for example `MCP_TOOL_TIMEOUT=320000 claude` (milliseconds).

## Tools

All tools act on the active document. An object entry is `{name, label, type, valid, status}`, plus `bbox` `[xmin, ymin, zmin, xmax, ymax, zmax]` and `volume` for objects with a shape.

| Tool | What it does |
|------|--------------|
| `list_objects()` | Entries for every object in the active document. |
| `get_object(name)` | One entry plus all property values and the expressions `[property, expression]`. |
| `set_parameters(sheet, values)` | Sets spreadsheet cells by alias, then recomputes, as one undo step. If any alias is unknown, nothing changes. Returns `invalid` objects. |
| `run_python(code, label)` | Runs Python in FreeCAD (`App`, `FreeCAD`, `Gui` are defined) as one undo step named `label`. FreeCAD shows the code and waits for Run or Cancel. An exception rolls the whole step back. Returns `stdout`, `added`, `removed` (`Doc.Object`) and `invalid`. |
| `screenshot(view, width, height)` | PNG of the 3D view. `view` is `current`, `iso`, `front`, `top`, `right`, `rear`, `left` or `bottom`. Any view other than `current` moves your camera and fits all. Size is clamped to 100..2000 px. |
| `export(objects, format)` | Writes `step`, `stl` or `3mf` to `$FREECAD_MCP_HOME/exports/<doc>-<YYYYmmdd-HHMMSS>.<ext>` (default `~/.freecad-mcp`). A second export in the same second gets a `-2` suffix. Returns `path` and `bytes`. |

## Security

- `run_python` runs arbitrary code with your user rights. Two gates guard it: the Claude Code `ask` prompt (from the `permissions.ask` entry above) and the FreeCAD dialog, which shows the full code. Cancel is the default button. Cancel returns `declined in FreeCAD` and runs nothing.
- The bridge binds only `127.0.0.1`. Every request must carry the token from `connection.json`. A wrong token or a malformed request gets `unauthorized` and runs nothing. Other local users cannot read the token (mode `0600`). Any process running as your user can read it.
- The token changes every time FreeCAD starts.
- `export` takes no path from the model. Files go only to the `exports` folder.
- A request that waits more than 300 s gets `timed out`. If its code had already started, it still finishes and can still change the document.

## Test

```sh
uv run python tests/e2e.py
```

The script starts a headless `freecadcmd` bridge in a temporary `FREECAD_MCP_HOME`, talks to `server.py` through the MCP client over stdio, and checks every tool except a real screenshot. It prints `e2e ok` on success. The headless bridge has no confirm dialog; it exists only for this test.

Manual GUI checks (the test cannot start FreeCAD.app):

1. After install and restart, the Report view shows `FreecadMCP bridge listening on 127.0.0.1:<port>`.
2. `/mcp` shows `freecad` connected with 6 tools.
3. "Take an iso screenshot" returns a PNG of the open model that is not blank.
4. "Make a 20 mm cube with run_python": the Claude Code prompt appears, then the FreeCAD dialog shows the code. Cancel gives `declined in FreeCAD` and adds nothing. Run adds the cube. One Edit → Undo removes it.
5. During checks 3 and 4, the Report view shows no `RuntimeError` about the main thread.
