"""One slow tool call (1 s) and 20 quick ones sent right after it. How long do the quick ones wait?"""
import asyncio, json, statistics, sys, time

which = sys.argv[1]
if which == "sdk1":
    from mcp.server.fastmcp import FastMCP as Server
elif which == "sdk2":
    from mcp.server import MCPServer as Server
else:
    from fastmcp import FastMCP as Server

app = Server("bench")

@app.tool()
def slow_def() -> str:
    time.sleep(1); return "ok"

@app.tool()
async def slow_async_blocking() -> str:
    time.sleep(1); return "ok"

@app.tool()
async def slow_async_awaited() -> str:
    await asyncio.sleep(1); return "ok"

@app.tool()
async def slow_async_to_thread() -> str:
    await asyncio.to_thread(time.sleep, 1); return "ok"

@app.tool()
async def quick() -> str:
    return "pong"

async def measure(call, slow):
    t = asyncio.create_task(call(slow))
    sent = time.perf_counter()
    async def q():
        s = time.perf_counter(); await call("quick"); return time.perf_counter() - sent
    qs = [asyncio.create_task(q()) for _ in range(20)]
    lat = await asyncio.gather(*qs); await t
    return round(statistics.median(lat) * 1000)

async def main():
    out = {}
    async def run(call):
        await call("quick")
        for s in ("slow_def", "slow_async_blocking", "slow_async_awaited", "slow_async_to_thread"):
            out[s] = [await measure(call, s) for _ in range(5)]
    if which == "sdk1":
        from mcp.shared.memory import create_connected_server_and_client_session as conn
        async with conn(app._mcp_server) as c: await run(lambda n: c.call_tool(n, {}))
    elif which == "sdk2":
        from mcp import Client
        async with Client(app) as c: await run(lambda n: c.call_tool(n, {}))
    else:
        from fastmcp import Client
        async with Client(app) as c: await run(lambda n: c.call_tool(n, {}))
    print(json.dumps({which: out}))
asyncio.run(main())
