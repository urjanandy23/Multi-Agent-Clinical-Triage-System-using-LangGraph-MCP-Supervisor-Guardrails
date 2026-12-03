
import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


BASE_DIR = Path(__file__).resolve().parent


async def run_server_check(
    server_name: str,
    filename: str,
    test_tool: str,
):
    """Start one local MCP server and test discovery and invocation."""

    server_path = BASE_DIR / filename

    if not server_path.is_file():
        raise FileNotFoundError(server_path)

    parameters = StdioServerParameters(
        command=sys.executable,
        args=[str(server_path)],
        env=os.environ.copy(),
    )

    print(f"\nTesting {server_name}...")

    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            result = await session.list_tools()
            tool_names = [tool.name for tool in result.tools]

            print("Discovered tools:", ", ".join(tool_names))

            if test_tool not in tool_names:
                raise RuntimeError(
                    f"Expected tool '{test_tool}' was not discovered."
                )

            call_result = await session.call_tool(
                test_tool,
                {},
            )

            if call_result.isError:
                raise RuntimeError(
                    f"MCP tool call failed: {call_result.content}"
                )

            print(f"Tool '{test_tool}': CALL SUCCESSFUL")

            for content in call_result.content:
                if hasattr(content, "text"):
                    print("Response preview:")
                    print(content.text[:1200])

    print(f"{server_name}: MCP TEST PASSED")


async def main():
    await run_server_check(
        "Hospital database MCP",
        "hospital_db_mcp.py",
        "search_hospitals",
    )

    await run_server_check(
        "Drug safety MCP",
        "drug_safety_mcp.py",
        "list_known_interactions",
    )

    print("\nAll clinical MCP integration tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
