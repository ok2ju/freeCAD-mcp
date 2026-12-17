# freecad-mcp

Lets Claude Code inspect, edit, screenshot and export the model open in FreeCAD 26.3 (macOS) through six MCP tools.

Two processes:

- `server.py` is the MCP server. Claude Code starts it over stdio.
- `addon/FreecadMCP` is a FreeCAD add-on. It starts a bridge inside FreeCAD on `127.0.0.1`, on a port the OS picks, and runs every request on FreeCAD's main thread.

The add-on writes the port and a fresh random token to `~/.freecad-mcp/connection.json` (folder mode `0700`, file mode `0600`) each time FreeCAD starts. `server.py` reads that file for every call. Set `FREECAD_MCP_HOME` to use another folder (both sides read it).

## Install

Requirements:

- FreeCAD 26.3 in `/Applications`. Start it once, so it creates its user folders.
- [uv](https://docs.astral.sh/uv/), to run `server.py`.
- The `claude` CLI (Claude Code).

Install has three parts: (1) put the add-on into FreeCAD, (2) register the MCP server with Claude Code, (3) make Claude Code ask before `run_python`. Part 1 has two options. Use option A unless you are changing the add-on code.

### 1A. Add-on through the Addon Manager (recommended)

The Addon Manager installs from a git URL, so the repo must be on a git host first (for example GitHub). It can be private only if your git on this Mac can clone it without a password prompt.

1. In FreeCAD, open the preferences (**FreeCAD → Settings…** or **Preferences…** in the macOS menu bar) and select **Addon Manager**.
2. Under **Custom repositories**, click the add button below the table. In the **Custom Repository** dialog, enter the **Repository URL**, for example `https://github.com/<you>/freecad-mcp`, and the **Branch** `main`. Click **OK**, then **OK** again to close the settings.
3. Open **Tools → Addon Manager**. Find `freecad-mcp` in the list. Use the search box if the list is long.
4. Click **Install**. The Addon Manager clones the whole repo to:

   ```
   ~/Library/Application Support/FreeCAD/v26-3/Mod/freecad-mcp
   ```

   The folder name is the last part of the URL. FreeCAD reads `package.xml` in that folder and runs `addon/FreecadMCP/InitGui.py` from it.
5. Restart FreeCAD.

To update, open **Tools → Addon Manager**. When a new commit is on `main`, it marks `freecad-mcp` as "Update available". Select it, click **Update**, and restart FreeCAD. To uninstall, select `freecad-mcp` there and click **Uninstall**.

In parts 2 and 3, the server folder is the Addon Manager clone:

```sh
SERVER_DIR="$HOME/Library/Application Support/FreeCAD/v26-3/Mod/freecad-mcp"
```

That way the add-on and `server.py` always come from the same version.

### 1B. Add-on as a manual copy (for add-on development)

Use this when you edit `addon/FreecadMCP` in a local checkout and do not want to push every change. Run from the repo root:

```sh
MOD="$HOME/Library/Application Support/FreeCAD/v26-3/Mod"
mkdir -p "$MOD"
rm -rf "$MOD/FreecadMCP"
cp -R addon/FreecadMCP "$MOD/"
rm -rf "$MOD/FreecadMCP/__pycache__"
```

- Run the `mkdir` first. If `Mod` does not exist, `cp -R` creates `Mod` itself as the copy, and FreeCAD loads nothing. The result must be `Mod/FreecadMCP/InitGui.py`.
- Copy, do not symlink.
- Run the whole block again after every change in `addon/`, then restart FreeCAD.
- Do not use 1A and 1B together. Two copies start two bridges, and both write `connection.json`.

In parts 2 and 3, the server folder is your checkout:

```sh
SERVER_DIR="$(pwd)"
```

### 2. Register the MCP server with Claude Code

Run this in the same shell where you set `SERVER_DIR`:

```sh
claude mcp add --scope user freecad -- uv run --directory "$SERVER_DIR" server.py
```

- `--scope user` makes `freecad` available in every project.
- If `freecad` is already registered (for example with an old path), run `claude mcp remove --scope user freecad` first.
- `claude mcp get freecad` shows the stored command. Check that the path is right.
- The first start runs `uv` to create `.venv` in `SERVER_DIR`. That can take a few seconds.

### 3. Make Claude Code ask before every `run_python`

`run_python` runs any Python inside FreeCAD. Open `~/.claude/settings.json` and add `mcp__freecad__run_python` to `permissions.ask`. If the file does not exist, create it with this content:

```json
{
  "permissions": {
    "ask": ["mcp__freecad__run_python"]
  }
}
```

If the file already exists, merge the rule into it. Keep your other keys. If `permissions.ask` already has entries, append the rule to that list. The file must stay valid JSON, or Claude Code ignores it.

### Uninstall

1. Remove the add-on: Addon Manager → `freecad-mcp` → **Uninstall** (1A), or delete `Mod/FreecadMCP` (1B).
2. Run `claude mcp remove --scope user freecad`.
3. Remove `mcp__freecad__run_python` from `~/.claude/settings.json`.
4. Optionally, delete `~/.freecad-mcp` (connection file and exports).

## Connect Claude Code

Check the install:

1. Start FreeCAD. Open the Report view (**View → Panels → Report view**). It shows `FreecadMCP bridge listening on 127.0.0.1:<port>`. The bridge starts every time FreeCAD opens. Quit FreeCAD to stop it.
2. Start Claude Code and run `/mcp`. It shows `freecad` connected with 6 tools.
3. Ask for something small, for example "list the objects in FreeCAD".

Troubleshooting:

- `FreeCAD bridge is not running`: FreeCAD is closed, or the add-on did not load. Check that `Mod/freecad-mcp/package.xml` (1A) or `Mod/FreecadMCP/InitGui.py` (1B) exists. Look in the Report view for `FreecadMCP bridge failed to start`.
- `/mcp` shows `freecad` failed: run `uv run --directory "$SERVER_DIR" server.py` in a terminal. It must start and wait without errors. Press Ctrl-C to stop it.
- Claude Code reports a timeout while the FreeCAD confirm dialog is open: the dialog waits up to 300 s. Raise Claude Code's MCP tool timeout, for example `MCP_TOOL_TIMEOUT=320000 claude` (milliseconds).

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

- `run_python` runs arbitrary code with your user rights. Two gates guard it: the Claude Code `ask` prompt (the `permissions.ask` rule from Install part 3) and the FreeCAD dialog, which shows the full code. Cancel is the default button. Cancel returns `declined in FreeCAD` and runs nothing.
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
