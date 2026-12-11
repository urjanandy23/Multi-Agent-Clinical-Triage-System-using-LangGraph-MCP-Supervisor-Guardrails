import json
import logging
import os
import re
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from clinical.safe_logging import configure_logging, request_failure

logger = logging.getLogger("who_icd_mcp")


load_dotenv()

mcp = FastMCP("who-icd11")

TOKEN_URL = "https://icdaccessmanagement.who.int/connect/token"
API_BASE = "https://id.who.int"
TIMEOUT = 20

CLIENT_ID = os.getenv("WHO_ICD_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("WHO_ICD_CLIENT_SECRET", "").strip()
RELEASE = os.getenv("WHO_ICD_RELEASE", "2025-01").strip()


def to_json(data):
    return json.dumps(data, indent=2)


def get_access_token():
    if not CLIENT_ID or not CLIENT_SECRET:
        return None, {
            "error": (
                "WHO ICD API credentials are missing. "
                "Set WHO_ICD_CLIENT_ID and WHO_ICD_CLIENT_SECRET "
                "in your local .env file."
            )
        }

    try:
        response = requests.post(
            TOKEN_URL,
            auth=(CLIENT_ID, CLIENT_SECRET),
            data={
                "grant_type": "client_credentials",
                "scope": "icdapi_access",
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        token = response.json().get("access_token")

        if not token:
            return None, {"error": "WHO did not return an access token."}

        return token, None

    except requests.RequestException as exc:
        return None, {"error": request_failure("WHO authentication", exc, logger)}

    except ValueError:
        return None, {"error": "WHO returned an invalid token response."}


def who_get(url, params=None):
    token, error = get_access_token()

    if error:
        return error

    try:
        response = requests.get(
            url,
            params=params,
            headers={
                "Authorization": f"Bearer {token}",
                "API-Version": "v2",
                "Accept": "application/json",
                "Accept-Language": "en",
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    except requests.Timeout:
        return {"error": "WHO ICD API request timed out."}

    except requests.RequestException as exc:
        return {"error": request_failure("WHO ICD API", exc, logger)}

    except ValueError:
        return {"error": "WHO returned invalid JSON."}


@mcp.tool()
def search_icd11(search_term: str):
    """Search the WHO ICD-11 MMS classification."""

    term = search_term.strip()

    if not term:
        return to_json({"error": "Search term is required."})

    if len(term) > 200:
        return to_json({"error": "Search term is too long."})

    url = (
        f"{API_BASE}/icd/release/11/{RELEASE}/mms/search"
    )

    data = who_get(
        url,
        params={
            "q": term,
            "useFlexisearch": "true",
            "flatResults": "true",
        },
    )

    if data.get("error"):
        return to_json(data)

    entities = data.get("destinationEntities", []) or []

    results = []

    for item in entities[:20]:
        results.append({
            "id": item.get("id"),
            "title": item.get("title"),
            "the_code": item.get("theCode"),
            "url": item.get("id"),
        })

    return to_json({
        "query": term,
        "release": RELEASE,
        "result_count": len(results),
        "results": results,
        "source": "WHO ICD-11",
        "disclaimer": (
            "Classification search results are informational. "
            "A qualified professional must confirm code selection."
        ),
    })


@mcp.tool()
def get_icd11_code_info(code: str):
    """Find the ICD-11 MMS entity (stemId) for a code such as 5A11."""

    code = code.strip().upper()

    if not re.fullmatch(r"[0-9A-Z]{4}(?:\.[0-9A-Z]{1,2})?", code):
        return to_json({"error": "Not an ICD-11 code."})

    return to_json(
        who_get(f"{API_BASE}/icd/release/11/{RELEASE}/mms/codeinfo/{code}")
    )


@mcp.tool()
def get_icd11_entity(entity_uri: str):
    """Retrieve a WHO ICD-11 entity using its URI from a search result."""

    uri = entity_uri.strip()

    if not uri:
        return to_json({"error": "Entity URI is required."})

    parsed = urlparse(uri)

    # codeinfo returns stemIds as http://id.who.int/...; they are fetched
    # over HTTPS. Only id.who.int is accepted.
    if parsed.scheme not in ("http", "https") or parsed.netloc != "id.who.int":
        return to_json({
            "error": (
                "Only entity URLs from id.who.int are accepted."
            )
        })

    if not parsed.path.startswith(("/icd/entity/", "/icd/release/11/")):
        return to_json({
            "error": "The URI is not a supported ICD entity URL."
        })

    data = who_get(f"{API_BASE}{parsed.path}")

    if "error" in data:
        return to_json(data)

    return to_json({
        "source": "WHO ICD-11",
        "entity": data,
        "disclaimer": (
            "Verify the classification release and coding context "
            "before using a code in a clinical record."
        ),
    })


if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")