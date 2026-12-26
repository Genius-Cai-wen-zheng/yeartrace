"""Optional official Python SDK interoperability check. Run directly in a test venv.

The application, its normal test suite and the Windows package do not need the SDK.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path


async def _check(client) -> None:
    listing = await client.list_tools()
    names = {tool.name for tool in listing.tools}
    expected = {
        "yeartrace_" + name
        for name in ("status", "open", "conversations", "search", "propose", "confirmed")
    }
    if names != expected:
        raise AssertionError("Unexpected tools/list result")
    status = await client.call_tool("yeartrace_status", {})
    if json.loads(status.content[0].text).get("authorized") is not False:
        raise AssertionError("A new library must not start authorized")
    blocked = await client.call_tool("yeartrace_search", {"year": 2025, "limit": 1})
    if not getattr(blocked, "is_error", getattr(blocked, "isError", False)):
        raise AssertionError("Unexpected access before authorization")


async def main() -> None:
    import mcp

    with tempfile.TemporaryDirectory(prefix="yeartrace-mcp-") as home:
        options = mcp.StdioServerParameters(
            command=sys.executable,
            args=["-m", "yeartrace", "--home", home, "mcp"],
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        if hasattr(mcp, "Client"):
            async with mcp.Client(options) as client:
                await _check(client)
        else:
            async with (
                mcp.stdio_client(options) as (reader, writer),
                mcp.ClientSession(reader, writer) as client,
            ):
                await client.initialize()
                await _check(client)
    print(f"YearTrace stdio verified with official mcp {version('mcp')}")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=45))
