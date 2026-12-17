# FreeCAD and MCP: can you build an MCP server for FreeCAD, and is it useful?

Researched on 2026-12-15. The local install is FreeCAD 26.3 at `/Applications/FreeCAD.app` (arm64 macOS). The MCP version checked is spec revision 2026-07-28, and the Python SDK checked is v2.3.0. Every claim links to the source that owns it: the FreeCAD wiki, FreeCAD source at the `26.3` tag, the MCP spec and SDK repos, the Claude Code docs, or the source of the third-party projects. A few points are my own judgment, and those are marked as such. Star counts and "last push" dates come from the GitHub API on the research date.

## TL;DR

- **Yes, it is possible, and it has been done many times.** FreeCAD can be scripted end to end in Python. An MCP server for it is a thin layer that turns MCP tool calls into FreeCAD Python calls. The GitHub search API finds about 260 repositories matching "freecad mcp".
- **There are two workable architectures on macOS:**
  - **Headless** (`freecadcmd`, or importing FreeCAD with the bundled Python). It works on this Mac, and I checked creating, booleans, transactions, `isValid`, bounding boxes, spreadsheet expressions and STEP/STL/3MF export locally. It cannot render screenshots.
  - **A small addon inside the running GUI.** The addon hands requests to the Qt main thread, and a separate MCP server process talks to it. This is the only way to get viewport screenshots and work on the model you have open.
- **Your "26.3" is the official stable release, not a dev build.** FreeCAD switched to calendar versioning (`YY.N`), and 26.3 directly follows 1.1. The release notes list no removed or changed Python APIs, but two runtime changes in 26.3 affect any MCP bridge:
  - `FreeCADGui` entry points now raise an error when called off the main thread.
  - GUI-triggered recomputes can run on a background worker.
  - Neither change exists in 1.1.4.
- **Best existing starting point: [neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp)** (MIT, about 3,700 stars, pushed 2026-12-14). It uses the official MCP Python SDK. Its addon hands work to the GUI thread properly, and its typed tools wrap changes in undo transactions and check validity. It returns screenshots as real MCP images and has a restricted mode. Its weak spot is that authentication between its two processes is off by default.
- **Building your own is worth it only to learn, or to get a small, auditable tool set.** A first version needs about six tools.
- **It is useful for scripted, measurable work:** parametric parts driven by a spreadsheet, inspecting a model, batch export, repetitive edits, and drawing/FEM pipelines. **It is weak at free-form spatial design.** Results need a verification loop (validity, bounding box, screenshots).
- **The topological naming problem is mitigated since 1.0, not solved.** FreeCAD's own wiki says so.
- **Security:** an "execute Python" tool is full code execution as your user. Most existing bridges expose it over an unauthenticated localhost socket.

## 0. What "FreeCAD 26.3.0 Revision 20261203 (Git shallow)" means

**It is the stable release.** The installed build reports commit `bdfd04f951df2520c80ef7229a83e37b1d89d4a2` (from `FreeCAD.Version()`). That is exactly the commit of the [`26.3` tag](https://github.com/FreeCAD/FreeCAD/commit/bdfd04f951df2520c80ef7229a83e37b1d89d4a2) ("Tag stable version 26.3", 2026-12-03). The [GitHub release "FreeCAD 26.3"](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3) was published the same day and is not marked as a prerelease. It ships `FreeCAD_26.3-macOS15-arm64.dmg` and `-macOS11-arm64.dmg`. Weekly development builds are separate prereleases tagged `weekly-YYYY.MM.DD`. The "(Git shallow)" suffix appears to describe how the build checked out the source; the commit hash is what identifies the build. That reading is my inference.

**Why the number jumped from 1.1 to 26.3:** the release text says *"This is the first release on our new schedule of three releases per year with calendar-based version numbers, so 26.3 follows 1.1: nothing was skipped and nothing was renamed. The next release will be 27.1."* ([release](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3)). The process is defined in [FEP-0003](https://github.com/FreeCAD/FreeCAD-Enhancement-Proposals/blob/master/FEPs/FEP-0003-release-schedule/README.md):

- Versions are `YY.N`, and patch releases are `YY.N.P`.
- There are three releases per year. `.1` is a "quality-focused" release that branches on 31 January, and the others branch on 31 May and 30 September.
- Each release is supported until the next one branches.
- There is no LTS.

The [26.3 release notes](https://wiki.freecad.org/Release_notes_26.3) say the same in their "General" section.

**Does it matter for API compatibility?**

- **The published Python API did not change.** The release notes' "Removed Python API" and "Changed Python API" sections are empty. The only "New Python API" entry is a typing-stub generator ([Release notes 26.3, API section](https://wiki.freecad.org/Release_notes_26.3)).
- **Two runtime changes do matter for anything that drives FreeCAD from another thread or process.** I confirmed both in source, and neither is in the 1.1.4 tag:
  1. **Main-thread guards.** In 26.3, 27 `FreeCADGui` Python entry points call `requirePythonMainThread(...)` and raise `RuntimeError` if called from any thread other than the main one. They include `activeDocument`, `getDocument`, `runCommand`, `doCommand`, `updateGui`, `getMainWindow`, `activateWorkbench` and `show`/`hide` ([Gui/ApplicationPy.cpp#L94-L102](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/ApplicationPy.cpp#L94-L102), [#L530](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/ApplicationPy.cpp#L530), [#L1529](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/ApplicationPy.cpp#L1529), [#L1551](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/ApplicationPy.cpp#L1551); introduced in commit [2489d0c "Gui: Guard Python GUI entry points on main thread"](https://github.com/FreeCAD/FreeCAD/commit/2489d0c0abb078e7d72100eb0b32fa8c90e47b74), 2026-04-16). The C++ side does the same for view-provider access ([Gui/Application.cpp#L186-L196](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/Application.cpp#L186-L196)). Older bridges that call `FreeCADGui` straight from an RPC worker thread used to work by luck. On 26.3 they fail loudly.
  2. **Async and fine-grained recompute.** [PR #21292](https://github.com/FreeCAD/FreeCAD/pull/21292) added a background recompute worker. In 26.3 the preference `EnableAsyncRecompute` defaults to `true`, and `FineGrainedRecompute` also defaults to `true` ([App/Application.cpp#L805-L820](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/Application.cpp#L805-L820)). The release notes still call fine-grained recompute "experimental". The async path is used by the GUI's Recompute/Refresh command ([Gui/CommandDoc.cpp#L1898-L1915](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/CommandDoc.cpp#L1898-L1915)). Python's `doc.recompute()` still calls `Document::recompute` directly and synchronously ([App/DocumentPyImp.cpp#L735-L777](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/DocumentPyImp.cpp#L735-L777)). So a script that calls `doc.recompute()` and then reads `Shape` is still fine.
- **User folders are versioned.** On this Mac, `FreeCAD.getUserAppDataDir()` returns `~/Library/Application Support/FreeCAD/v26-3/`, and the config lives in `~/Library/Preferences/FreeCAD/v26-3/` (checked locally). The Addon Manager puts addons in `getUserAppDataDir()/Mod` (`addonmanager_freecad_interface.py`, line 244, in the installed bundle). Install guides that say `v1-1/Mod` must be read as `v26-3/Mod` for this version.
- **Version checks can break.** `FreeCAD.Version()[0]` is now `'26'`, so code that compares version strings, or assumes the major version is 0 or 1, can misbehave. FEP-0003 itself notes that tooling must be updated for CalVer.

## 1. Feasibility and integration architectures

### 1.1 What FreeCAD gives you to work with

Almost everything in FreeCAD is reachable from Python:

- documents and objects (`FreeCAD.newDocument`, `doc.addObject`)
- the Part/OCCT geometry kernel (`Part.makeBox`, booleans, `Shape.BoundBox`, `Shape.isValid()`)
- recompute (`doc.recompute()`)
- undo transactions
- import and export (STEP, STL, 3MF and more)
- spreadsheets and expressions
- TechDraw and FEM

The [Headless FreeCAD](https://wiki.freecad.org/Headless_FreeCAD) page describes all the non-GUI entry points, and the [Embedding FreeCAD](https://wiki.freecad.org/Embedding_FreeCAD) page describes using FreeCAD as a library. The only thing the MCP layer adds is a protocol around these calls.

### 1.2 Option A: headless (`freecadcmd`, or importing FreeCAD as a module)

**How it works.** `FreeCADCmd script.py` runs a script with the FreeCAD environment already set up. `FreeCADCmd "code"` runs inline code and exits. A plain Python interpreter can also `import FreeCAD` once FreeCAD's `lib` directory is on `sys.path`; the wiki gives `/Applications/FreeCAD.app/Contents/Resources/lib` as the macOS example ([Headless FreeCAD](https://wiki.freecad.org/Headless_FreeCAD)). The compiled module is built for FreeCAD's bundled interpreter, which here is Python 3.13.18 from conda-forge. In practice, "import FreeCAD as a module" means using `/Applications/FreeCAD.app/Contents/Resources/bin/python`, not your system Python.

**What I verified on this Mac.** I ran a script with `freecadcmd` in `$TMPDIR`. It produced:

- `UndoMode` = 1
- a transaction committed (`UndoCount` 1, name "make box")
- `doc.recompute()` returned 3
- `isValid()` True and `Shape.isValid()` True
- a correct `BoundBox` and `Volume`
- a box length driven by a spreadsheet alias through `setExpression`
- `Part.export` to STEP and `Mesh.export` to STL and 3MF, all of which worked
- a successful `import PartDesign`
- `import FreeCADGui` succeeded, but `FreeCAD.GuiUp` was 0

**Limits.** These come from [Headless FreeCAD](https://wiki.freecad.org/Headless_FreeCAD):

- Headless modes "are all unable to create view providers". GUI access is "very limited and generally not supported".
- So there are no viewport screenshots.
- The workaround the wiki gives is running the full GUI under Xvfb, which is Linux-only.
- When you import FreeCAD from an external interpreter, workbench modules under `Mod/` may need explicit `sys.path` entries.
- Headless also means you are working on files, not on the model open in front of you.

**Where the MCP server would run.** Putting the MCP SDK inside FreeCAD's bundled Python is awkward:

- `mcp` is not in the bundle. Pydantic, httpx and anyio are present, but Starlette, uvicorn, sse-starlette, jsonschema, PyJWT and the SDK's `httpx2` are not (checked with `pip list`).
- `mcp` is not on the Addon Manager's [allowed-packages list for Python 3.13](https://github.com/FreeCAD/Addons/blob/main/Data/Python/3.13/Allowed-Packages).
- `/Applications/FreeCAD.app` is code-signed with the hardened runtime (`codesign -dv` shows a TeamIdentifier and the `runtime` flag). Installing into its `site-packages` would modify a signed bundle and be lost on the next upgrade.

The practical headless design is therefore an MCP server in its own Python environment that runs `freecadcmd` as a subprocess, per call or as a long-lived worker. neka-nat's `execute_code_headless` tool does exactly this ([headless.py](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/headless.py)). One project's "embedded" mode, which imports FreeCAD into the MCP process, is documented by its own README as Linux-only and as crashing on macOS ([spkane README](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/README.md)).

### 1.3 Option B: an addon in the running GUI exposing RPC, bridged by an MCP server

This is what nearly every existing project does:

1. A FreeCAD workbench or macro starts a small server inside the GUI process, using XML-RPC, JSON over TCP, a Unix socket, or HTTP.
2. A separate MCP server process, started by Claude over stdio, forwards each tool call to it.

The constraints below are the ones that decide whether such a bridge is robust.

**The Qt main-thread rule.**

- Qt documents that "the GUI classes, notably QWidget and all its subclasses, are not reentrant" and may only be used from the main thread ([Qt: Threads and QObjects](https://doc.qt.io/qt-6/threads-qobject.html)).
- FreeCAD 26.3 now enforces this for its Python GUI API, as described in section 0.
- An RPC server's request handler normally runs on a worker thread, so it has to marshal the work onto the GUI thread and wait for the result.

The documented Qt ways to do that:

- **A queued signal/slot connection.** "The slot is invoked when control returns to the event loop of the receiver's thread." `BlockingQueuedConnection` additionally blocks the caller until the slot returns ([Qt: Threads and QObjects](https://doc.qt.io/qt-6/threads-qobject.html)). FreeCAD's own C++ uses exactly this to run code on the main thread: `QMetaObject::invokeMethod(..., blocking ? Qt::BlockingQueuedConnection : Qt::QueuedConnection)` ([Gui/Application.cpp#L420-L432](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/Application.cpp#L420-L432)).
- **A `QTimer` that lives on the main thread** and polls a `queue.Queue` that worker threads fill. Qt says a timer's `timeout()` fires on the timer's own thread, and "it is not possible to start a timer from another thread" ([QTimer docs](https://doc.qt.io/qt-6/qtimer.html)). So calling `QTimer.singleShot(0, fn)` from a plain Python worker thread is a classic bug. One project's source explicitly notes that such a callback "silently never fires" ([blwfish handler, ~L1386](https://github.com/blwfish/freecad-mcp/blob/main/AICopilot/freecad_mcp_handler.py)).

In the Python form both patterns are a few lines of PySide6. Worker threads put a request on a queue and block on a per-request result queue or `threading.Event`. The main thread either receives a queued signal or runs a periodic timer, executes the request, and posts the result back.

**The recompute model.**

- Changing a property marks an object "touched". Nothing is rebuilt until `doc.recompute()` runs. It returns the number of features it recomputed ([Document.pyi#L363-L372](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/Document.pyi#L363-L372)).
- After a recompute, `obj.isValid()` and `obj.getStatusString()` report errors per object; the status string is "the error description" when the object is invalid, else "Touched" or "Valid" ([DocumentObject.pyi#L158-L170](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/DocumentObject.pyi#L158-L170)).
- `Shape.isValid()` checks the geometry itself.
- A bridge should always recompute after a change and send these statuses back to the model.

**Transactions and undo.**

- `doc.openTransaction(name)`, `commitTransaction()` and `abortTransaction()` exist on the document. In current FreeCAD, `openTransaction` "calls `FreeCAD.setActiveTransaction(name)` instead, which will auto create a transaction … when any change happened in any opened document". Changes across several documents are undone together ([Document.pyi#L169-L188](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/Document.pyi#L169-L188)).
- Wrapping each tool call in one named transaction gives the user a single Ctrl+Z per agent action, and gives the bridge a rollback path on error.
- 26.3 also gives each document its own undo stack ([release notes, General](https://wiki.freecad.org/Release_notes_26.3)).
- The `UndoMode` property controls whether undo is recorded at all ([Document.pyi#L33](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/Document.pyi#L33)). It was 1 in my headless test. One project works around `abortTransaction` doing nothing when `UndoMode` is 0 ([ghbalf freecad_tools.py, `with_undo`](https://github.com/ghbalf/freecad-ai/blob/master/freecad_ai/tools/freecad_tools.py)).

**Screenshots.**

- The documented call is `Gui.ActiveDocument.ActiveView.saveImage("file.png", width, height, "Current")`. The background argument can also be `"White"` or `"Transparent"` ([Std ViewScreenShot](https://wiki.freecad.org/Std_ViewScreenShot)).
- In source the signature is `saveImage(filename, [width, height, background, comment, samples])` ([Gui/View3DPy.cpp#L1006-L1014](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/View3DPy.cpp#L1006-L1014)).
- It needs the GUI and the main thread.
- One mature project notes in source that on macOS, `saveImage()` can grab a blank frame when the FreeCAD window is covered or minimised, and it forces a redraw first ([neka-nat view_manager.py#L286](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/view_manager.py#L286)). Another uses macOS `screencapture` instead ([blwfish](https://github.com/blwfish/freecad-mcp)).

### 1.4 Option C: other routes the sources show

- **FreeCAD's built-in `Web` module.** `import Web; Web.startServer("127.0.0.1", port)` starts a `QTcpServer` inside FreeCAD ([Mod/Web/App/AppWeb.cpp#L44-L91](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Mod/Web/App/AppWeb.cpp#L44-L91)). Each incoming message is posted as a Qt event and handled on the main thread. The message is run as Python with `Base::Interpreter().runString(msg)`, and the result string is sent back ([Server.cpp#L129-L139, L154-L165, L197-L210](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Mod/Web/App/Server.cpp#L154-L210)). The only control is an optional `Web.registerServerFirewall(callable)` filter. It is effectively a built-in, unauthenticated remote Python console that already runs on the right thread. That is handy for an experiment, but as an MCP back end it has all the security problems in section 6.
- **An MCP server running inside the GUI process.** [CREATeNG/freecad-mcp-bridge](https://github.com/CREATeNG/freecad-mcp-bridge) and [ghbalf/freecad-ai](https://github.com/ghbalf/freecad-ai) serve MCP over HTTP from FreeCAD itself, so there is no second process. Because `mcp` is not available in the bundle, both implement the protocol by hand (see section 3).
- **Spawning the full GUI headlessly.** The wiki documents this only for Linux under Xvfb ([Headless FreeCAD](https://wiki.freecad.org/Headless_FreeCAD)). It does not apply to macOS.
- **A file-based bridge**, like the old [Macro Server](https://wiki.freecad.org/Macro_Server), which exchanges commands through files. It is a historical curiosity, not a good basis.

### 1.5 Comparison

| | A: headless `freecadcmd` | B: GUI addon + RPC + external MCP | C1: built-in `Web.startServer` | C2: MCP inside the GUI |
|---|---|---|---|---|
| Works on the model you have open | No (files only) | Yes | Yes | Yes |
| Screenshots | No | Yes (`saveImage`) | Yes, if you write the code | Yes |
| Main-thread handling | Not an issue (no GUI) | You must marshal (queued signal or QTimer) | Already on the main thread | You must marshal |
| MCP SDK usable | Yes, in a separate venv | Yes, in a separate venv | Yes, in a separate venv | No (hand-rolled protocol) |
| Moving parts | 1 process + subprocess | 2 processes + IPC | 2 processes + raw TCP | 1 process |
| Best for | Batch jobs, CI, export pipelines | Interactive agent work | Quick experiments only | Single-process installs via the Addon Manager |

## 2. MCP basics that matter here

- **Current spec version: `2026-07-28`.** It is marked "(latest)" in the spec site's navigation ([docs.json in the spec repo](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/docs.json)). It is a big revision ([changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)):
  - The protocol is stateless. The `initialize` handshake is gone, and each request carries its protocol version and client capabilities in `_meta`.
  - There is a new mandatory `server/discover`.
  - Streamable HTTP sessions are gone.
  - Server-to-client requests became "multi round-trip requests".
  - Roots, Sampling and Logging are deprecated.
  - The old HTTP+SSE transport is formally deprecated.
  - Older clients still exist, and the [versioning page](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) defines how servers serve both eras.
- **Tools, resources and prompts.** The spec's control hierarchy ([server overview](https://modelcontextprotocol.io/specification/2026-07-28/server)):
  - **Tools** are "model-controlled": functions the LLM calls to act. Every FreeCAD action is a tool.
  - **Resources** are "application-controlled" context the client attaches, such as a document tree or a parameter sheet.
  - **Prompts** are "user-controlled" templates, such as slash commands for "make a bracket".
  - For a FreeCAD server, tools do almost all the work. Resources and prompts are optional extras.
- **Images in tool results.** A tool result can contain `{"type": "image", "data": "<base64>", "mimeType": "image/png"}` ([tools spec, Image Content](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)). This is how a screenshot goes back to the model. Results can also carry `structuredContent` (any JSON) and `isError: true` for errors the model should see and react to.
- **Transports.**
  - **stdio:** "the client launches the MCP server as a subprocess". Messages are newline-delimited JSON-RPC on stdin/stdout. The server "MUST NOT write anything to its stdout that is not a valid MCP message", and logging goes to stderr ([stdio transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio)). For a FreeCAD bridge this means never `print()` to stdout in the MCP process.
  - **Streamable HTTP:** servers "MUST validate the `Origin` header … to prevent DNS rebinding attacks", "SHOULD bind only to localhost (127.0.0.1)" when local, and "SHOULD implement proper authentication" ([Streamable HTTP transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)).
  - For a local FreeCAD server, stdio is the simple choice.
- **The official Python SDK** ([modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk)):
  - **Releases:** the latest is v2.3.0 (2026-10-02). v2.0.0 shipped on 2026-07-28 together with the new spec, and the v1.x line is still maintained (v1.30.0, 2026-09-07) ([releases](https://github.com/modelcontextprotocol/python-sdk/releases)).
  - **Python version:** `requires-python = ">=3.11"` ([pyproject.toml](https://github.com/modelcontextprotocol/python-sdk/blob/main/pyproject.toml)). FreeCAD's bundled 3.13 meets that version requirement, but the dependencies are not in the bundle (section 1.2).
  - **FastMCP was renamed in v2.** In v2, *`FastMCP` is now `MCPServer`*. The README imports it as `from mcp.server import MCPServer`, and importing `mcp.server.fastmcp` raises `ModuleNotFoundError` with a pointer to the migration guide ([README](https://github.com/modelcontextprotocol/python-sdk/blob/main/README.md), [src/mcp/server/fastmcp.py](https://github.com/modelcontextprotocol/python-sdk/blob/main/src/mcp/server/fastmcp.py), [migration guide](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/migration.md)). Many existing FreeCAD servers were written against v1's `from mcp.server.fastmcp import FastMCP`. neka-nat tries both imports ([server.py#L10-L17](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/server.py#L10-L17)).
  - **Tools and images:** a tool is a type-hinted function decorated with `@mcp.tool()`. Returning the SDK's `Image(path=...)` or `Image(data=...)` helper produces an `ImageContent` block ([docs/servers/media.md](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/servers/media.md)).
  - **Running it:** `mcp.run()` with no argument uses stdio. `transport="streamable-http"` defaults to `127.0.0.1:8000` ([docs/run/index.md](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/index.md)).
  - **Older clients:** a v2 server answers both protocol eras on stdio and HTTP. `Server.run` drives `serve_dual_era_loop`, which picks the era from the client's first request ([runner.py](https://github.com/modelcontextprotocol/python-sdk/blob/main/src/mcp/server/runner.py), [docs/run/legacy-clients.md](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/legacy-clients.md)).
  - **Don't confuse the packages:** the standalone `fastmcp` package (PrefectHQ/jlowin) is a separate project from the official SDK. One FreeCAD server below uses it.

## 3. Existing FreeCAD MCP servers

### 3.1 Is there an official FreeCAD effort?

No. A feature request for a "Native MCP Server with Dynamic Workbench and Add-on Capability Discovery" ([FreeCAD issue #34678](https://github.com/FreeCAD/FreeCAD/issues/34678)) was closed as *not planned* on 2026-11-29. A FreeCAD member replied: *"I don't see the value over an addon. Everything in Freecad can be done with python API. That is what current MCP addons use."* The project has also been closing issues that look AI-generated without review ([issue #32671](https://github.com/FreeCAD/FreeCAD/issues/32671)).

The official [Addon Manager index](https://github.com/FreeCAD/Addons/blob/main/Data/Index.json) lists two MCP addons, `freecad-mcp-bridge` (CREATeNG) and `freecad-mcp-plus` (Connor9220). Both are marked `"curated": false` and `freecad_min: 1.1.0`. neka-nat, spkane, ghbalf and the others are not in the index and are installed by hand.

### 3.2 Overview

I read the source of each project, not just the README; sub-agents did the bulk reading and I spot-checked the key lines myself. Line references point to each repo's default branch at the commit cloned on 2026-12-15.

| Project | Stars | Last push | License | Architecture | IPC and auth | Tools | macOS notes |
|---|---|---|---|---|---|---|---|
| [neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp) | ~3,740 | 2026-12-14 | MIT | GUI addon + external stdio/HTTP MCP server (official SDK, v1 or v2) | XML-RPC on 127.0.0.1:9875. Token optional, off by default. Host/Origin checks. | 23 tools + 1 prompt | Docs cover macOS. The server needs Python ≥3.12 via `uvx`. |
| [spkane/freecad-addon-robust-mcp-server](https://github.com/spkane/freecad-addon-robust-mcp-server) | ~300 | 2026-12-07 | Apache-2.0 AND MIT | Workbench bridge + external MCP server (SDK v2) | JSON-RPC TCP :9876 or XML-RPC :9875. Loopback enforced in code. HMAC pairing required. | ~175 tools, 13 resources, 12 prompts | Installer knows macOS paths. "Embedded" mode crashes on macOS. |
| [CREATeNG/freecad-mcp-bridge](https://github.com/CREATeNG/freecad-mcp-bridge) | ~47 | 2026-12-09 | MIT | MCP over HTTP inside FreeCAD (hand-rolled, no deps) | 127.0.0.1:39280/mcp. Bearer token required. TLS forced off-loopback. | 3 (Python exec, file exec, paging) | In the Addon Manager. Node stdio shim for Claude Desktop. |
| [ghbalf/freecad-ai](https://github.com/ghbalf/freecad-ai) | ~660 | 2026-12-14 | LGPL-2.1 | In-FreeCAD AI chat workbench that calls LLM APIs itself, **plus** an MCP server (stdio headless, or HTTP in the GUI) | 127.0.0.1:3000. Host/Origin checks. Bearer token optional. | ~70 | README says developed on Linux, untested on macOS. |
| [blwfish/freecad-mcp](https://github.com/blwfish/freecad-mcp) | ~74 | 2026-12-14 | LGPL-2.1 | Addon + external stdio MCP server (SDK low-level API) | Unix socket, mode 0600, on macOS/Linux | 41 | Developed on macOS. Uses `screencapture` for screenshots. |
| [bonninr/freecad_mcp](https://github.com/bonninr/freecad_mcp) | ~230 | 2025-03-20 | MIT | Addon + external stdio script | Raw TCP localhost:9876, no auth, no framing | 2 (both `exec`) | Stale. README points to the pre-1.0 Mod path. |
| [contextform/freecad-mcp](https://github.com/contextform/freecad-mcp) | ~145 | 2025-08-15 | none in repo | Addon + stdio bridge | `/tmp/freecad_mcp.sock`, no auth | 7 | Stale. No LICENSE file. |
| [theosib/FreeCAD-MCP-Server](https://github.com/theosib/FreeCAD-MCP-Server) | ~38 | 2026-03-05 | none in repo | Addon + FastMCP stdio server, inspection-focused | TCP 127.0.0.1:9876, no auth | 9 | Notes that FreeCAD doesn't reliably follow symlinks on macOS. |
| [sandraschi/freecad-mcp](https://github.com/sandraschi/freecad-mcp) | ~36 | 2026-12-15 | MIT | Headless `FreeCADCmd` + optional GUI macro bridge (standalone `fastmcp`) | HTTP mode binds `0.0.0.0` by default | ~60+ | Effectively Windows-only (hard-coded paths). |

### 3.3 The projects worth considering, in more detail

**neka-nat/freecad-mcp (v0.1.34). This is the reference implementation.**

- **Architecture:** an addon (`addon/FreeCADMCP`) starts a threaded XML-RPC server on port 9875 ([rpc_server.py#L928](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/rpc_server.py#L928)). The MCP server (`freecad-mcp` on PyPI) runs separately.
- **Bind address and auth:** it binds `127.0.0.1` unless you enable remote access, which switches it to `0.0.0.0` with an IP allowlist ([rpc_server.py#L950-L962](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/rpc_server.py#L950-L962)). An optional token is compared with `hmac.compare_digest`. The addon rejects requests that carry an `Origin` header and checks `Host` ([ip_filter.py](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/ip_filter.py)).
- **GUI dispatch:** this is the best of the group. A queued Qt signal wakes the main thread (`self._sig.connect(self._on_wake, QtCore.Qt.QueuedConnection)`, [gui_dispatch.py#L127](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/gui_dispatch.py#L127)). A heartbeat timer acts as a fallback. Each call has its own timeouts and stuck-task detection, and dispatch is deferred while a mouse button is held or a modal dialog is open.
- **Transactions and validation:** typed create and edit tools use `openTransaction` → `recompute` → `commitTransaction`, with `abortTransaction` on failure ([object_factory.py](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/object_factory.py)). They then check `isValid()` and object state ([object_validation.py](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/object_validation.py)). `execute_code(rollback=True)` wraps a script in one transaction ([script_transaction.py](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/script_transaction.py)).
- **Tools:** `create_document`, `create_object`, `edit_object`, `delete_object`, `get_objects`, `get_object`, `list_documents`, `get_view` (screenshot), `execute_code`, `execute_code_async`, `execute_code_headless`, parts-library tools, `run_fem_analysis`, status tools, and a set of "spatial comment" tools.
- **Screenshots:** returned as real `ImageContent` ([server.py#L18](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/server.py#L18), [operations/core.py](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/operations/core.py)).
- **Flags:** `--restricted` removes the Python, headless, FEM and file tools. `--only-text-feedback` turns off screenshots. `--freecadcmd` sets the headless binary ([server.py#L1098-L1109](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/server.py#L1098-L1109)).
- **Requirements:** the server needs Python ≥3.12 and `mcp[cli]>=1.28.1,<3` ([pyproject.toml](https://github.com/neka-nat/freecad-mcp/blob/main/pyproject.toml)). Its docs say not to install it into FreeCAD's bundled Python ([docs/installation.md](https://github.com/neka-nat/freecad-mcp/blob/main/docs/installation.md)).
- **Install:**
  1. Copy `addon/FreeCADMCP` into the Mod folder. The docs list `~/Library/Application Support/FreeCAD/v1-1/Mod/`; for you it is `v26-3/Mod/`.
  2. Select the "MCP Addon" workbench and click "Start RPC Server".
  3. Point Claude at `uvx freecad-mcp` ([README](https://github.com/neka-nat/freecad-mcp/blob/main/README.md)).
- **Caveats:**
  - Authentication between addon and server is off by default, so any local process can call `execute_code`.
  - Turning on remote access binds `0.0.0.0` without requiring a token (it only warns).
  - `execute_code_async` runs `exec` on a daemon thread ([rpc_server.py ~L489-L524](https://github.com/neka-nat/freecad-mcp/blob/main/addon/FreeCADMCP/rpc_server/rpc_server.py)). Given the 26.3 main-thread guards, any `FreeCADGui` call inside such a script should now raise. That is my inference from the source; I did not run it.
  - The GitHub issue search shows no issues mentioning 26.3 yet.

**spkane/freecad-addon-robust-mcp-server. Strongest IPC security, very large.**

- **Security:** the bridge refuses to bind anything except a loopback IP ([bridge server.py#L316-L336](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/freecad/RobustMCPBridge/freecad_mcp_bridge/server.py#L316-L336)). Every request needs an HMAC-SHA256 challenge/response, paired once with `freecad-mcp --pair-bridge` ([authentication.py](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/freecad/RobustMCPBridge/freecad_mcp_bridge/authentication.py), [credential_store.py](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/src/freecad_mcp/bridge/credential_store.py)).
- **GUI dispatch:** a `QTimer` on the main thread polls a queue every 50 ms ([bridge server.py#L1270-L1272](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/freecad/RobustMCPBridge/freecad_mcp_bridge/server.py#L1270-L1272)).
- **SDK:** it uses the official SDK v2 (`mcp>=2.3.0,<3`), and the PyPI package is `freecad-robust-mcp` ([pyproject.toml](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/pyproject.toml)).
- **Code execution:** the raw-Python tools are only registered when `allow_unsafe_code` is set; it defaults to `False` ([config.py#L129](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/src/freecad_mcp/config.py#L129)). The GUI bridge shows a review dialog for Python by default ([bridge server.py#L1406](https://github.com/spkane/freecad-addon-robust-mcp-server/blob/main/freecad/RobustMCPBridge/freecad_mcp_bridge/server.py#L1406)).
- **Caveats:**
  - The ~175 typed tools build Python strings and send them through the bridge's `execute` method anyway, so the "unsafe" flag is more about how much the model is allowed to ask for than a real sandbox.
  - Some config flags (`enable_sandbox`, `allow_network_access`) are defined but never used.
  - The FreeCAD wiki has a community page for it ([Robust MCP Bridge Workbench](https://wiki.freecad.org/Robust_MCP_Bridge_Workbench)).

**CREATeNG/freecad-mcp-bridge. Smallest trusted surface, but only raw Python.**

- **Architecture:** a dependency-free MCP-over-HTTP server inside FreeCAD on `127.0.0.1:39280/mcp`.
- **Auth:** a Bearer token is required on every request; it is stored hashed, and every request is refused until a token exists. TLS is forced on non-loopback addresses.
- **Approval and undo:** "Ask" is the default permission mode, which shows the agent's code in a dialog before running it ([constants.py](https://github.com/CREATeNG/freecad-mcp-bridge/blob/main/freecad/mcp_bridge/constants.py)). Each job becomes one undo step through `setActiveTransaction` ([executor.py](https://github.com/CREATeNG/freecad-mcp-bridge/blob/main/freecad/mcp_bridge/executor.py)).
- **Protocol:** it implements only protocol versions 2026-07-28 and 2025-11-25 ([mcp_protocol.py](https://github.com/CREATeNG/freecad-mcp-bridge/blob/main/freecad/mcp_bridge/mcp_protocol.py)), so older clients fail.
- **Limits:** there are no screenshot or typed tools; the model writes all FreeCAD Python itself.
- **Install:** the Addon Manager, then Preferences → "Generate new token" ([README](https://github.com/CREATeNG/freecad-mcp-bridge/blob/main/README.md)).

**ghbalf/freecad-ai.** Mainly a chat workbench that calls about 25 LLM providers directly. It also exposes about 70 tools over MCP. Several ideas in it are worth copying:

- per-call queued-signal execution ([executor_utils.py#L83](https://github.com/ghbalf/freecad-ai/blob/master/freecad_ai/tools/executor_utils.py#L83))
- a `with_undo` transaction wrapper
- a dry run of `execute_code` in a headless subprocess on a temporary copy of the document
- Host/Origin checks ([transport.py](https://github.com/ghbalf/freecad-ai/blob/master/freecad_ai/mcp/transport.py))

The README says it is untested on macOS, and HTTP auth is off by default.

**blwfish/freecad-mcp.** It is macOS-first and does the following:

- uses a 0600 Unix socket ([freecad_mcp_handler.py#L1015-L1018](https://github.com/blwfish/freecad-mcp/blob/main/AICopilot/freecad_mcp_handler.py))
- captures screenshots with `screencapture` and returns them as `ImageContent`
- runs lint and regression checks in headless FreeCAD on temporary copies

Its `execute_python` is ungated by design, and it checks `api.github.com` for updates once a day.

**bonninr/freecad_mcp.** Mentioned because it is often linked, but it is a stale prototype:

- Two `exec` tools, with no auth.
- The bridge reads the reply with a single `recv(4096)` ([freecad_bridge.py#L20](https://github.com/bonninr/freecad_mcp/blob/main/src/freecad_bridge.py#L20)), so large replies are truncated.
- Its `pyproject.toml` names the wrong package and an entry point that does not exist.

Avoid it.

### 3.4 Best starting point, and whether to build from scratch

- **To use AI with FreeCAD now:** start with **neka-nat/freecad-mcp**. Its dispatcher, transactions, validation and image results are the hard parts, and it already does them well. It is MIT-licensed, the most used, and actively maintained.
- **If the code-execution exposure worries you:** CREATeNG's bridge is the most conservative choice (token plus approve-before-run), at the cost of having no screenshots or typed tools.
- **Building from scratch** is worth it in two cases:
  - **You want to learn the stack.** The core is a few hundred lines.
  - **You want a narrow, auditable tool set** with real authentication on the IPC hop and behaviour you understand fully.

  A small bridge also cannot be broken by a large upstream refactor. The parts not to reinvent are a GUI dispatcher that cannot deadlock, transaction wrapping, and returning `ImageContent`. Copy the patterns from neka-nat and CREATeNG. This is my assessment.

## 4. Wiring it into agents

**Claude Code** ([MCP docs](https://code.claude.com/docs/en/mcp)):

- **Add a stdio server:** the syntax is `claude mcp add [options] <name> -- <command> [args...]`. Everything after `--` is passed to the server untouched. For neka-nat:

  ```bash
  claude mcp add --transport stdio freecad -- uvx freecad-mcp
  # with options for the server itself:
  claude mcp add --transport stdio freecad -- uvx freecad-mcp \
    --freecadcmd /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd
  ```

- **Scopes:** `--scope local` (the default, this project only, stored in `~/.claude.json`), `project` (shared through `.mcp.json` in the repo), or `user` (all your projects).
- **Environment variables:** `--env KEY=value`. Put another option between `--env` and the server name.
- **Add an HTTP server with a header** (for example CREATeNG's bridge): `claude mcp add --transport http freecad http://127.0.0.1:39280/mcp --header "Authorization: Bearer <token>"`. The token then sits in plain text in your Claude config.
- **Manage servers:** `claude mcp list`, `claude mcp get freecad`, `claude mcp remove freecad`, and `/mcp` inside a session.
- **Limits and images:** tool output above 10,000 tokens triggers a warning, and the default limit is 25,000 tokens (`MAX_MCP_OUTPUT_TOKENS`). Image results count against that limit. Claude sees PNG, JPEG, GIF or WebP results inline, possibly downscaled, and Claude Code also saves the original to the session's `tool-results` folder ([MCP docs, output limits and images](https://code.claude.com/docs/en/mcp)). Keep screenshots to around 1000 px.
- **Permissions:** you can force a prompt on the dangerous tool with an `ask` rule such as `mcp__freecad__execute_code`. `mcp__freecad__*` matches every tool from the server, and rules are evaluated deny, then ask, then allow ([permissions docs](https://code.claude.com/docs/en/permissions)).

**Claude Desktop on macOS:**

- **Config file:** `~/Library/Application Support/Claude/claude_desktop_config.json`, also reachable from Settings → Developer → "Edit Config". The format is `{"mcpServers": {"freecad": {"command": "...", "args": [...]}}}`.
- **Restart:** quit and restart the app fully after editing.
- **Logs:** `~/Library/Logs/Claude/mcp*.log` ([MCP docs: connect local servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers)).
- **Paths:** those docs ask for absolute paths. On this machine `uvx` comes from mise (`~/.local/share/mise/installs/uv/latest/uv-aarch64-apple-darwin/uvx`), so put the absolute path from `which uvx` in `command`. Apps launched from the Dock may not inherit your shell's PATH; that last point is my experience, not from the cited page.

## 5. How it would be useful, and where it is not

Realistic uses, ordered from most to least dependable:

1. **Inspecting and explaining a model.** Examples: list the tree, show which features are failing and why (`getStatusString`), report dimensions, bounding boxes, volumes and expressions. This is read-only, low risk, and high value on inherited files.
2. **Parameter edits through spreadsheets and expressions.** Examples: "make the wall 3 mm and the hole pattern 6×4". Bind dimensions to spreadsheet aliases and let the agent change only the sheet. I verified alias → `setExpression` → recompute headless on this Mac. This keeps the agent's changes inside the model's own design intent.
3. **Batch and repetitive work.** Examples: export every body to STEP/STL/3MF (all three exporters worked headless here), rename or relabel objects, apply materials, generate size variants by looping a parameter, save copies. This is where scripted agents beat clicking.
4. **Parametric part generation from text.** Simple prismatic parts (brackets, enclosures, spacers, plates with hole patterns) are realistic, especially with Part primitives and booleans with explicit placements, or a PartDesign sketch on an origin plane. Freeform or organic shapes are not.
5. **TechDraw.** The App-side API can write DXF (`TechDraw.writeDXFPage`) and SVG fragments ([TechDraw API](https://wiki.freecad.org/TechDraw_API)). PDF and SVG page export lives in `TechDrawGui` (`exportPageAsPdf`, `exportPageAsSvg`) ([TechDrawGui API](https://wiki.freecad.org/TechDrawGui_API)), so it needs the GUI. My headless TechDraw test on this machine did not complete, because the sandbox blocked FreeCAD's cache folder, which templates need. See the open questions.
6. **FEM with CalculiX and Gmsh.** The bundle includes `ccx` (CalculiX 2.23) and `gmsh` (4.15.2) (checked locally). An analysis can be set up entirely from Python ([FEM Tutorial Python](https://wiki.freecad.org/FEM_Tutorial_Python)), and neka-nat ships a `run_fem_analysis` tool. 26.3 made a refactored CalculiX solver the default, so older tutorials may be slightly out of date ([release notes, FEM](https://wiki.freecad.org/Release_notes_26.3)). Treat any agent-built FEM result as a draft for an engineer to check.

**Limits to be honest about:**

- **Spatial reasoning.** This is my assessment, not from a cited source. LLMs are good at writing FreeCAD Python and at arithmetic on dimensions, but they often get orientation, placement, face selection and "which side is up" wrong. Every geometric change needs a check the model can read.
- **The topological naming problem.** FreeCAD's wiki explains that faces and edges can be renamed after an upstream change, which breaks features attached to them ([Topological naming problem](https://wiki.freecad.org/Topological_naming_problem)). 1.0 shipped a new naming algorithm, but the release notes say *"The TNP problem is not completely solved and further improvements will follow"* ([Release notes 1.0](https://wiki.freecad.org/Release_notes_1.0)). The wiki adds that the algorithm "will be applied to more parts of FreeCAD" over time. Its advice is to attach sketches to the body's origin planes or datum planes, not to faces. That advice suits agents even better than humans: tell the agent never to reference `Face13`-style names when a datum plane would do. The 26.3 GitHub release says addons can now use the toponaming API, but I found no matching detail in the wiki release notes.
- **Not everything that works in the GUI works from Python.** For example, [issue #33599](https://github.com/FreeCAD/FreeCAD/issues/33599) reports that several CAM dress-ups "work in GUI but not in Python console or via Python/MCP".
- **A verification loop is required, not optional.** After every change:
  - run `doc.recompute()`
  - collect every object where `isValid()` is False, with its `getStatusString()`
  - for solids, check `Shape.isValid()`, `BoundBox` and `Volume` against what was asked
  - take a screenshot from one or two standard views (`viewIsometric`, `viewFront`)

  26.3 also adds a Mass Properties tool for volume, mass, centre of gravity and inertia ([release](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3)). Feeding these numbers back lets the model catch its own mistakes. theosib's `tracked_recompute` diffs every object's validity before and after a recompute, which is a good pattern ([recompute.py](https://github.com/theosib/FreeCAD-MCP-Server/blob/main/freecad_addon/handlers/recompute.py)).

## 6. Security

**The risk.** A tool that runs arbitrary Python inside FreeCAD gives whoever can call it full code execution as your macOS user: files, keychain prompts, network, everything. FreeCAD's Python is not sandboxed. CREATeNG's README says its first start asks you to accept that the connected agent "can run code with your full permissions" ([README](https://github.com/CREATeNG/freecad-mcp-bridge/blob/main/README.md)). There are two ways in:

- **The model.** It can be steered by prompt injection, for example from text inside a file it opens or a web page it read. Claude Code warns that servers that pull in external content create prompt-injection risk ([MCP docs](https://code.claude.com/docs/en/mcp)).
- **Any other local process.** It can reach an unauthenticated localhost RPC port directly, without going through Claude at all. Most of the bridges in section 3 are like this: bonninr, contextform, theosib, sandraschi's bridge, neka-nat by default, and ghbalf's HTTP mode by default. So is FreeCAD's own `Web.startServer`. Bridges that lack Host/Origin checks may also be reachable from a web page through DNS rebinding, which is why the MCP spec makes Origin validation a MUST for HTTP servers ([Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)).

**What the spec asks for.**

- Clients SHOULD keep "a human in the loop with the ability to deny tool invocations" and show confirmation prompts.
- Servers MUST validate tool inputs and implement access controls ([tools spec, Security](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)).
- HTTP servers SHOULD bind to 127.0.0.1 and authenticate ([Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)).

**Mitigations, roughly in order of value:**

1. **Narrow typed tools for common actions.** Examples: set a spreadsheet cell, export to a fixed folder, take a screenshot. Keep raw Python as a separate tool that is clearly marked as dangerous. Examples in the wild: neka-nat's `--restricted`, and spkane's `allow_unsafe_code=False` default.
2. **Confirmation on the exec tool.** Add a Claude Code `ask` rule for `mcp__freecad__execute_code` (or your equivalent) so every call prompts, even in permissive modes. A FreeCAD-side review dialog adds a second gate; CREATeNG's "Ask" mode and spkane's `ReviewPython` work this way.
3. **Lock down the IPC hop.**
   - Bind 127.0.0.1 only, and refuse other addresses in code (spkane).
   - Require a token or HMAC (CREATeNG, spkane), or use a Unix socket with mode 0600 (blwfish).
   - Reject requests that carry an `Origin` header, and check `Host` (neka-nat, CREATeNG, ghbalf).
4. **Prefer stdio for the MCP side.** Then the only listener is the addon's loopback socket, and the MCP server is not on the network at all.
5. **Make damage undoable.** Use one transaction per tool call, auto-save or `saveCopy` before risky operations ([Document.pyi `saveCopy`](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/App/Document.pyi#L97-L100)), and limit export and import paths to a project folder.
6. **Start the server explicitly.** Don't auto-start the RPC server on FreeCAD launch; most projects ship auto-start off. Stop it when you are not using it.

## 7. Recommendation for this setup

**The path:** a two-process design (architecture B). A small addon in the running FreeCAD 26.3 GUI talks to a stdio MCP server built on the official Python SDK v2, in its own uv-managed environment. Spend the first half hour running **neka-nat/freecad-mcp** as-is. It has the same architecture, so it shows you what works on 26.3 and what agents actually use. Then decide:

- **If neka-nat does what you need,** keep it. Run it with an `ask` rule on its exec tools and with its token enabled. You are done.
- **If you want your own,** build the thin version below in this repo and borrow neka-nat's dispatcher and transaction patterns.

**A minimal tool set for a first version:**

1. `list_objects(doc?)` (read-only). For each object: name, label, type, `isValid`, `getStatusString`, `BoundBox`, and `Volume` for solids.
2. `get_object(name)` (read-only). Properties and expressions (`ExpressionEngine`) for one object.
3. `set_parameters(sheet, {alias: value})`. A typed, safe edit: spreadsheet cells, then recompute, then report invalid objects.
4. `run_python(code, label)`. Runs on the GUI thread inside one transaction labelled `label`, aborts on an exception, then recomputes. It returns captured stdout, the objects that changed and any invalid objects. This is the general-purpose tool, and the one to put behind a Claude Code `ask` rule.
5. `screenshot(view="iso"|"front"|"top"|..., width=1000, height=750)`. Uses `ActiveView.saveImage` to a temp PNG and returns it as `Image` / `ImageContent`.
6. `export(objects, format)`. STEP, STL or 3MF, written only into a fixed export folder.

Skip resources, prompts, typed "make box" tools, HTTP transport and headless mode until you miss them. `run_python` covers the long tail, and the verification data in tools 1, 3 and 4 is what makes it reliable.

**Implementation notes that follow from the sources:**

- **Addon side:**
  - Use `xmlrpc.server` or a line-delimited JSON socket from the standard library, bound to `127.0.0.1`, plus a random token stored in a 0600 file.
  - Request threads put work on a `queue.Queue` and wait. The main thread runs it through a queued PySide6 signal, or a `QTimer` created on the main thread.
  - On 26.3, never call `FreeCADGui` from the request thread (section 0).
- **MCP side:**
  - Use `from mcp.server import MCPServer` with SDK v2. `mcp.run()` defaults to stdio.
  - Never print to stdout.
  - Return `isError` results with FreeCAD's error text so the model can correct itself.

**macOS install notes for this machine:**

- **Addon folder:** `~/Library/Application Support/FreeCAD/v26-3/Mod/<YourAddon>/`, with `InitGui.py` at its top level. It is versioned; it does not exist yet, so create it. Guides that say `v1-1` or `~/Library/Preferences/FreeCAD/Mod` are out of date for 26.3. theosib's README reports that FreeCAD doesn't reliably follow symlinks on macOS, so copy the folder or use a tiny loader file ([README](https://github.com/theosib/FreeCAD-MCP-Server/blob/main/README.md)).
- **Don't install `mcp` into FreeCAD's bundled Python** (signed bundle, and the package is not on the allowed list). Keep the MCP server in its own environment. `uv` 0.13.1 and Python 3.14.8 are already installed here, and neka-nat needs ≥3.12 while SDK v2 needs ≥3.11.
- **Use absolute paths** in Claude Desktop config: `which uvx` gives the mise path. Claude Code inherits your shell, so `uvx` alone works there.
- **`freecadcmd` is not on PATH.** It lives at `/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd`. neka-nat's headless auto-detection only checks PATH and Flatpak, so pass `--freecadcmd` ([headless.py](https://github.com/neka-nat/freecad-mcp/blob/main/src/freecad_mcp/headless.py)).
- **Keep the FreeCAD window visible** while the agent takes screenshots. neka-nat documents blank captures on macOS when the window is covered or minimised.
- **Fresh configuration:** the 26.3 release text recommends starting with a fresh configuration because some defaults changed ([release](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3)). That includes async recompute being on by default (section 0).

## Open questions / unverified

- **Headless TechDraw** page creation and DXF export are not verified on this machine. The test failed because the sandbox prevented FreeCAD from creating its document cache folder, which template copying needs. It should be re-run outside the sandbox.
- **`execute_code_async` on 26.3:** I did not run neka-nat (or any other project) against FreeCAD 26.3. The prediction that its worker-thread tool hits the new `FreeCADGui` main-thread guard is inferred from source.
- **Async recompute interactions:** whether the background recompute affects scripts that call GUI commands (`FreeCADGui.runCommand("Std_Recompute")`) and then read results immediately. The command path queues work and reports back on the UI thread ([CommandDoc.cpp#L1898-L1915](https://github.com/FreeCAD/FreeCAD/blob/26.3/src/Gui/CommandDoc.cpp#L1898-L1915)). Calling `doc.recompute()` directly avoids the question.
- **The release text's claims** "recomputes run in the background" and "Addons can use the toponaming API" come from the GitHub release highlights. The wiki release notes list fine-grained recompute as experimental and do not mention a toponaming API for addons. The source defaults (`EnableAsyncRecompute=true`, `FineGrainedRecompute=true`) are confirmed; the toponaming addon API is not.
- **Claude Code and the new protocol:** whether Claude Code and Claude Desktop already speak MCP 2026-07-28 or still use the 2025-11-25 handshake. SDK v2 servers handle both, so this only matters for hand-rolled servers such as CREATeNG's (it accepts both) or for older v1-SDK servers.
- **Large tool counts:** subagents counted tools in some repos (spkane ~175, ghbalf ~70, sandraschi ~60+). These are approximate.
- **The "Spatial reasoning" limit** is my assessment, not from a primary source.

## Sources

**FreeCAD (official)**
- Release FreeCAD 26.3 (GitHub): https://github.com/FreeCAD/FreeCAD/releases/tag/26.3
- 26.3 tag commit: https://github.com/FreeCAD/FreeCAD/commit/bdfd04f951df2520c80ef7229a83e37b1d89d4a2
- FEP-0003 release schedule and CalVer: https://github.com/FreeCAD/FreeCAD-Enhancement-Proposals/blob/master/FEPs/FEP-0003-release-schedule/README.md
- Release notes 26.3: https://wiki.freecad.org/Release_notes_26.3
- Release notes 1.0: https://wiki.freecad.org/Release_notes_1.0
- Headless FreeCAD: https://wiki.freecad.org/Headless_FreeCAD
- Embedding FreeCAD: https://wiki.freecad.org/Embedding_FreeCAD
- Std ViewScreenShot: https://wiki.freecad.org/Std_ViewScreenShot
- Topological naming problem: https://wiki.freecad.org/Topological_naming_problem
- TechDraw API: https://wiki.freecad.org/TechDraw_API and TechDrawGui API: https://wiki.freecad.org/TechDrawGui_API
- FEM Tutorial Python: https://wiki.freecad.org/FEM_Tutorial_Python
- Macro Server: https://wiki.freecad.org/Macro_Server
- Robust MCP Bridge Workbench (community wiki page): https://wiki.freecad.org/Robust_MCP_Bridge_Workbench
- Source at tag 26.3:
  - `src/App/Document.pyi`, `src/App/DocumentObject.pyi`, `src/App/DocumentPyImp.cpp`, `src/App/Application.cpp`
  - `src/Gui/Application.cpp`, `src/Gui/ApplicationPy.cpp`, `src/Gui/CommandDoc.cpp`, `src/Gui/View3DPy.cpp`
  - `src/Mod/Web/App/AppWeb.cpp`, `src/Mod/Web/App/Server.cpp`
  - All under https://github.com/FreeCAD/FreeCAD/tree/26.3/src
- Commit "Gui: Guard Python GUI entry points on main thread": https://github.com/FreeCAD/FreeCAD/commit/2489d0c0abb078e7d72100eb0b32fa8c90e47b74
- PR #21292 async recompute: https://github.com/FreeCAD/FreeCAD/pull/21292 ; PR #25603 fine-grained recompute: https://github.com/FreeCAD/FreeCAD/pull/25603
- Issues #34678 (native MCP, not planned), #33599 (CAM via Python/MCP), #32671: https://github.com/FreeCAD/FreeCAD/issues/34678 , https://github.com/FreeCAD/FreeCAD/issues/33599 , https://github.com/FreeCAD/FreeCAD/issues/32671
- Addon index and allowed Python packages: https://github.com/FreeCAD/Addons/blob/main/Data/Index.json , https://github.com/FreeCAD/Addons/blob/main/Data/Python/3.13/Allowed-Packages

**Qt (official)**
- Threads and QObjects: https://doc.qt.io/qt-6/threads-qobject.html
- QTimer: https://doc.qt.io/qt-6/qtimer.html

**MCP (official)**
- Spec 2026-07-28: https://modelcontextprotocol.io/specification/2026-07-28 (changelog, versioning, server overview, tools, stdio, Streamable HTTP pages). Source: https://github.com/modelcontextprotocol/modelcontextprotocol/tree/main/docs/specification/2026-07-28
- Connect local servers (Claude Desktop config and logs): https://modelcontextprotocol.io/docs/develop/connect-local-servers
- Python SDK: https://github.com/modelcontextprotocol/python-sdk (README, pyproject.toml, releases, docs/migration.md, docs/protocol-versions.md, docs/run/index.md, docs/run/legacy-clients.md, docs/servers/media.md, src/mcp/server/fastmcp.py, src/mcp/server/runner.py)

**Claude Code (official)**
- MCP: https://code.claude.com/docs/en/mcp
- Permissions: https://code.claude.com/docs/en/permissions

**Third-party FreeCAD MCP projects (source read)**
- https://github.com/neka-nat/freecad-mcp
- https://github.com/spkane/freecad-addon-robust-mcp-server
- https://github.com/CREATeNG/freecad-mcp-bridge
- https://github.com/ghbalf/freecad-ai
- https://github.com/blwfish/freecad-mcp
- https://github.com/bonninr/freecad_mcp
- https://github.com/contextform/freecad-mcp
- https://github.com/theosib/FreeCAD-MCP-Server
- https://github.com/sandraschi/freecad-mcp

**Local checks on this machine (2026-12-15)**
- `FreeCAD.Version()`, `getUserAppDataDir()`, `getUserConfigDir()`, bundled `pip list`, `codesign -dv`, `ccx -v`, `gmsh --version`, `which uv uvx`.
- A headless `freecadcmd` script covering transactions, recompute, `isValid`, `BoundBox`, spreadsheet expressions, and STEP/STL/3MF export. All passed.
- A headless TechDraw test, blocked by the sandbox.
