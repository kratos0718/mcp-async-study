# Which MCP servers still start on a fresh install?

Version 2.0 of the official Python SDK (28 July 2026) removed `mcp.server.fastmcp`. A server that imports it, and doesn't limit `mcp` to 1.x, crashes when someone installs it today.

I tested 16 popular servers. On 24 December 2026, 13 crashed and 3 started. On 31 December, 12 still crashed. Facebook Ads had merged a fix.

**This isn't a random sample.** I picked projects that looked at risk, so 13 of 16 says nothing about MCP servers in general.

- `results.csv`: every project, the version tested, both dates, and links to the reports and fixes
- `check.py`: installs each server, starts it, and asks for its tools. If that fails, it tries again with `mcp<2`

```bash
python check.py               # all 16, about a minute
python check.py charles-mcp   # one of them
```

It needs macOS, uv, git and Python 3.12. Servers run in a sandbox, offline and without access to your home folder. Only prebuilt packages are installed.

## How the 16 were picked

94 projects from this study import the old module. 34 of them allow version 2. From those I took 18 whose README installs without a lock file. Two couldn't be tested: metatrader-mcp-server needs Windows, and mcp-mem0 needs a package that has to be compiled.

## Reading the output

- mcp-google-sheets with SDK 1.x stops because it has no Google login. That is expected here.
- paws-on-mcp with SDK 1.x starts an HTTP server, so it doesn't answer over stdio and the script prints its shutdown message.
- The script uses whatever versions are newest today, so the results will change as projects publish fixes.
