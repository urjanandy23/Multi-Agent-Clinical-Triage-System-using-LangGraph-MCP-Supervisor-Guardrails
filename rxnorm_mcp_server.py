import json

import requests
from mcp.server.fastmcp import FastMCP


mcp = FastMCP("rxnorm-medication")

BASE_URL = "https://rxnav.nlm.nih.gov/REST"
TIMEOUT = 15


def to_json(data):
    return json.dumps(data, indent=2)


def get_request(endpoint, params):
    try:
        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            params=params,
            headers={"Accept": "application/json"},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    except requests.Timeout:
        return {"error": "RxNorm request timed out."}

    except requests.RequestException as exc:
        return {"error": f"RxNorm API request failed: {exc}"}

    except ValueError:
        return {"error": "RxNorm returned invalid JSON."}


@mcp.tool()
def normalize_medication_name(medication_name: str):
    """Find approximate RxNorm matches for a medication name."""

    name = medication_name.strip()

    if not name:
        return to_json({"error": "Medication name is required."})

    if len(name) > 150:
        return to_json({"error": "Medication name is too long."})

    data = get_request(
        "approximateTerm.json",
        {
            "term": name,
            "maxEntries": 10,
            "option": 1,
        },
    )

    if "error" in data:
        return to_json(data)

    candidates = (
        data.get("approximateGroup", {}).get("candidate", []) or []
    )

    results = []

    for item in candidates:
        results.append({
            "rxcui": item.get("rxcui"),
            "name": item.get("name"),
            "score": item.get("score"),
            "source": "RxNorm",
        })

    return to_json({
        "query": name,
        "match_count": len(results),
        "matches": results,
        "disclaimer": (
            "Matches are terminology suggestions, not confirmation "
            "of a prescribed medication or its suitability."
        ),
    })


@mcp.tool()
def get_rxnorm_drug_details(medication_name: str):
    """Retrieve RxNorm drug products associated with a medication name."""

    name = medication_name.strip()

    if not name:
        return to_json({"error": "Medication name is required."})

    if len(name) > 150:
        return to_json({"error": "Medication name is too long."})

    data = get_request(
        "drugs.json",
        {"name": name},
    )

    if "error" in data:
        return to_json(data)

    groups = (
        data.get("drugGroup", {}).get("conceptGroup", []) or []
    )

    results = []

    for group in groups:
        for item in group.get("conceptProperties", []) or []:
            results.append({
                "rxcui": item.get("rxcui"),
                "name": item.get("name"),
                "term_type": item.get("tty"),
                "prescribable_name": item.get("psn"),
            })

    return to_json({
        "query": name,
        "product_count": len(results),
        "products": results[:30],
        "source": "RxNorm",
        "disclaimer": (
            "Drug terminology information only. Verify the exact "
            "medicine, strength, and formulation with a clinician."
        ),
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")