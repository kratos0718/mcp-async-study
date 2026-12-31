"""Install MCP servers the way a new user would, start each one, and ask for its tools.

macOS only: servers run under sandbox-exec, offline, without access to your home folder.
Needs uv and git. Usage: python check.py [name ...]
"""
import json
import os
import select
import shutil
import subprocess as sp
import sys
import time
from concurrent.futures import ThreadPoolExecutor

WORK = "/private/tmp/mcp-startup-check"
PROFILE = (
    "(version 1)(allow default)(deny network*)"
    f'(deny file-read* (subpath "{os.path.expanduser("~")}"))'
    f'(deny file-write*)(allow file-write* (subpath "{WORK}") (subpath "/private/var/folders") (literal "/dev/null"))'
)
# Placeholder settings: enough to start, not enough to log in anywhere.
ENV = {
    "PATH": "/usr/bin:/bin", "PYTHONUNBUFFERED": "1", "H1_USERNAME": "x", "H1_API_TOKEN": "x",
    "MASSIVE_API_KEY": "x", "SUPABASE_PROJECT_REF": "127.0.0.1:54322", "SUPABASE_DB_PASSWORD": "x", "QUERY_API_KEY": "x",
}


def script(package, *args):
    """Run the package's own command, as uvx would."""
    return ["-c", (
        "import importlib.metadata as m, sys\n"
        f"e = [x for x in m.distribution('{package}').entry_points if x.group == 'console_scripts']\n"
        f"e = ([x for x in e if x.name == '{package}'] or e)[0]\n"
        f"sys.argv = [e.name, *{list(args)!r}]\n"
        "e.load()()"
    )]


# name: (what to install, how to start it). A repository means "from source": (repo, git tag, requirements file).
SERVERS = {
    "office-powerpoint-mcp-server": ("office-powerpoint-mcp-server", script("office-powerpoint-mcp-server")),
    "cve-mcp-server": (("mukul975/cve-mcp-server", None, "pyproject.toml"), ["-m", "cve_mcp.server"]),
    "mcp-google-sheets": ("mcp-google-sheets", script("mcp-google-sheets")),
    "supabase-mcp-server": ("supabase-mcp-server", script("supabase-mcp-server")),
    "concierge-sdk": ("concierge-sdk", ["-c", "import concierge; print('IMPORT OK')"]),
    "frida-mcp": ("frida-mcp", script("frida-mcp")),
    "Google-Scholar-MCP-Server": (("JackKuo666/Google-Scholar-MCP-Server", None, "requirements.txt"), ["google_scholar_server.py"]),
    "mcp_massive": (("massive-com/mcp_massive", "v0.10.0", "pyproject.toml"), ["-c", "from mcp_massive import main; main()"]),
    "facebook-ads-mcp-server": (("gomarble-ai/facebook-ads-mcp-server", None, "requirements.txt"), ["server.py", "--fb-token", "x"]),
    "h1-brain": (("PatrikFehrenbach/h1-brain", None, "requirements.txt"), ["server.py"]),
    "charles-mcp": ("charles-mcp", script("charles-mcp")),
    "paws-on-mcp": (("hemanth/paws-on-mcp", None, "requirements.txt"), ["src/mcp_server.py"]),
    "mcp-server-tree-sitter": ("mcp-server-tree-sitter", script("mcp-server-tree-sitter")),
    "freecad-mcp": ("freecad-mcp", script("freecad-mcp")),
    "hound-mcp": ("hound-mcp", script("hound-mcp")),
    "deoptfuscator": ("deoptfuscator", script("deoptfuscator", "mcp")),
}

HELLO = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "startup-check", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]


def start(venv, command, folder):
    """Start the server, say hello over stdio, return what happened."""
    home = f"{venv}/home"
    os.makedirs(home, exist_ok=True)
    folder = folder or home
    env = {**ENV, "HOME": home, "TMPDIR": home, "PYTHONPATH": f"{folder}/src"}
    with open(f"{venv}/stderr.txt", "w+") as err:
        p = sp.Popen(["sandbox-exec", "-p", PROFILE, f"{venv}/bin/python", *command],
                     cwd=folder, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=err, text=True)
        try:
            p.stdin.write("".join(json.dumps(m) + "\n" for m in HELLO))
            p.stdin.flush()
        except BrokenPipeError:
            pass
        result, deadline = None, time.time() + 25
        while result is None and time.time() < deadline:
            if not select.select([p.stdout], [], [], 1)[0]:
                if p.poll() is not None:
                    break
                continue
            line = p.stdout.readline()
            if not line:
                break
            if "IMPORT OK" in line:
                result = "imports"
            try:
                reply = json.loads(line)
                if reply.get("id") == 2:
                    result = f"starts, {len(reply['result']['tools'])} tools"
            except (ValueError, AttributeError, KeyError):
                pass
        alive = p.poll() is None
        p.kill()
        p.wait()
        err.seek(0)
        text = err.read()
    if result:
        return result
    errors = [line for line in text.splitlines() if "Error" in line and not line.startswith(" ")]
    return ("no answer: " if alive else "stops: ") + (errors[-1][:150] if errors else text[-150:].strip())


def check(name):
    what, command = SERVERS[name]
    folder = None
    if isinstance(what, str):
        install = [what]
    else:
        repo, tag, requirements = what
        folder = f"{WORK}/src/{name}"
        if not os.path.exists(folder):
            sp.run(["git", "clone", "-q", "--depth", "1", *(["-b", tag] if tag else []),
                    f"https://github.com/{repo}", folder], check=True, capture_output=True)
        if name == "h1-brain":  # its database is a Git LFS file; an empty one is enough to start
            open(f"{folder}/disclosed_reports.db", "w").close()
        install = ["-r", f"{folder}/{requirements}"]
    lines = [name]
    for limit in ([], ["mcp<2"]):
        venv = f"{WORK}/venvs/{name}{'-mcp1' if limit else ''}"
        shutil.rmtree(venv, ignore_errors=True)
        sp.run(["uv", "venv", "-q", "--no-project", "--python", "3.12", "--python-preference", "only-system", venv], check=True)
        # Prebuilt wheels only, so installing never runs a package's own code.
        done = sp.run(["uv", "pip", "install", "-q", "--python", f"{venv}/bin/python", "--only-binary", ":all:", *install, *limit],
                      capture_output=True, text=True, cwd=WORK)
        if done.returncode:
            lines.append(f"install failed: {done.stderr[-200:]}")
            continue
        listed = sp.run(["uv", "pip", "list", "--python", f"{venv}/bin/python", "--format", "json"], capture_output=True, text=True)
        sdk = next((p["version"] for p in json.loads(listed.stdout) if p["name"] == "mcp"), "?")
        result = start(venv, command, folder)
        lines.append(f"mcp {sdk}: {result}")
        if result.startswith(("starts", "imports")):
            break
    print("\n    ".join(lines), flush=True)


if __name__ == "__main__":
    os.makedirs(f"{WORK}/src", exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(check, sys.argv[1:] or SERVERS))
