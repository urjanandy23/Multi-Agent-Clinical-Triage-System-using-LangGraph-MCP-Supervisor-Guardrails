
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


BASE_DIR = Path(__file__).resolve().parent

load_dotenv()


async def run_server_check(
    server_name,
    filename,
    expected_tools,
    test_tool=None,
    test_arguments=None,
    skip_call=False,
):
    """Start an external clinical MCP server and test its tools."""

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

            missing = set(expected_tools) - set(tool_names)

            if missing:
                raise RuntimeError(
                    f"Missing expected tools: {sorted(missing)}"
                )

            if skip_call:
                print(
                    "Tool invocation skipped: "
                    "WHO credentials not configured."
                )
            else:
                call_result = await session.call_tool(
                    test_tool,
                    test_arguments or {},
                )

                if call_result.isError:
                    raise RuntimeError(
                        f"MCP call failed: {call_result.content}"
                    )

                print(f"Tool '{test_tool}': CALL SUCCESSFUL")

                for content in call_result.content:
                    if hasattr(content, "text"):
                        print("Response preview:")
                        print(content.text[:1500])

    print(f"{server_name}: TEST PASSED")


async def main():
    await run_server_check(
        "RxNorm MCP",
        "rxnorm_mcp_server.py",
        [
            "normalize_medication_name",
            "get_rxnorm_drug_details",
        ],
        "normalize_medication_name",
        {"medication_name": "warfarin"},
    )

    await run_server_check(
        "MedlinePlus MCP",
        "medlineplus_mcp_server.py",
        ["search_health_topics"],
        "search_health_topics",
        {"query": "diabetes", "language": "en"},
    )

    who_credentials_missing = not (
        os.getenv("WHO_ICD_CLIENT_ID", "").strip()
        and os.getenv("WHO_ICD_CLIENT_SECRET", "").strip()
    )

    await run_server_check(
        "WHO ICD-11 MCP",
        "who_icd_mcp_server.py",
        [
            "search_icd11",
            "get_icd11_entity",
        ],
        "search_icd11",
        {"search_term": "diabetes mellitus"},
        skip_call=who_credentials_missing,
    )

    await run_server_check(
        "openFDA MCP",
        "openfda_mcp_server.py",
        ["search_fda_drug_labels"],
        "search_fda_drug_labels",
        {"drug_name": "warfarin", "limit": 2},
    )

    print("\nAll external clinical MCP server tests completed.")


if __name__ == "__main__":
    asyncio.run(main())
