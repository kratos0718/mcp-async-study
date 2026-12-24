import tempfile
import textwrap
from pathlib import Path
from study import Repo, awaits, def_blocks_too
d = Path(tempfile.mkdtemp())
(d/"pkg").mkdir(); (d/"pkg/__init__.py").write_text("")
(d/"pkg/api.py").write_text("import requests\ndef get():\n    return requests.get('x')\nclass C:\n    def __init__(self):\n        self.s = requests.Session()\n    def f(self):\n        return self.s.get('x')\nclient = C()\n")
(d/"pkg/server.py").write_text(textwrap.dedent('''
import asyncio, time, httpx
from mcp.server.fastmcp import FastMCP
from .api import get, C, client
from . import api
mcp = FastMCP("x")
c = C()
@mcp.tool()
async def direct(): time.sleep(1)
@mcp.tool()
async def helper(): return get()
@mcp.tool()
async def module(): return api.get()
@mcp.tool()
async def method(): return c.f()
@mcp.tool()
async def imported_obj(): return client.f()
@mcp.tool()
async def deep(): return await mid()
async def mid(): return get()
@mcp.tool
async def ok_thread(): return await asyncio.to_thread(get)
@mcp.tool()
async def ok_lambda(): return await asyncio.to_thread(lambda: get())
@mcp.tool()
async def ok_nested():
    def run(): return get()
    return await asyncio.to_thread(run)
@mcp.tool()
async def ok_async():
    async with httpx.AsyncClient() as h: return await h.get("x")
@mcp.tool()
def plain(): return get()
def nottool(): return get()
'''))
got = {n.name: (type(n).__name__ == "AsyncFunctionDef", bool(r.reach(f, n))) for r in [Repo(d)] for f, n, *_ in r.handlers()}
want = {k: (True, True) for k in "direct helper module method imported_obj deep".split()} | {k: (True, False) for k in "ok_thread ok_lambda ok_nested ok_async".split()} | {"plain": (False, True)}
never = {n.name for r in [Repo(d)] for f, n, *_ in r.handlers() if not awaits(n)}

def test_reaches_blocking_calls():
    assert got == want

def test_never_awaits():
    assert never == {"direct", "helper", "module", "method", "imported_obj", "plain"}

def test_old_versions():
    assert def_blocks_too({"framework": ["mcp1"], "lock": {}})
    assert def_blocks_too({"framework": ["fastmcp"], "lock": {"fastmcp": ["2.14.7"]}})
    assert not def_blocks_too({"framework": ["fastmcp"], "lock": {"fastmcp": ["4.2.11"], "mcp": ["1.30.0"]}})
    assert not def_blocks_too({"framework": ["mcp2"], "lock": {}})
