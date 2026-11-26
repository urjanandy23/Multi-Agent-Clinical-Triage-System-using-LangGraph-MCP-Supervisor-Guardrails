import json
import xml.etree.ElementTree as ET

import requests
from mcp.server.fastmcp import FastMCP


mcp = FastMCP("medlineplus-health-information")

BASE_URL = "https://wsearch.nlm.nih.gov/ws/query"
TIMEOUT = 15


def to_json(data):
    return json.dumps(data, indent=2)


@mcp.tool()
def search_health_topics(query: str, language: str = "en"):
    """Search MedlinePlus health topics in English or Spanish."""

    term = query.strip()

    if not term:
        return to_json({"error": "Search query is required."})

    if len(term) > 200:
        return to_json({"error": "Search query is too long."})

    if language not in ("en", "es"):
        return to_json({
            "error": "Language must be 'en' or 'es'."
        })

    database = (
        "healthTopics"
        if language == "en"
        else "healthTopicsSpanish"
    )

    try:
        response = requests.get(
            BASE_URL,
            params={
                "db": database,
                "term": term,
            },
            timeout=TIMEOUT,
            headers={"User-Agent": "ClinicalTriageAssistant/1.0"},
        )
        response.raise_for_status()

        root = ET.fromstring(response.content)

    except requests.Timeout:
        return to_json({"error": "MedlinePlus request timed out."})

    except requests.RequestException as exc:
        return to_json({
            "error": f"MedlinePlus request failed: {exc}"
        })

    except ET.ParseError:
        return to_json({
            "error": "MedlinePlus returned invalid XML."
        })

    results = []

    for document in root.findall(".//document"):
        title = document.findtext("title", default="").strip()
        url = document.attrib.get("url", "")

        summary = ""
        for content in document.findall("content"):
            if content.attrib.get("name") == "FullSummary":
                summary = "".join(content.itertext()).strip()
                break

        if title or url:
            results.append({
                "title": title,
                "url": url,
                "summary": summary[:1500],
                "source": "MedlinePlus",
            })

    return to_json({
        "query": term,
        "language": language,
        "result_count": len(results),
        "results": results[:10],
        "source": "MedlinePlus.gov",
        "disclaimer": (
            "Educational health information. It is not a diagnosis "
            "or a substitute for professional medical advice."
        ),
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")