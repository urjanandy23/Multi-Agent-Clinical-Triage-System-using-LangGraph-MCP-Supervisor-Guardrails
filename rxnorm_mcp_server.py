import json
import logging

import requests
from mcp.server.fastmcp import FastMCP

from safe_logging import configure_logging, request_failure

logger = logging.getLogger("rxnorm_mcp")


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
        return {"error": request_failure("RxNorm API", exc, logger)}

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
    """Identify a medication using exact/normalized RxNorm matches.

    Approximate matches are returned only as suggestions and are
    never treated as verified medication ingredients.
    """

    name = medication_name.strip()

    if not name:
        return to_json({
            "status": "not_found",
            "error": "Medication name is required.",
        })

    if len(name) > 150:
        return to_json({
            "status": "not_found",
            "error": "Medication name is too long.",
        })

    # 1. Exact-or-normalized lookup.
    data = get_request(
        "rxcui.json",
        {
            "name": name,
            "allsrc": 0,
            "search": 2,
        },
    )

    if "error" in data:
        return to_json({
            "status": "service_error",
            "error": data["error"],
        })

    id_group = data.get("idGroup", {})
    rxcuis = id_group.get("rxnormId", []) or []

    if isinstance(rxcuis, str):
        rxcuis = [rxcuis]

    # 2. Resolve matched concepts to ingredient concepts.
    ingredients_by_id = {}

    for rxcui in rxcuis:
        if not str(rxcui).isdigit():
            continue

        properties = get_request(
            f"rxcui/{rxcui}/properties.json",
            {},
        )

        if "error" in properties:
            continue

        concept = properties.get("properties", {}) or {}
        term_type = concept.get("tty")

        # A direct ingredient match.
        if term_type == "IN":
            ingredient_id = str(concept.get("rxcui", rxcui))
            ingredient_name = concept.get("name", "")

            if ingredient_name:
                ingredients_by_id[ingredient_id] = {
                    "rxcui": ingredient_id,
                    "name": ingredient_name,
                    "term_type": "IN",
                    "source": "RxNorm",
                }

            continue

        # 3. Resolve matched brand/product concepts to ingredients.
        related = get_request(
            f"rxcui/{rxcui}/related.json",
            {"tty": "IN"},
        )

        if "error" in related:
            continue

        groups = (
            related.get("relatedGroup", {})
            .get("conceptGroup", [])
            or []
        )

        for group in groups:
            concepts = group.get("conceptProperties", []) or []

            for item in concepts:
                if item.get("tty") != "IN":
                    continue

                ingredient_id = str(item.get("rxcui", ""))
                ingredient_name = item.get("name", "")

                if ingredient_id.isdigit() and ingredient_name:
                    ingredients_by_id[ingredient_id] = {
                        "rxcui": ingredient_id,
                        "name": ingredient_name,
                        "term_type": "IN",
                        "source": "RxNorm",
                    }

    ingredients = list(ingredients_by_id.values())

    # 4. Accept only one distinct ingredient.
    if len(ingredients) == 1:
        return to_json({
            "status": "verified",
            "query": name,
            "ingredient_count": 1,
            "ingredients": ingredients,
            "source": "RxNorm exact/normalized lookup",
            "disclaimer": (
                "The ingredient was identified through an "
                "exact or normalized RxNorm concept match. "
                "This does not verify the product strength, "
                "formulation, or suitability for a patient."
            ),
        })

    if len(ingredients) > 1:
        return to_json({
            "status": "ambiguous",
            "query": name,
            "ingredient_count": len(ingredients),
            "ingredients": ingredients,
            "message": (
                "Multiple distinct ingredients matched this "
                "medication name. Please clarify the exact "
                "medicine or brand before retrieving clinical information."
            ),
        })

    # 5. No verified ingredient: retrieve suggestions only.
    approximate = get_request(
        "approximateTerm.json",
        {
            "term": name,
            "maxEntries": 5,
            "option": 1,
        },
    )

    suggestions = []

    if "error" not in approximate:
        candidates = (
            approximate.get("approximateGroup", {})
            .get("candidate", [])
            or []
        )

        seen = set()

        for item in candidates:
            suggestion_name = item.get("name", "")
            suggestion_id = str(item.get("rxcui", ""))

            key = (suggestion_id, suggestion_name.lower())

            if not suggestion_name or key in seen:
                continue

            seen.add(key)

            suggestions.append({
                "name": suggestion_name,
                "rxcui": suggestion_id,
                "score": item.get("score"),
            })

    return to_json({
        "status": "needs_review" if suggestions else "not_found",
        "query": name,
        "ingredient_count": 0,
        "ingredients": [],
        "suggestions": suggestions,
        "message": (
            "No verified ingredient match was found. "
            "The suggestions are approximate matches only "
            "and must not be used as confirmed medication information."
        ),
        "source": "RxNorm",
    })

if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")

