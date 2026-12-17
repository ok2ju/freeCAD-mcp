"""FreecadMCP bridge: a token-guarded JSON-lines socket on 127.0.0.1 that runs jobs on FreeCAD's main thread.

Protocol: one request line {"token", "method", "params"} per connection, one reply line
{"ok": true, "result": ...} or {"ok": false, "error": str}.
Request threads never touch FreeCAD. They queue a job and wait. The main thread runs it,
from a QTimer in the GUI (drain) or from serve_headless() in freecadcmd (tests only).
"""

import base64
import contextlib
import datetime
import hmac
import io
import json
import os
import queue
import secrets
import socketserver
import tempfile
import threading
import traceback

import FreeCAD as App

HOME = os.environ.get("FREECAD_MCP_HOME") or os.path.expanduser("~/.freecad-mcp")
MAX_REQUEST = 1_000_000
WAIT_SECONDS = 300
MAX_TEXT = 20_000
VIEWS = {
    "iso": "viewIsometric", "front": "viewFront", "top": "viewTop", "right": "viewRight",
    "rear": "viewRear", "left": "viewLeft", "bottom": "viewBottom",
}
EXPORT_EXT = {"step": "step", "stl": "stl", "3mf": "3mf"}

TOKEN = secrets.token_urlsafe(32)
jobs = queue.Queue()
_busy = False
_current = None
_server = None


class Job:
    def __init__(self, method, params):
        self.method = method
        self.params = params
        self.reply = None
        self.cancelled = False
        self.done = threading.Event()


# ---------- helpers ----------

def _cut(text):
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + f"\n... [cut, {len(text)} chars total]"


def _doc():
    doc = App.ActiveDocument
    if doc is None:
        raise RuntimeError("no active document")
    return doc


def _entry(obj):
    e = {"name": obj.Name, "label": obj.Label, "type": obj.TypeId, "valid": obj.isValid(), "status": list(obj.State)}
    shape = getattr(obj, "Shape", None)
    if shape is not None and hasattr(shape, "isNull") and not shape.isNull():
        b = shape.BoundBox
        e["bbox"] = [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]
        e["volume"] = shape.Volume
    return e


def _invalid(doc):
    return [_entry(o) for o in doc.Objects if not o.isValid()] if doc else []


def _all_names():
    return {f"{d.Name}.{o.Name}" for d in App.listDocuments().values() for o in d.Objects}


def _json_value(v):
    if isinstance(v, (bool, int, float)) or v is None:
        return v
    return str(v)


# ---------- handlers (main thread only) ----------

def list_objects():
    doc = App.ActiveDocument
    if doc is None:
        return {"document": None, "objects": []}
    return {"document": doc.Name, "objects": [_entry(o) for o in doc.Objects]}


def get_object(name):
    obj = _doc().getObject(name)
    if obj is None:
        raise ValueError(f"no object named {name}")
    props = {}
    for p in obj.PropertiesList:
        try:
            props[p] = _json_value(obj.getPropertyByName(p))
        except Exception as exc:
            props[p] = f"<unreadable: {exc}>"
    e = _entry(obj)
    e["properties"] = props
    e["expressions"] = [list(x) for x in obj.ExpressionEngine]
    return e


def set_parameters(sheet, values):
    doc = _doc()
    s = doc.getObject(sheet)
    if s is None or s.TypeId != "Spreadsheet::Sheet":
        raise ValueError(f"no spreadsheet named {sheet}")
    missing = [a for a in values if s.getCellFromAlias(a) is None]
    if missing:
        raise ValueError(f"unknown aliases in {sheet}: {', '.join(missing)}; nothing changed")
    App.setActiveTransaction("MCP set_parameters")
    try:
        for alias, value in values.items():
            s.set(alias, str(value))
        doc.recompute()
    except Exception:
        App.closeActiveTransaction(True)
        raise
    App.closeActiveTransaction()
    return {"invalid": _invalid(doc)}


def _confirm(label, code):
    import FreeCADGui
    from PySide import QtCore, QtWidgets

    dlg = QtWidgets.QDialog(FreeCADGui.getMainWindow())
    dlg.setWindowTitle("Claude wants to run Python")
    layout = QtWidgets.QVBoxLayout(dlg)
    title = QtWidgets.QLabel(label)
    title.setTextFormat(QtCore.Qt.PlainText)  # the label comes from the model; never render it as HTML
    layout.addWidget(title)
    text = QtWidgets.QPlainTextEdit(code)
    text.setReadOnly(True)
    text.setMinimumSize(640, 360)
    layout.addWidget(text)
    buttons = QtWidgets.QDialogButtonBox()
    run = buttons.addButton("Run", QtWidgets.QDialogButtonBox.AcceptRole)
    cancel = buttons.addButton(QtWidgets.QDialogButtonBox.Cancel)
    run.setAutoDefault(False)
    run.setDefault(False)
    cancel.setDefault(True)
    cancel.setFocus()
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout.addWidget(buttons)
    dlg.raise_()
    dlg.activateWindow()
    return dlg.exec() == 1  # QDialog.Accepted


def run_python(code, label="MCP run_python"):
    if App.GuiUp and not _confirm(label, code):
        raise RuntimeError("declined in FreeCAD")
    if _current is not None and _current.cancelled:
        raise RuntimeError("request timed out while the dialog was open; nothing ran")
    ns = {"App": App, "FreeCAD": App, "__name__": "__freecad_mcp__"}
    if App.GuiUp:
        import FreeCADGui

        ns["Gui"] = FreeCADGui
    before = _all_names()
    out = io.StringIO()
    App.setActiveTransaction(label)
    try:
        with contextlib.redirect_stdout(out):
            exec(compile(code, "<run_python>", "exec"), ns)
    except BaseException:  # also SystemExit from sys.exit() in model code
        App.closeActiveTransaction(True)
        raise RuntimeError(_cut(traceback.format_exc() + "\nstdout:\n" + out.getvalue()))
    App.closeActiveTransaction()
    after = _all_names()
    return {
        "stdout": _cut(out.getvalue()),
        "added": sorted(after - before),
        "removed": sorted(before - after),
        "invalid": _invalid(App.ActiveDocument),
    }


def screenshot(view="iso", width=1000, height=750):
    if view != "current" and view not in VIEWS:
        raise ValueError(f"view must be one of: current, {', '.join(VIEWS)}")
    if not App.GuiUp:
        raise RuntimeError("screenshot needs the FreeCAD GUI")
    import FreeCADGui as Gui

    gdoc = Gui.ActiveDocument
    if gdoc is None:
        raise RuntimeError("no active document")
    w = max(100, min(2000, int(width)))
    h = max(100, min(2000, int(height)))
    v = gdoc.ActiveView
    if view != "current":
        getattr(v, VIEWS[view])()
        v.fitAll()
    Gui.updateGui()
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        v.saveImage(tmp, w, h, "White")
        with open(tmp, "rb") as f:
            return {"png_base64": base64.b64encode(f.read()).decode()}
    finally:
        os.unlink(tmp)


def export(objects, format):
    if format not in EXPORT_EXT:
        raise ValueError(f"format must be one of: {', '.join(EXPORT_EXT)}")
    doc = _doc()
    objs = []
    for name in objects:
        o = doc.getObject(name)
        if o is None:
            raise ValueError(f"no object named {name}")
        objs.append(o)
    if not objs:
        raise ValueError("objects is empty")
    folder = os.path.join(HOME, "exports")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(folder, f"{doc.Name}-{stamp}")
    path, n = f"{base}.{EXPORT_EXT[format]}", 1
    while os.path.exists(path):  # same doc and format twice in one second
        n += 1
        path = f"{base}-{n}.{EXPORT_EXT[format]}"
    if format == "step":
        import Part

        Part.export(objs, path)
    else:
        import Mesh

        Mesh.export(objs, path)
    if not os.path.exists(path):
        raise RuntimeError(f"export wrote no file at {path}")
    return {"path": path, "bytes": os.path.getsize(path)}


HANDLERS = {f.__name__: f for f in (list_objects, get_object, set_parameters, run_python, screenshot, export)}


# ---------- main-thread job runner ----------

def _run(job):
    global _current
    if job.cancelled:
        return
    _current = job
    try:
        fn = HANDLERS.get(job.method)
        if fn is None:
            raise ValueError(f"unknown method {job.method}")
        job.reply = {"ok": True, "result": fn(**job.params)}
    except BaseException as exc:  # SystemExit must not kill the loop or leave reply unset
        job.reply = {"ok": False, "error": str(exc) or type(exc).__name__}
    finally:
        _current = None
        job.done.set()


def drain():
    """Run queued jobs. A QTimer calls this on the GUI main thread."""
    global _busy
    if _busy:  # the confirm dialog spins its own event loop, and the timer fires inside it
        return
    _busy = True
    try:
        while True:
            try:
                job = jobs.get_nowait()
            except queue.Empty:
                return
            _run(job)
    finally:
        _busy = False


def serve_headless():
    """Test-only loop for freecadcmd. It has no confirm dialog."""
    start()
    while True:
        _run(jobs.get())


# ---------- socket side (request threads, never touch FreeCAD) ----------

class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        reply = self._reply(self.rfile.readline(MAX_REQUEST))
        self.wfile.write((json.dumps(reply, default=str) + "\n").encode())

    def _reply(self, line):
        try:
            req = json.loads(line)
            token = req["token"]
            ok = isinstance(token, str) and hmac.compare_digest(token.encode(), TOKEN.encode())
        except Exception:
            ok = False
        if not ok:
            return {"ok": False, "error": "unauthorized"}
        params = req.get("params", {})
        if not isinstance(req.get("method"), str) or not isinstance(params, dict):
            return {"ok": False, "error": "bad request"}
        job = Job(req["method"], params)
        jobs.put(job)
        if not job.done.wait(WAIT_SECONDS):
            # ponytail: a job already running keeps running after this timeout and may still change the document.
            # Add a cooperative cancel check if long scripts become common.
            job.cancelled = True
            return {"ok": False, "error": f"timed out after {WAIT_SECONDS} s"}
        return job.reply


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _write_connection(port):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    os.chmod(HOME, 0o700)
    path = os.path.join(HOME, "connection.json")
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump({"port": port, "token": TOKEN}, f)
    os.replace(tmp, path)


def start():
    """Bind 127.0.0.1 on a free port, write connection.json, serve in a daemon thread. Returns the port."""
    global _server
    if _server is not None:
        return _server.server_address[1]
    _server = _Server(("127.0.0.1", 0), _Handler)
    port = _server.server_address[1]
    _write_connection(port)
    threading.Thread(target=_server.serve_forever, name="FreecadMCP", daemon=True).start()
    App.Console.PrintMessage(f"FreecadMCP bridge listening on 127.0.0.1:{port}\n")
    return port
