"""End-to-end check: headless freecadcmd bridge + server.py over stdio. Run: uv run python tests/e2e.py"""

import asyncio
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FREECADCMD = "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd"
HOME = Path(tempfile.mkdtemp(prefix="freecad-mcp-e2e-")) / "home"
CONN = HOME / "connection.json"


def start_bridge():
    env = {**os.environ, "FREECAD_MCP_HOME": str(HOME)}
    boot = (
        f"import sys; sys.path.insert(0, {str(REPO / 'addon' / 'FreecadMCP')!r}); "
        "import freecad_mcp_bridge as b; b.serve_headless()"
    )
    log = open(HOME.parent / "freecadcmd.log", "w")
    proc = subprocess.Popen([FREECADCMD, "-c", boot], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    log.close()  # the child keeps its own handle
    for _ in range(600):
        if CONN.exists():
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    proc.kill()
    raise SystemExit(f"bridge did not start, see {HOME.parent / 'freecadcmd.log'}")


def raw(line: bytes):
    port = json.loads(CONN.read_text())["port"]
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(line)
        return json.loads(s.makefile("rb").readline())


def check_raw():
    assert stat.S_IMODE(CONN.stat().st_mode) == 0o600, "connection.json mode"
    assert stat.S_IMODE(HOME.stat().st_mode) == 0o700, "home folder mode"
    unauthorized = {"ok": False, "error": "unauthorized"}
    bad = json.dumps({"token": "wrong", "method": "list_objects", "params": {}}).encode() + b"\n"
    assert raw(bad) == unauthorized, "wrong token"
    assert raw(b"this is not json\n") == unauthorized, "non-JSON line"
    token = json.loads(CONN.read_text())["token"]
    r = raw(json.dumps({"token": token, "method": "nope", "params": {}}).encode() + b"\n")
    assert r == {"ok": False, "error": "unknown method nope"}, r
    r = raw(json.dumps({"token": token, "method": "list_objects", "params": []}).encode() + b"\n")
    assert r == {"ok": False, "error": "bad request"}, r
    r = raw(json.dumps({"token": token, "method": "run_python", "params": {"code": "raise SystemExit(3)"}}).encode() + b"\n")
    assert r["ok"] is False, r
    r = raw(json.dumps({"token": token, "method": "list_objects", "params": {}}).encode() + b"\n")
    assert r["ok"] is True, "bridge must survive SystemExit"
    print("raw socket checks ok")


def text(result):
    return "".join(c.text for c in result.content if getattr(c, "type", "") == "text")


def ok(result):
    assert not result.is_error, text(result)
    return json.loads(text(result))


def x_length(objects, name="Box"):
    box = next(o for o in objects["objects"] if o["name"] == name)
    return box["bbox"][3] - box["bbox"][0]


BUILD = """
doc = App.newDocument("T")
box = doc.addObject("Part::Box", "Box")
sheet = doc.addObject("Spreadsheet::Sheet", "Params")
sheet.set("A1", "10")
sheet.setAlias("A1", "width")
doc.recompute()
box.setExpression("Length", "Params.width")
doc.recompute()
print("built")
"""


async def check_mcp(proc):
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(
        command=sys.executable, args=[str(REPO / "server.py")], env={**os.environ, "FREECAD_MCP_HOME": str(HOME)}
    )
    async with Client(params) as c:
        names = sorted(t.name for t in (await c.list_tools()).tools)
        assert names == ["export", "get_object", "list_objects", "run_python", "screenshot", "set_parameters"], names

        r = ok(await c.call_tool("run_python", {"code": BUILD, "label": "build"}))
        assert "built" in r["stdout"], r
        assert {"T.Box", "T.Params"} <= set(r["added"]), r
        assert r["invalid"] == [], r

        objs = ok(await c.call_tool("list_objects", {}))
        box = next(o for o in objs["objects"] if o["name"] == "Box")
        assert box["valid"] is True and x_length(objs) == 10, box

        o = ok(await c.call_tool("get_object", {"name": "Box"}))
        assert ["Length", "Params.width"] in o["expressions"], o["expressions"]

        r = ok(await c.call_tool("set_parameters", {"sheet": "Params", "values": {"width": 25}}))
        assert r["invalid"] == [], r
        assert x_length(ok(await c.call_tool("list_objects", {}))) == 25
        r = await c.call_tool("set_parameters", {"sheet": "Params", "values": {"nope": 1}})
        assert r.is_error, text(r)
        assert x_length(ok(await c.call_tool("list_objects", {}))) == 25

        bad = 'App.ActiveDocument.addObject("Part::Box", "Extra"); raise ValueError("boom")'
        r = await c.call_tool("run_python", {"code": bad})
        assert r.is_error and "boom" in text(r), text(r)
        objs = ok(await c.call_tool("list_objects", {}))
        assert all(o["name"] != "Extra" for o in objs["objects"]), objs

        exports = (HOME / "exports").resolve()
        for fmt in ("step", "stl", "3mf"):
            r = ok(await c.call_tool("export", {"objects": ["Box"], "format": fmt}))
            path = Path(r["path"]).resolve()
            assert path.parent == exports and path.suffix == "." + fmt, r
            assert path.stat().st_size > 0 and r["bytes"] > 0, r
        again = ok(await c.call_tool("export", {"objects": ["Box"], "format": "stl"}))
        assert len(list(exports.glob("*.stl"))) == 2, "second stl export overwrote the first"

        r = ok(await c.call_tool("run_python", {"code": 'App.ActiveDocument.removeObject("Box")'}))
        assert r["removed"] == ["T.Box"], r

        r = await c.call_tool("screenshot", {})
        assert r.is_error and "GUI" in text(r), text(r)

        proc.kill()
        proc.wait()
        r = await c.call_tool("list_objects", {})
        assert r.is_error and "not running" in text(r), text(r)
    print("mcp checks ok")


def main():
    proc = start_bridge()
    try:
        check_raw()
        asyncio.run(check_mcp(proc))
    finally:
        proc.kill()
        proc.wait()
    shutil.rmtree(HOME.parent)  # only after a pass; a failure keeps the log
    print("e2e ok")


if __name__ == "__main__":
    main()
