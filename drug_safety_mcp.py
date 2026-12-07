
import json
import re
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from safe_logging import configure_logging


# =========================================================
# Configuration
# =========================================================

BASE_DIR = Path(__file__).resolve().parent

DATA_FILE = BASE_DIR / "data" / "drug_interactions.json"

mcp = FastMCP("drug-safety")


# =========================================================
# Load and validate interaction dataset
# =========================================================

def normalize_drug_name(name: str) -> str:
    """Normalize a medication name for case-insensitive matching."""

    return re.sub(
        r"\s+",
        " ",
        name.strip().casefold(),
    )


def load_interactions() -> list[dict]:
    """Load the local demonstration interaction dataset."""

    if not DATA_FILE.is_file():
        raise FileNotFoundError(
            f"Drug interaction dataset not found: {DATA_FILE}"
        )

    with DATA_FILE.open("r", encoding="utf-8") as file:
        dataset = json.load(file)

    if not isinstance(dataset, dict):
        raise ValueError(
            "The drug interaction dataset must be a JSON object."
        )

    interactions = dataset.get("interactions")

    if not isinstance(interactions, list):
        raise ValueError(
            "The dataset must contain an 'interactions' list."
        )

    # Every entry names its own source; entries nobody has checked
    # against a reference say "UNVERIFIED - demo only".
    required_fields = {
        "drug_a",
        "drug_b",
        "severity",
        "description",
        "recommendation",
        "source",
    }

    for index, item in enumerate(interactions):
        if not isinstance(item, dict):
            raise ValueError(
                f"Interaction entry {index + 1} must be an object."
            )

        missing = required_fields - item.keys()

        if missing:
            raise ValueError(
                f"Interaction entry {index + 1} is missing: "
                f"{', '.join(sorted(missing))}"
            )

        for field in required_fields:
            if not isinstance(item[field], str) or not item[field].strip():
                raise ValueError(
                    f"Interaction entry {index + 1} has an invalid "
                    f"'{field}' value."
                )

    return interactions


# =========================================================
# Tool 1: Check two medications
# =========================================================

@mcp.tool()
def check_drug_interaction(
    drug_a: str,
    drug_b: str,
) -> str:
    """
    Check two medication names against the local demonstration dataset.

    Matching is case-insensitive and ignores extra spaces.
    """

    if not drug_a.strip() or not drug_b.strip():
        return json.dumps({
            "error": "Both medication names are required."
        })

    if normalize_drug_name(drug_a) == normalize_drug_name(drug_b):
        return json.dumps({
            "error": "Enter two different medication names."
        })

    interactions = load_interactions()

    first = normalize_drug_name(drug_a)
    second = normalize_drug_name(drug_b)

    for item in interactions:
        stored_a = normalize_drug_name(item["drug_a"])
        stored_b = normalize_drug_name(item["drug_b"])

        if (
            (first == stored_a and second == stored_b)
            or
            (first == stored_b and second == stored_a)
        ):
            return json.dumps({
                "interaction_found": True,
                "drug_a": drug_a.strip(),
                "drug_b": drug_b.strip(),
                "matched_pair": [
                    item["drug_a"],
                    item["drug_b"],
                ],
                "severity": item["severity"],
                "description": item["description"],
                "recommendation": item["recommendation"],
                "source": item["source"],
                "clinical_disclaimer": (
                    "This demonstration result is not a complete "
                    "or validated clinical drug-interaction check. "
                    "Do not use it to make treatment decisions."
                ),
            }, indent=2)

    return json.dumps({
        "interaction_found": False,
        "drug_a": drug_a.strip(),
        "drug_b": drug_b.strip(),
        "message": (
            "No matching interaction was found in the local "
            "demonstration dataset. This does not establish that "
            "the medication combination is safe."
        ),
        "source": "Local demonstration dataset",
        "clinical_disclaimer": (
            "The dataset is limited and is not a substitute for "
            "a validated clinical drug-interaction database or "
            "professional pharmacist/clinician review."
        ),
    }, indent=2)


# =========================================================
# Tool 2: List available demonstration interactions
# =========================================================

@mcp.tool()
def list_known_interactions() -> str:
    """
    List all medication pairs in the local demonstration dataset.
    """

    interactions = load_interactions()

    result = [
        {
            "drug_a": item["drug_a"],
            "drug_b": item["drug_b"],
            "severity": item["severity"],
            "description": item["description"],
            "source": item["source"],
        }
        for item in interactions
    ]

    return json.dumps({
        "source": "Local demonstration dataset",
        "interaction_count": len(result),
        "interactions": result,
        "clinical_disclaimer": (
            "This limited demonstration dataset is not a "
            "validated clinical reference."
        ),
    }, indent=2)


# =========================================================
# Tool 3: Search interactions for one medication
# =========================================================

@mcp.tool()
def find_interactions_for_drug(
    drug_name: str,
) -> str:
    """
    Find all dataset entries involving a specified medication.
    """

    if not drug_name.strip():
        return json.dumps({
            "error": "A medication name is required."
        })

    target = normalize_drug_name(drug_name)
    interactions = load_interactions()

    matches = []

    for item in interactions:
        drug_a = normalize_drug_name(item["drug_a"])
        drug_b = normalize_drug_name(item["drug_b"])

        if target == drug_a or target == drug_b:
            matches.append({
                "drug_a": item["drug_a"],
                "drug_b": item["drug_b"],
                "severity": item["severity"],
                "description": item["description"],
                "recommendation": item["recommendation"],
                "source": item["source"],
            })

    return json.dumps({
        "drug_name": drug_name.strip(),
        "match_count": len(matches),
        "interactions": matches,
        "message": (
            "Matching entries found in the local demonstration dataset."
            if matches
            else
            "No matching entries found. This does not establish safety."
        ),
        "clinical_disclaimer": (
            "This limited demonstration dataset is not a validated "
            "clinical drug-interaction reference."
        ),
    }, indent=2)


# =========================================================
# Start MCP server
# =========================================================

if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")
