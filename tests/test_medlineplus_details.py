import asyncio
import json
from mcp_client import get_clinical_tool


async def main():
    tool = await get_clinical_tool(
        "medlineplus",
        "get_medlineplus_drug_details",
    )

    result = await tool.ainvoke({
        "rxcui": "161",
        "medication_name": "paracetamol",
    })

    if isinstance(result, str):
        print(json.dumps(json.loads(result), indent=2))
    else:
        print(result)


if __name__ == "__main__":
    asyncio.run(main())