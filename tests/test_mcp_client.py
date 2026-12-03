
import asyncio

from mcp_client import MCP_SERVERS, get_clinical_server_tools


async def main():
    print("Testing clinical MCP client...")
    print(f"Configured servers: {len(MCP_SERVERS)}")
    print()

    total_tools = 0

    for server_name in MCP_SERVERS:
        print(f"Connecting to: {server_name}")

        tools = await get_clinical_server_tools(server_name)

        for tool in tools:
            print(f"  - {tool.name}")

        print(f"  Tools discovered: {len(tools)}")
        total_tools += len(tools)
        print()

    print("-----------------------------------")
    print("Clinical MCP client test completed.")
    print(f"Total servers: {len(MCP_SERVERS)}")
    print(f"Total tools discovered: {total_tools}")
    print("-----------------------------------")


if __name__ == "__main__":
    asyncio.run(main())
