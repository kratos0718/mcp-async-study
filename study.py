"""Find MCP tools that can freeze their server.

    mcp-freeze-check [path]     check one project (default: this folder)
    python study.py --all       repeat the study (see README)

For every tool: does it ever await anything, and can it reach a call that blocks its thread?

Follows direct calls to helpers in the same repo (functions, self.methods, methods of
objects built in the file). A function that is only passed somewhere, for example to
asyncio.to_thread, is not a call, so it is not followed. What can't be resolved is
skipped, so the counts are a lower bound.
"""
import ast
import json
import os
import re
import subprocess
import sys
import warnings
from pathlib import Path

from codehound.checks.blocking_async import _BLOCKING_CALLS
from codehound.core import build_parents, is_awaited, iter_python_files
from codehound.sync_clients import SyncClients, _FUNCTION_NODES
warnings.filterwarnings("ignore")
FN = (ast.FunctionDef, ast.AsyncFunctionDef)
MAX_DEPTH = 6

class File:
    def __init__(s, path, rel):
        s.rel = rel
        s.tree = ast.parse(Path(path).read_text(encoding="utf-8", errors="replace"))
        s.parents = build_parents(s.tree)
        s.clients = SyncClients(s.tree, s.parents)
        s.funcs = {n.name: n for n in s.tree.body if isinstance(n, FN)}
        s.classes = {n.name: n for n in s.tree.body if isinstance(n, ast.ClassDef)}
        s.mod = rel[:-3].replace("/__init__", "").replace("/", ".")
        s.pkg = s.mod if rel.endswith("__init__.py") else s.mod.rpartition(".")[0]

class Repo:
    def __init__(s, root):
        s.root, s.files, s.bad = root, {}, 0
        for p in iter_python_files(str(root)):
            rel = os.path.relpath(p, root)
            if re.search(r"(^|/)(test_[^/]*|[^/]*_test|conftest)\.py$|(^|/)(bench\w*|evals?|scripts|samples?|demos?|templates?)/", rel): continue
            try: s.files[rel] = File(p, rel)
            except (SyntaxError, ValueError, RecursionError, OSError): s.bad += 1
        s.by_mod = {}
        for f in s.files.values():
            parts = f.mod.split(".")
            for i in range(len(parts)): s.by_mod.setdefault(".".join(parts[i:]), []).append(f)

    def module(s, f, name):
        if name.startswith("."):
            dots = len(name) - len(name.lstrip("."))
            base = f.pkg.split(".") if f.pkg else []
            base = base[: len(base) - (dots - 1)] if dots > 1 else base
            name = ".".join([*base, *filter(None, [name[dots:]])])
            hits = [g for g in s.files.values() if g.mod == name]
        else:
            hits = s.by_mod.get(name, [])
        return hits[0] if len(hits) == 1 else None

    def symbol(s, f, name, depth=0):
        """(file, node) for a function or class called `name` in file f."""
        if name in f.funcs: return f, f.funcs[name]
        if name in f.classes: return f, f.classes[name]
        origin = f.clients._imports.get(name)
        if origin and depth < 4:
            mod, _, sym = origin.rpartition(".")
            g = s.module(f, mod) if mod else None
            if g: return s.symbol(g, sym, depth + 1)
        return None

    def method(s, f, cls, name, depth=0):
        for n in cls.body:
            if isinstance(n, FN) and n.name == name: return f, n
        for b in cls.bases:
            if isinstance(b, ast.Name) and depth < 4:
                r = s.symbol(f, b.id)
                if r and isinstance(r[1], ast.ClassDef):
                    m = s.method(*r, name, depth + 1)
                    if m: return m
        return None

    def cls_of(s, f, values):
        out = set()
        for v in values:
            if isinstance(v, ast.Constant) and v.value is None: continue
            r = s.symbol(f, v.func.id) if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) else None
            if not r or not isinstance(r[1], ast.ClassDef): return None
            out.add(r)
        return out.pop() if len(out) == 1 else None

    def callee(s, f, call):
        fn = call.func
        if isinstance(fn, ast.Name):
            if any(v is None for v in f.clients._variable(call, fn.id)) and fn.id not in f.funcs and fn.id not in f.clients._imports: return None
            r = s.symbol(f, fn.id)
            return r if r and isinstance(r[1], FN) else None
        if not isinstance(fn, ast.Attribute): return None
        v = fn.value
        if isinstance(v, ast.Name):
            if v.id in ("self", "cls"):
                c = f.parents.get(id(call))
                while c is not None and not isinstance(c, ast.ClassDef): c = f.parents.get(id(c))
                return s.method(f, c, fn.attr) if c is not None else None
            r = s.symbol(f, v.id)
            if r and isinstance(r[1], ast.ClassDef): return s.method(*r, fn.attr)
            vals = f.clients._variable(call, v.id)
            if vals:
                r = s.cls_of(f, vals); return s.method(*r, fn.attr) if r else None
            origin = f.clients._imports.get(v.id)      # `from . import api; api.get()`
            only = re.fullmatch(r"\.(\.+\w+)", origin or "")   # "..api" is how `from . import api` is stored
            g = s.module(f, only[1] if only else origin) if origin else None
            if g and fn.attr in g.funcs: return g, g.funcs[fn.attr]
            if origin:                                 # `from .client import client`
                mod, _, sym = origin.rpartition(".")
                g = s.module(f, mod) if mod else None
                if g:
                    vals = g.clients._bindings(g.tree).get(sym, [])
                    r = s.cls_of(g, vals) if vals else None
                    return s.method(*r, fn.attr) if r else None
        elif isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and v.value.id == "self":
            r = s.cls_of(f, f.clients._self_attribute(call, v.attr) or [None])
            return s.method(*r, fn.attr) if r else None
        elif isinstance(v, ast.Call) and isinstance(v.func, ast.Name):
            r = s.symbol(f, v.func.id)
            if r and isinstance(r[1], ast.ClassDef): return s.method(*r, fn.attr)
        return None

    def own_calls(s, node):
        stack = list(node.body)
        while stack:
            n = stack.pop()
            if isinstance(n, (*_FUNCTION_NODES, ast.ClassDef)): continue
            if isinstance(n, ast.Call): yield n
            stack.extend(ast.iter_child_nodes(n))

    def blocking(s, f, call):
        if is_awaited(call, f.parents): return None
        origin = f.clients.origin(call.func)
        if origin and tuple(origin.rsplit(".", 1)) in _BLOCKING_CALLS: return origin
        b = f.clients.blocking_call(call)
        return b[0].rstrip("()") if b else None

    def reach(s, f, node, seen=None, depth=0):
        """[(what, file, line, chain)] for each blocking call that runs on the caller's thread."""
        seen = seen if seen is not None else set()
        if id(node) in seen or depth > MAX_DEPTH: return []
        seen.add(id(node)); out = []
        for c in s.own_calls(node):
            w = s.blocking(f, c)
            if w: out.append((w, f.rel, c.lineno, [node.name])); continue
            t = s.callee(f, c)
            if not t: continue
            g, target = t
            if any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in ast.walk(target)): continue
            if isinstance(target, ast.AsyncFunctionDef) and not is_awaited(c, f.parents): continue
            if target.decorator_list and any("thread" in ast.unparse(d) for d in target.decorator_list): continue
            out += [(w, r, l, [node.name, *ch]) for w, r, l, ch in s.reach(g, target, seen, depth + 1)]
        return out

    def handlers(s):
        for f in s.files.values():
            for n in ast.walk(f.tree):
                if not isinstance(n, FN): continue
                for d in n.decorator_list:
                    t = d.func if isinstance(d, ast.Call) else d
                    if isinstance(t, ast.Attribute) and t.attr in ("tool", "call_tool") and isinstance(t.value, (ast.Name, ast.Attribute)):
                        off = [ast.unparse(x) for x in n.decorator_list if x is not d]
                        yield f, n, t.attr, off; break

def awaits(node):
    """Does the function itself use await, async for or async with?"""
    stack = list(node.body)
    while stack:
        n = stack.pop()
        if isinstance(n, (*_FUNCTION_NODES, ast.ClassDef)): continue
        if isinstance(n, (ast.Await, ast.AsyncFor, ast.AsyncWith)) or (isinstance(n, ast.comprehension) and n.is_async): return True
        stack.extend(ast.iter_child_nodes(n))
    return False

def imports_mcp(repo):
    got = set()
    for f in repo.files.values():
        for n in ast.walk(f.tree):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) and not n.level else []
            for m in mods:
                if m.split(".")[0] == "fastmcp": got.add("fastmcp")
                elif m.startswith("mcp.server.fastmcp"): got.add("mcp1")
                elif m.startswith("mcp.server.mcpserver") or (m == "mcp.server" and isinstance(n, ast.ImportFrom) and any(a.name == "MCPServer" for a in n.names)): got.add("mcp2")
                elif m.startswith("mcp.server"): got.add("lowlevel")
    return got

def versions(root):
    lock, spec = {}, set()
    for p in root.rglob("uv.lock"):
        for m in re.finditer(r'\[\[package\]\]\nname = "(mcp|fastmcp|fastmcp-slim)"\nversion = "([^"]+)"', p.read_text(errors="replace")): lock.setdefault(m[1], set()).add(m[2])
    for pat in ("pyproject.toml", "requirements*.txt"):
        for p in root.rglob(pat):
            for m in re.finditer(r'(?m)(?:^|["\'])\s*((?:fast)?mcp)(\[[\w, -]+\])?\s*([<>=~!^][^"\'#;\n]*)?(?=["\'#;\n]|$)', p.read_text(errors="replace")): spec.add(m[1] + (m[3] or "").strip())
    return {k: sorted(v) for k, v in lock.items()}, sorted(spec)[:6]

def study(name, stars, root):
    repo = Repo(root); fw = imports_mcp(repo); hs = []
    if fw:
        for f, n, kind, others in repo.handlers():
            hs.append({"file": f.rel, "line": n.lineno, "name": n.name, "async": isinstance(n, ast.AsyncFunctionDef), "kind": kind,
                       "decorators": others, "awaits": awaits(n), "blocks": repo.reach(f, n)})
    lock, spec = versions(root)
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"repo": name, "stars": stars, "commit": head, "py": len(repo.files), "unparsed": repo.bad, "framework": sorted(fw), "lock": lock, "spec": spec, "tools": hs}

def one(row):
    return study(row["repo"], int(row["stars"]), Path("repos") / row["repo"].replace("/", "__"))

def def_blocks_too(r):
    """mcp 1.x and fastmcp 2.x also run plain def tools on the event loop."""
    return "mcp1" in r["framework"] or any(v.split(".")[0] in "012" for k, vs in r["lock"].items() if k.startswith("fastmcp") for v in vs)

def check(root):
    r = study(root.name, 0, root)
    if not r["tools"]:
        print("No MCP tools found. This looks for @server.tool and @server.call_tool in code that imports mcp.server or fastmcp.")
        return
    tools = [t for t in r["tools"] if t["async"]]
    old = def_blocks_too(r)
    for t in tools:
        if t["blocks"]:
            what, file, line, chain = t["blocks"][0]
            print(f"BLOCKS        {t['file']}:{t['line']} {t['name']}: {what}() at {file}:{line}" + (f" via {' > '.join(chain[1:])}" if chain[1:] else ""))
        elif not t["awaits"]:
            fix = "keep async, and move slow work to a thread" if old or t["kind"] == "call_tool" else "use a plain def, or move slow work to a thread"
            print(f"NEVER AWAITS  {t['file']}:{t['line']} {t['name']}: {fix}")
    print(f"{len(r['tools'])} tools, {len(tools)} async, {sum(bool(t['blocks']) for t in tools)} reach a blocking call, {sum(not t['awaits'] for t in tools)} never await")
    if old: print("This project uses mcp 1.x or fastmcp 2.x, where a plain def tool blocks the server too.")

def main():
    args = sys.argv[1:] or ["."]
    if len(args) != 1 or args[0] in ("-h", "--help"): sys.exit(__doc__)
    if args[0] != "--all":
        root = Path(args[0]).resolve()
        if not root.is_dir(): sys.exit(f"{args[0]} is not a folder")
        check(root)
    else:
        import csv
        from multiprocessing import Pool
        with Pool(3) as p, open("results.jsonl", "w") as out:
            for r in p.imap_unordered(one, csv.DictReader(open("projects.csv"))): out.write(json.dumps(r) + "\n")

if __name__ == "__main__": main()
