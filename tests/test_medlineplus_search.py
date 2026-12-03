
import asyncio
import json

from backend import call_mcp_tool


async def main():
    queries = [
        "meningitis symptoms",
        "diabetes symptoms",
        "headache",
        "fever",
    ]

    for query in queries:
        result = await call_mcp_tool(
            "medlineplus",
            "search_health_topics",
            {
                "query": query,
                "language": "en",
            },
        )

        print("\n" + "=" * 60)
        print("QUERY:", query)
        print("=" * 60)

        try:
            data = json.loads(result) if isinstance(result, str) else result

            for article in data.get("results", []):
                print("\nTITLE:", article.get("title"))
                print("URL:", article.get("url"))
                print("SUMMARY:", article.get("summary", "")[:300])

            if not data.get("results"):
                print("No articles returned.")
                if data.get("error"):
                    print("ERROR:", data["error"])

        except (json.JSONDecodeError, AttributeError, TypeError) as exc:
            print("Could not parse response:", exc)
            print("Raw response:", result)


if __name__ == "__main__":
    asyncio.run(main())
