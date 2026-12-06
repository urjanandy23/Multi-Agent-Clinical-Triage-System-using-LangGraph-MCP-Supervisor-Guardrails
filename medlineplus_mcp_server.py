
import json
import logging
import xml.etree.ElementTree as ET

import requests
from html.parser import HTMLParser
from mcp.server.fastmcp import FastMCP

from safe_logging import configure_logging

logger = logging.getLogger("medlineplus_mcp")



mcp = FastMCP("medlineplus-health-information")

BASE_URL = "https://wsearch.nlm.nih.gov/ws/query"
TIMEOUT = 15
MAX_RESULTS = 10


def to_json(data):
    return json.dumps(data, indent=2, ensure_ascii=False)


@mcp.tool()
def search_health_topics(query: str, language: str = "en"):
    """Search MedlinePlus health topics in English or Spanish."""

    term = query.strip()

    if not term:
        return to_json({
            "error": "Search query is required."
        })

    if len(term) > 200:
        return to_json({
            "error": "Search query is too long."
        })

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
            headers={
                "User-Agent": "ClinicalTriageAssistant/1.0"
            },
        )

        response.raise_for_status()

        root = ET.fromstring(response.content)

    except requests.Timeout:
        return to_json({
            "error": "MedlinePlus request timed out."
        })

    except requests.RequestException:
        return to_json({
            "error": "Unable to connect to MedlinePlus."
        })

    except ET.ParseError:
        return to_json({
            "error": "MedlinePlus returned invalid XML."
        })

    results = []
    seen_urls = set()

    for document in root.findall(".//document"):

        url = document.attrib.get("url", "").strip()

        title = ""
        summary = ""

        for content in document.findall("content"):

            content_name = content.attrib.get("name", "")

            if content_name == "title":
                title = "".join(
                    content.itertext()
                ).strip()

            elif content_name == "FullSummary":
                summary = "".join(
                    content.itertext()
                ).strip()

        # Ignore empty URLs and duplicate articles.
        if not url or url in seen_urls:
            continue

        seen_urls.add(url)

        results.append({
            "title": title,
            "url": url,
            "summary": summary[:5000],
            "source": "MedlinePlus",
        })

        if len(results) >= MAX_RESULTS:
            break

    return to_json({
        "query": term,
        "language": language,
        "result_count": len(results),
        "results": results,
        "source": "MedlinePlus.gov",
        "disclaimer": (
            "Educational health information. It is not a diagnosis "
            "or a substitute for professional medical advice."
        ),
    })


@mcp.tool()
def get_medlineplus_drug_information(
    rxcui: str,
    medication_name: str = "",
):
    """Find official MedlinePlus medication information using an RxCUI."""

    code = str(rxcui).strip()
    name = medication_name.strip()

    if not code.isdigit():
        return to_json({
            "error": "A valid RxNorm identifier is required."
        })

    try:
        response = requests.get(
            "https://connect.medlineplus.gov/service",
            params={
                "mainSearchCriteria.v.cs": "2.16.840.1.113883.6.88",
                "mainSearchCriteria.v.c": code,
                "mainSearchCriteria.v.dn": name,
                "informationRecipient.languageCode.c": "en",
                "knowledgeResponseType": "application/json",
            },
            timeout=TIMEOUT,
            headers={
                "User-Agent": "ClinicalTriageAssistant/1.0"
            },
        )

        response.raise_for_status()
        payload = response.json()

    except requests.Timeout:
        return to_json({
            "error": "MedlinePlus medication lookup timed out."
        })

    except requests.RequestException:
        return to_json({
            "error": "Unable to connect to MedlinePlus Connect."
        })

    except ValueError:
        return to_json({
            "error": "MedlinePlus returned invalid JSON."
        })

    feed = payload.get("feed", {})
    entries = feed.get("entry", [])

    if isinstance(entries, dict):
        entries = [entries]

    results = []

    for entry in entries:

        title = entry.get("title", {})
        title = title.get("_value", "") if isinstance(title, dict) else ""

        summary = entry.get("summary", {})
        summary = (
            summary.get("_value", "")
            if isinstance(summary, dict)
            else ""
        )

        links = entry.get("link", [])

        if isinstance(links, dict):
            links = [links]

        url = ""

        for link in links:
            if link.get("rel") == "alternate":
                url = link.get("href", "")
                break

        if not url or not url.startswith("https://medlineplus.gov/"):
            continue

        results.append({
            "title": title,
            "url": url,
            "summary": summary,
            "source": "MedlinePlus.gov",
        })

    return to_json({
        "query": name,
        "rxcui": code,
        "result_count": len(results),
        "results": results,
        "source": "MedlinePlus.gov",
        "disclaimer": (
            "MedlinePlus Connect provides links to official medication "
            "information. Consult the linked page for full details."
        ),
    })




class MedlinePlusSectionParser(HTMLParser):
    """Extract text under the relevant MedlinePlus medication headings."""

    def __init__(self):
        super().__init__()
        self.current_section = None
        self.active_tag = None
        self.active_text = []
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4", "p", "li"):
            if self.active_tag is None:
                self.active_tag = tag
                self.active_text = []

    def handle_data(self, data):
        if self.active_tag is not None:
            value = data.strip()
            if value:
                self.active_text.append(value)

    def handle_endtag(self, tag):
        if self.active_tag != tag:
            return

        value = " ".join(self.active_text).strip()

        if value:
            if tag in ("h1", "h2", "h3", "h4"):
                heading = value.lower()

                # Reset the previous section whenever a new heading appears.
                self.current_section = None

                if "side effect" in heading:
                    self.current_section = "side_effects"

                elif (
                 "precaution" in heading
                or "before taking" in heading
                ):
                  self.current_section = "precautions"

                elif "how should this medicine be used" in heading:
                    self.current_section = "how_to_use"

                elif "overdose" in heading or "emergency" in heading:
                    self.current_section = "overdose"

            elif self.current_section:
                self.blocks.append({
                    "section": self.current_section,
                    "text": value,
                })

        self.active_tag = None
        self.active_text = []



@mcp.tool()
def get_medlineplus_drug_details(
    rxcui: str,
    medication_name: str = "",
) -> str:
    """Retrieve side effects and precautions from the official MedlinePlus page."""

    try:
        lookup_result = get_medlineplus_drug_information(
            rxcui,
            medication_name,
        )

        if isinstance(lookup_result, str):
            lookup_data = json.loads(lookup_result)
        elif isinstance(lookup_result, dict):
            lookup_data = lookup_result
        else:
            lookup_data = {}

        results = lookup_data.get("results", [])

        if not isinstance(results, list) or not results:
            return json.dumps({
                "error": "No MedlinePlus medication page was found.",
                "results": [],
            })

        canonical_name = medication_name.strip().lower()

        if canonical_name == "paracetamol":
            canonical_name = "acetaminophen"

        selected = None

        for item in results:
            if not isinstance(item, dict):
                continue

            if str(item.get("title", "")).strip().lower() == canonical_name:
                selected = item
                break

        if selected is None:
            selected = next(
                (
                    item for item in results
                    if isinstance(item, dict)
                ),
                None,
            )

        if not selected:
            return json.dumps({
                "error": "No usable MedlinePlus medication page was found.",
                "results": [],
            })

        page_url = str(selected.get("url", "")).strip()

        if not page_url.startswith(
            "https://medlineplus.gov/druginfo/meds/"
        ):
            return json.dumps({
                "error": "The returned page was not an approved MedlinePlus drug-information URL.",
                "results": [],
            })

        response = requests.get(
            page_url,
            timeout=20,
            headers={"User-Agent": "ClinicalTriageAgent/1.0"},
        )
        response.raise_for_status()

        parser = MedlinePlusSectionParser()
        parser.feed(response.text)

        sections = {
            "side_effects": [],
            "precautions": [],
            "overdose": [],
            "how_to_use": [],
        }

        for block in parser.blocks:
            section_name = block["section"]
            section_text = block["text"]

            if (
                section_name in sections
                and section_text not in sections[section_name]
            ):
                sections[section_name].append(section_text)

        return json.dumps({
            "medication": selected.get("title", medication_name),
            "summary": selected.get("summary", ""),
            "url": page_url,
            "sections": sections,
            "source": "MedlinePlus",
        })

    except Exception as exc:
        logger.warning("MedlinePlus page retrieval failed: %s",
                       type(exc).__name__)
        return json.dumps({
            "error": "MedlinePlus page retrieval failed.",
            "results": [],
        })


if __name__ == "__main__":
    configure_logging()
    mcp.run(transport="stdio")
