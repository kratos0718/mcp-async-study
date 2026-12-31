# Which MCP tools freeze their server?

An `async def` tool that does blocking work stops the whole MCP server until it finishes. I checked how common that is in popular open-source Python projects, using their code from 23 December 2026.

- 291 Python projects on GitHub match "mcp server" and have more than 300 stars. 134 of them define async MCP tools, 5,488 in total.
- **In 24 of the 134 projects (18%), at least one async tool blocks the server in normal use.** Each one was checked against the source, and `findings.csv` has the locations. The real number is higher, because the scanner misses some blocking calls.
- 1,059 of the 5,182 async tools outside the two wrapper projects (20%) never await anything and aren't moved to a thread either. They're in 55 projects, but five projects have 78% of them. In more than half of the 134 projects there are none.

Article: https://www.abhinavbuilds.online/writing/async-mcp-tools-freeze-servers/

A second check is in [`startup-check/`](startup-check): which of 16 popular servers still start on a fresh install.

## Check your own server

With [uv](https://docs.astral.sh/uv/), run this in your server's folder:

```bash
uvx --from git+https://github.com/kratos0718/mcp-async-study mcp-freeze-check
```

It only reads the code and doesn't run your server. Without uv, use `pip install git+https://github.com/kratos0718/mcp-async-study`, then `mcp-freeze-check`.

```
BLOCKS        ticktick_mcp/src/server.py:942 create_subtask: requests.delete() at ticktick_mcp/src/ticktick_client.py:169 via create_subtask > _make_request
NEVER AWAITS  server.py:518 get_recommendations: use a plain def, or move slow work to a thread
```

These two lines are from two different projects. `BLOCKS` names one of the blocking calls the tool can reach, which may not be the one it uses most. `NEVER AWAITS` is a hint. If the tool only does quick work in memory, it's harmless.

## How long do other requests wait?

`bench.py` starts one tool that takes 1 second, sends 20 quick requests at the same moment, and measures how long the quick ones take. These are the middle values of 5 runs, in milliseconds, on an Apple M5:

| The slow tool is | mcp 1.30.0 | mcp 2.4.1 | fastmcp 2.14.7 | fastmcp 4.2.11 |
|---|---|---|---|---|
| `def` with blocking code | 1021 | 6 | 1021 | 6 |
| `async def` with blocking code | 1022 | 1008 | 1014 | 1012 |
| `async def` that awaits | 14 | 2 | 8 | 6 |
| `async def` with `asyncio.to_thread` | 16 | 2 | 13 | 7 |

FastMCP 3.0 (February 2026) and the official SDK 2.0 (July 2026) started running plain `def` tools in a worker thread. `async def` tools still run on the event loop.

The client and the server run in one process and share an event loop, connected in memory, so there is no network time in these numbers.

Low-level servers are different. The SDK awaits a `@server.call_tool()` handler, so it has to stay `async def`. Move its slow work to a thread instead.

## Method

1. `study.py` finds functions registered with `@<server>.tool` or `@<server>.call_tool` in projects that import `mcp.server` or `fastmcp`. Tests, examples, docs, scripts and benchmarks are skipped.
2. It follows direct calls from each tool into helpers in the same project, and looks for blocking calls with the rules of [codehound](https://github.com/kratos0718/codehound). A function that is only passed along, for example to `asyncio.to_thread`, isn't followed.
3. It flagged async tools in 26 projects. Each was then checked against the source: 14 block in normal use, 5 only on the first call, 5 only in rare or very short cases, 1 already runs every tool in a thread, and 1 couldn't be confirmed.
4. From each of the 57 projects with async tools that never await, one random tool was picked and its code checked. 21 did slow outside work (network, database or another program). In 2 of those the server already runs every tool in a thread, so 19 block. The scanner had flagged only 4 of those 19. This added 10 projects, which makes 24.
5. In all 24 projects, and in every project with async tools that never await, the custom server classes and tool decorators were checked for a wrapper that moves tools to a thread. Two projects have one: garmin_mcp and aseprite-mcp.

## Files

- `findings.csv`: every project that was checked, with the exact code location, including the ones that weren't counted
- `sample.csv`: the 57 random tools
- `projects.csv`: all 291 projects, with the exact commit and the counts
- `bench.py`: the timing test. Run `python bench.py sdk1`, `sdk2`, or `fastmcp` with that version installed

To repeat the scan, clone each project in `projects.csv` at its commit into `repos/<owner>__<name>`, then run `pip install -r requirements.txt` and `python study.py --all`.

`--all` writes `results.jsonl` only. The counting is per tool entry inside each project record: go through the `tools` list of each project and count the async tools (`async` true), the ones that never await (`awaits` false) and the ones that reach a blocking call (`blocks` not empty). The step from `results.jsonl` to the three CSV files isn't in this repo yet, and `study.py` doesn't drop the two wrapper projects: method step 5 handles them outside the script.

## Limits

- Projects that register tools in other ways aren't counted.
- Libraries the scanner doesn't know, such as `boto3` or a database driver, are only counted if they came up in the random sample. It also misses calls it can't trace, even to libraries it knows.
- 202 files couldn't be parsed and were skipped.
- The findings come from the source code. The 24 projects weren't run.
- `study.py` can't see a wrapper that moves every tool to a thread. If your server has one, ignore its warnings. `projects.csv` has the raw scanner counts, so it includes those two projects.
- A big project counts once, however many tools it has. One project has 1,166 of the 5,488 async tools. Without it and the two wrapper projects, 15% never await (607 of 4,016).
- For a server with a single local user, the effect is smaller: it delays parallel tool calls, pings and cancellations, but no other users.

## Correction

24 December 2026: the first version said 26 projects and 25% of tools. Two projects, garmin_mcp and aseprite-mcp, had already fixed this with a wrapper around every tool, and the first check missed it.

MIT license.
