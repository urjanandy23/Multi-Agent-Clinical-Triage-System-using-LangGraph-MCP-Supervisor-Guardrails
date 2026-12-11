
import json
import logging
import os

import requests
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from clinical.safe_logging import configure_logging, request_failure

logger = logging.getLogger("openfda_mcp")


load_dotenv()

mcp = FastMCP("openfda-drug-information")

BASE_URL = "https://api.fda.gov/drug/label.json"
TIMEOUT = 20
API_KEY = os.getenv("OPENFDA_API_KEY", "").strip()


def to_json(data):
    return json.dumps(data, indent=2)


@mcp.tool()
def search_fda_drug_labels(drug_name: str, limit: int = 5):
    """Search FDA labels using structured active-substance information."""

    name = drug_name.strip()

    if not name:
        return to_json({"error": "Drug name is required."})

    if len(name) > 100:
        return to_json({"error": "Drug name is too long."})

    if not isinstance(limit, int) or not 1 <= limit <= 10:
        return to_json({
            "error": "Limit must be an integer between 1 and 10."
        })

    safe_name = name.replace("\\", "\\\\").replace('"', '\\"')

    params = {
        "search": f'openfda.substance_name:"{safe_name}"',
        "limit": limit,
    }

    if API_KEY:
        params["api_key"] = API_KEY

    try:
        response = requests.get(
            BASE_URL,
            params=params,
            timeout=TIMEOUT,
        )

        if response.status_code == 404:
            return to_json({
                "query": name,
                "total_matches": 0,
                "returned_count": 0,
                "results": [],
                "message": "No matching FDA substance records were found.",
                "source": "US FDA openFDA drug labeling",
            })

        response.raise_for_status()
        payload = response.json()

    except requests.Timeout:
        return to_json({
            "error": "openFDA request timed out."
        })

    except requests.RequestException as exc:
        # Never echo exc: its message holds the URL, including api_key.
        return to_json({
            "error": request_failure("openFDA", exc, logger)
        })

    except ValueError:
        return to_json({
            "error": "openFDA returned invalid JSON."
        })

    meta = payload.get("meta", {}).get("results", {})
    total_matches = meta.get("total", 0)

    if not isinstance(total_matches, int):
        total_matches = 0

    results = []

    for record in payload.get("results", []):
        fda = record.get("openfda", {})

        results.append({
            "substance_name": fda.get("substance_name", []),
            "brand_name": fda.get("brand_name", []),
            "generic_name": fda.get("generic_name", []),
            "manufacturer": fda.get("manufacturer_name", []),
            "boxed_warning": record.get("boxed_warning", [])[:3],
            "warnings": record.get("warnings", [])[:3],
            "warnings_and_cautions": (
                record.get("warnings_and_cautions", [])[:3]
            ),
            "contraindications": (
                record.get("contraindications", [])[:3]
            ),
            "drug_interactions": (
                record.get("drug_interactions", [])[:3]
            ),
            "adverse_reactions": (
                record.get("adverse_reactions", [])[:3]
            ),
        })

    return to_json({
        "query": name,
        "total_matches": total_matches,
        "returned_count": len(results),
        "results": results,
        "source": "US FDA openFDA drug labeling",
        "disclaimer": (
            "FDA label information may be incomplete or updated. "
            "Do not use this result alone to make treatment decisions. "
            "Consult a qualified healthcare professional."
        ),
    })


if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")
