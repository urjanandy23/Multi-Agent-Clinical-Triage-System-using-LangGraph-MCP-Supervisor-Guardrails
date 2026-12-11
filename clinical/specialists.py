"""Drug safety, medication, health and ICD agents, and specialist_orchestrator."""

import asyncio
import json
import re
import html

from clinical import core
from clinical.core import (
    ClinicalState,
    _request_id_var,
    is_service_error,
    logger,
    parse_tool_json,
)
from clinical.router import (
    base_ingredient,
    extract_medication_name,
    extract_medication_pair,
    known_medicine_names,
)
from clinical.appointments import hospital_agent
from clinical.answer import _truncate, retrieved_source_max_chars


async def is_validated_medicine(name: str) -> bool:
    """Known locally, or exactly one RxNorm ingredient matches it.

    A failed or ambiguous lookup counts as not validated, so the user is
    asked to clarify rather than shown a check on a guessed name.
    """

    if name in known_medicine_names():
        return True

    result = await core.call_mcp_tool(
        "rxnorm", "get_rxnorm_drug_details", {"medication_name": name}
    )
    data = parse_tool_json(result)

    return isinstance(data, dict) and data.get("status") == "verified"


async def drug_safety_agent(state: ClinicalState) -> dict:
    """Check a specific medication pair against the demonstration dataset."""

    text = state.get("normalized_input", "").strip()

    pair = extract_medication_pair(text)

    if not pair:
        return {
            "drug_safety_result": (
                "I could not reliably identify both medication names. "
                "Please provide the two medicine names."
            ),
            "specialist_errors": [],
        }

    drug_a, drug_b = pair

    for name in pair:
        if not await is_validated_medicine(name):
            return {
                "drug_safety_result": (
                    f"I could not recognise '{name}' as a medicine name. "
                    "Please check the spelling or give the generic name "
                    "of the medicine."
                ),
                "specialist_errors": [],
            }

    result = await core.call_mcp_tool(
        "drug_safety",
        "check_drug_interaction",
        {
            "drug_a": drug_a,
            "drug_b": drug_b,
        },
    )

    errors = []

    if is_service_error(result):
        errors.append("drug_safety_agent: " + result)

        return {
            "drug_safety_result": (
                "The drug interaction service is currently unavailable. "
                "The medication combination could not be checked."
            ),
            "specialist_errors": errors,
        }

    try:
        interaction_data = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        errors.append(
            "drug_safety_agent: Invalid interaction response."
        )

        return {
            "drug_safety_result": (
                "The interaction service returned an unreadable result. "
                "The medication combination could not be verified."
            ),
            "specialist_errors": errors,
        }

    if interaction_data.get("interaction_found"):
        severity = interaction_data.get(
            "severity", "Not specified"
        ).capitalize()

        drug_safety_result = (
            "DRUG INTERACTION ASSESSMENT\n\n"
            f"Medications: {drug_a.capitalize()} + "
            f"{drug_b.capitalize()}\n"
            "Interaction detected: Yes\n"
            f"Severity: {severity}\n\n"
            "Potential Risks:\n"
            f"{interaction_data.get('description', 'No description available.')}\n\n"
            "Recommendation:\n"
            f"{interaction_data.get('recommendation', 'Consult a qualified healthcare professional.')}\n\n"
            f"Source: {interaction_data.get('source', 'Local demonstration dataset')}\n\n"
            "Clinical Disclaimer:\n"
            "This is a limited demonstration dataset, not a validated "
            "clinical drug-interaction reference. Clinical significance "
            "may depend on dose, formulation, timing and patient factors. "
            "Consult a qualified doctor or pharmacist."
        )

    else:
        drug_safety_result = (
            "DRUG INTERACTION ASSESSMENT\n\n"
            f"Medications: {drug_a.capitalize()} + "
            f"{drug_b.capitalize()}\n"
            "Matching interaction: Not found in the local dataset.\n\n"
            "This does not establish that the medication combination "
            "is safe. The dataset is limited and is not a validated "
            "clinical reference.\n\n"
            "Recommendation:\n"
            "Consult a qualified doctor or pharmacist before combining "
            "medications."
        )

    return {
        "drug_safety_result": drug_safety_result,
        "specialist_errors": errors,
    }


async def medication_information_agent(
    state: ClinicalState,
) -> dict:
    """Retrieve medication identification and official patient information."""

    text = (
        state.get("normalized_input")
        or state.get("user_input")
        or ""
    ).strip()

    medication = extract_medication_name(text)

    if not medication:
        return {
            "medication_info_result": (
                "Please provide the medication name you want to look up."
            ),
            "specialist_errors": [],
        }

    errors = []

    def parse_tool_result(value):
        """Safely convert MCP tool output into a dictionary."""

        if isinstance(value, dict):
            if isinstance(value.get("text"), str):
                return parse_tool_result(value["text"])

            return value

        if isinstance(value, list):
            for item in value:
                parsed = parse_tool_result(item)
                if parsed:
                    return parsed
            return {}

        if isinstance(value, str):
            value = value.strip()

            if not value:
                return {}

            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return {}

            return parse_tool_result(parsed)

        return {}

    def get_section_items(data, section_name):
        """Return only valid, non-empty text items from a section."""

        section_data = data.get("sections", {})

        if not isinstance(section_data, dict):
            return []

        items = section_data.get(section_name, [])

        if not isinstance(items, list):
            return []

        return [
            str(item).strip()
            for item in items
            if isinstance(item, str) and item.strip()
        ]

    sections = [
        f"Medication: {medication.title()}",
    ]

    try:
        rxnorm_result = await core.call_mcp_tool(
            "rxnorm",
            "get_rxnorm_drug_details",
            {"medication_name": medication},
        )

        if is_service_error(rxnorm_result):
            errors.append(
                "RxNorm service: " + str(rxnorm_result)
            )
            rxnorm_data = {}
        else:
            rxnorm_data = parse_tool_result(rxnorm_result)

    except Exception:
        logger.exception("RxNorm lookup failed (request_id=%s)",
                         _request_id_var.get())
        rxnorm_data = {}
        errors.append("RxNorm service error")

    
    ingredients = rxnorm_data.get("ingredients", [])

    if not isinstance(ingredients, list):
        ingredients = []

    valid_ingredients = [
        item
        for item in ingredients
        if isinstance(item, dict)
        and str(item.get("rxcui", "")).isdigit()
        and str(item.get("name", "")).strip()
    ]

    rxnorm_status = rxnorm_data.get("status", "not_found")

    # Never select the first result when identification is uncertain.
    if rxnorm_status != "verified" or len(valid_ingredients) != 1:
        sections.append("\nMEDICATION IDENTIFICATION")

        if rxnorm_status == "ambiguous":
            sections.append(
                "Multiple possible medication ingredients were found. "
                "Please clarify the exact medicine or brand."
            )

        elif rxnorm_status == "needs_review":
            sections.append(
                "The medication could not be reliably identified."
            )

            suggestions = rxnorm_data.get("suggestions", [])

            if suggestions:
                sections.append("Possible matches for manual review:")

                for suggestion in suggestions[:5]:
                    if isinstance(suggestion, dict):
                        sections.append(
                            "- " + str(suggestion.get("name", ""))
                        )

        elif rxnorm_status == "service_error":
            sections.append(
                "The RxNorm service could not complete the medication "
                "identification. Please try again later."
            )

        else:
            sections.append(
                "No reliable RxNorm ingredient match was found. "
                "Check the medication name and try again."
            )

        sections.append(
            "\nSAFETY LIMITATION\n"
            "Medication-specific information was not retrieved because "
            "the medication could not be reliably identified. "
            "Do not use approximate suggestions as confirmed matches."
        )

        return {
            "medication_info_result": "\n".join(sections),
            "specialist_errors": errors,
        }

    ingredient = valid_ingredients[0]

    rxcui = str(ingredient["rxcui"])

    sections.append("\nMEDICATION IDENTIFICATION")
    sections.append(
        f"- Generic ingredient: {ingredient['name']}\n"
        f"- RxNorm identifier: {rxcui}"
    )


    medlineplus_data = {}

    if rxcui:
        try:
            medlineplus_result = await core.call_mcp_tool(
                "medlineplus",
                "get_medlineplus_drug_details",
                {
                    "rxcui": rxcui,
                    "medication_name": medication,
                },
            )

            if is_service_error(medlineplus_result):
                errors.append(
                    "MedlinePlus service: "
                    + str(medlineplus_result)
                )
            else:
                medlineplus_data = parse_tool_result(
                    medlineplus_result
                )

        except Exception:
            logger.exception("MedlinePlus retrieval failed (request_id=%s)",
                             _request_id_var.get())
            errors.append("MedlinePlus retrieval error")

    else:
        errors.append(
            "MedlinePlus information was not retrieved because "
            "RxNorm did not provide a valid RxCUI."
        )
    
    
    fda_data = {}

    try:
        fda_result = await core.call_mcp_tool(
            "openfda",
            "search_fda_drug_labels",
            {
                "drug_name": str(ingredient["name"]),
                "limit": 5,
            },
        )

        if is_service_error(fda_result):
            errors.append("openFDA service: " + str(fda_result))
        else:
            fda_data = parse_tool_result(fda_result)

    except Exception:
        logger.exception("openFDA retrieval failed (request_id=%s)",
                         _request_id_var.get())
        errors.append("openFDA retrieval error")

    def cap_source(start: int) -> None:
        # One source's lines, capped on their own, so a long FDA label
        # cannot push the MedlinePlus facts out of the prompt.
        sections[start:] = [_truncate("\n".join(sections[start:]),
                                      retrieved_source_max_chars())]

    fda_start = len(sections)
    sections.append("\nUS FDA PRODUCT-LABEL INFORMATION")

    if fda_data.get("error"):
        sections.append(
            "FDA label information could not be retrieved: "
            + str(fda_data["error"])
        )

    else:
        fda_records = fda_data.get("results", [])

        if not isinstance(fda_records, list):
            fda_records = []

        total_matches = fda_data.get("total_matches", 0)
        returned_count = fda_data.get(
            "returned_count",
            len(fda_records),
        )

        sections.append(
            f"- Total FDA search matches reported by openFDA: "
            f"{total_matches}"
        )

        sections.append(
            f"- FDA records actually returned: {returned_count}"
        )

        if not fda_records:
            sections.append(
                "No matching FDA substance records were returned. "
                "This does not mean that the medication has no warnings "
                "or interactions."
            )

        else:
            requested_ingredient = str(
                ingredient.get("name", "")
            ).strip()

            def normalize_ingredient_name(value):
                """Normalize names for exact text comparison only."""

                return "".join(
                    char.lower()
                    for char in str(value)
                    if char.isalnum()
                )

            requested_normalized = normalize_ingredient_name(
                requested_ingredient
            )

            single_ingredient_records = []
            combination_records = []
            unverified_records = []

            for record in fda_records:
                if not isinstance(record, dict):
                    continue

                substance_names = record.get("substance_name", [])

                if isinstance(substance_names, str):
                    substance_names = [substance_names]

                if not isinstance(substance_names, list):
                    unverified_records.append(record)
                    continue

                clean_substances = list(dict.fromkeys(
                    str(name).strip()
                    for name in substance_names
                    if isinstance(name, str) and name.strip()
                ))

                if not clean_substances:
                    unverified_records.append(record)
                    continue

                normalized_substances = {
                    normalize_ingredient_name(base_ingredient(name))
                    for name in clean_substances
                }

                # Exact normalized name comparison after dropping salt
                # words; no substring matching.
                if requested_normalized not in normalized_substances:
                    continue

                if len(normalized_substances) > 1:
                    combination_records.append(record)
                else:
                    single_ingredient_records.append(record)

            sections.append(
                f"- Exact structured single-ingredient matches "
                f"among returned records: "
                f"{len(single_ingredient_records)}"
            )

            sections.append(
                f"- Exact structured combination-product matches "
                f"among returned records: "
                f"{len(combination_records)}"
            )

            sections.append(
                f"- Records without sufficient structured ingredient "
                f"information: {len(unverified_records)}"
            )

            classified_records = [
                (record, "SINGLE-INGREDIENT PRODUCT")
                for record in single_ingredient_records
            ] + [
                (record, "COMBINATION PRODUCT")
                for record in combination_records
            ]

            if not classified_records:
                sections.append(
                    "No returned FDA record could be confirmed as an "
                    "exact structured ingredient-name match. "
                    "This does not establish that no relevant FDA "
                    "label exists."
                )

            else:
                for index, (record, match_type) in enumerate(
                    classified_records[:3],
                    start=1,
                ):
                    sections.append(
                        f"\nFDA label record {index} — {match_type}"
                    )

                    for label, field_name in [
                        ("Active substances", "substance_name"),
                        ("Brand", "brand_name"),
                        ("Generic name", "generic_name"),
                        ("Manufacturer", "manufacturer"),
                    ]:
                        values = record.get(field_name, [])

                        if isinstance(values, str):
                            values = [values]

                        if isinstance(values, list) and values:
                            sections.append(
                                f"- {label}: "
                                + ", ".join(
                                    str(value)
                                    for value in values[:5]
                                )
                            )

                    for field_name, heading in [
                        ("boxed_warning", "Boxed warning"),
                        ("warnings", "Warnings"),
                        (
                            "warnings_and_cautions",
                            "Warnings and cautions",
                        ),
                        ("contraindications", "Contraindications"),
                        ("drug_interactions", "Drug interactions"),
                        ("adverse_reactions", "Adverse reactions"),
                    ]:
                        values = record.get(field_name, [])

                        if isinstance(values, str):
                            values = [values]

                        if not isinstance(values, list):
                            continue

                        clean_values = [
                            str(value).strip()
                            for value in values
                            if str(value).strip()
                        ]

                        if clean_values:
                            sections.append(f"{heading}:")

                            for value in clean_values[:2]:
                                sections.append("- " + value[:1500])

                    if match_type == "COMBINATION PRODUCT":
                        sections.append(
                            "IMPORTANT: This label covers a product "
                            "containing multiple structured substances. "
                            "Its warnings and interactions must not be "
                            "assumed to apply identically to the "
                            "requested ingredient when used alone."
                        )

            sections.append(
                "\nFDA INGREDIENT-MATCHING LIMITATION\n"
                "Ingredient matching uses exact normalized text "
                "comparison against the FDA structured substance names. "
                "A salt form (for example metformin hydrochloride) is "
                "matched to its base ingredient; this does not establish "
                "equivalence between formulations. Records that "
                "cannot be verified from structured ingredient data "
                "are not classified as confirmed matches."
            )

            sections.append(
                "\nFDA RESULT-COUNT LIMITATION\n"
                "The total FDA match count is the count reported by "
                "openFDA for the search query. Single-ingredient and "
                "combination-product counts above describe only the "
                "records actually returned, not every matching FDA "
                "label."
            )

            sections.append(
                "\nFDA SOURCE LIMITATION\n"
                "These are US FDA-submitted product-label records. "
                "Different products may have different labels, and "
                "some records or sections may be unavailable. "
                "This lookup is not a complete medication interaction "
                "checker and must not be used alone to make treatment "
                "decisions."
            )

    cap_source(fda_start)
    medlineplus_start = len(sections)
    sections.append("\nMEDLINEPLUS PATIENT INFORMATION")

    if medlineplus_data.get("error"):
        errors.append(
            "MedlinePlus page retrieval: "
            + str(medlineplus_data["error"])
        )

    summary = str(
        medlineplus_data.get("summary", "")
    ).strip()

    page_url = str(
        medlineplus_data.get("url", "")
    ).strip()

    page_title = str(
        medlineplus_data.get(
            "medication",
            medication.title(),
        )
    ).strip()

    if summary:
        sections.append(f"- Information: {summary}")

    if page_url:
        sections.append(
            f"- Official patient information: {page_title}\n"
            f"- Source: {page_url}"
        )

    side_effects = get_section_items(
        medlineplus_data,
        "side_effects",
    )

    precautions = get_section_items(
        medlineplus_data,
        "precautions",
    )

    overdose = get_section_items(
        medlineplus_data,
        "overdose",
    )

    how_to_use = get_section_items(
        medlineplus_data,
        "how_to_use",
    )

    if side_effects:
        sections.append(
            "\nPOSSIBLE SIDE EFFECTS AND WARNING SIGNS"
        )

        for item in side_effects:
            sections.append("- " + item)

        sections.append(
            "Note: These are possible side effects and warning signs "
            "listed by MedlinePlus. They should not all be interpreted "
            "as common side effects."
        )

    else:
        sections.append(
            "\nSIDE EFFECT INFORMATION\n"
            "A readable side-effect section was not retrieved."
        )

    if precautions:
        sections.append("\nPRECAUTIONS")

        for item in precautions:
            sections.append("- " + item)

    else:
        sections.append(
            "\nPRECAUTIONS\n"
            "A readable precautions section was not retrieved."
        )

    if how_to_use:
        sections.append("\nDIRECTIONS FOR SAFE USE")

        for item in how_to_use:
            sections.append("- " + item)

    if overdose:
        sections.append("\nOVERDOSE WARNING")

        for item in overdose:
            sections.append("- " + item)

    cap_source(medlineplus_start)

    sections.append(
        "\nCLINICAL LIMITATION\n"
        "The retrieved MedlinePlus information describes possible "
        "side effects, warnings, and precautions. It may not provide "
        "a complete list of common mild side effects. Serious warning "
        "signs must not be described as common reactions."
    )

    sections.append(
        "\nIMPORTANT SAFETY NOTE\n"
        "This result provides general medication information and is "
        "not a personalized prescription. Follow the package "
        "instructions or directions from a qualified healthcare "
        "professional. Check all other medicines for the same active "
        "ingredient to avoid accidental duplicate dosing. A suspected "
        "overdose requires immediate medical assessment, even if "
        "symptoms are not present."
    )

    sections.append(
        "\nSOURCES\n"
        "RxNorm medication identification, US FDA product labeling, "
        "and MedlinePlus official patient medication information."
    )

    return {
        "medication_info_result": "\n".join(sections),
        "specialist_errors": errors,
    }



async def health_information_agent(state: ClinicalState) -> dict:
    """Search MedlinePlus for relevant health topics."""

    raw_query = (
        state.get("normalized_input")
        or state.get("user_input")
        or ""
    ).strip()

    if not raw_query:
        return {
            "health_information_result": json.dumps({
                "status": "no_query",
                "result_count": 0,
                "results": [],
                "message": "No health question was provided.",
            }),
            "specialist_errors": [],
        }

    # Remove conversational words but retain medical topics.
    stop_words = {
        "i", "me", "my", "you", "your", "we", "the", "a", "an",
        "and", "or", "but", "is", "are", "was", "were", "be",
        "been", "being", "have", "has", "had", "having", "with",
        "for", "from", "to", "of", "in", "on", "at", "since",
        "what", "which", "who", "when", "where", "why", "how",
        "can", "could", "would", "should", "do", "does", "did",
        "tell", "please", "about", "experiencing", "feeling",
        "mild", "severe", "common", "symptom", "symptoms",
        "cause", "causes", "treatment", "treatments",
        "medicine", "medicines", "medication", "medications",
        "take", "taking", "yesterday", "today", "tomorrow",
        "day", "days", "week", "weeks", "month", "months",
        "side", "effects", "warning", "warnings", "sign", "signs",
        "early", "first", "possible", "usually", "often",
        "hello", "hi", "help", "diagnose", "diagnosis", "second", "one",
    }

    words = re.findall(r"[a-zA-Z][a-zA-Z'-]*", raw_query.lower())

    topics = list(dict.fromkeys(
        word for word in words
        if word not in stop_words and len(word) > 2
    ))


    search_queries = []

    asks_for_symptoms = bool(re.search(
        r"\b(symptom|symptoms|sign|signs|warning|warnings)\b",
        raw_query.lower(),
    ))

    if topics:
        topic_phrase = " ".join(topics)

        if asks_for_symptoms:
            search_queries.append(f"{topic_phrase} symptoms")

        search_queries.append(topic_phrase)
        search_queries.extend(topics)

    search_queries = list(dict.fromkeys(search_queries))[:3]


    errors = []
    relevant_results = []
    seen_urls = set()

    for query in search_queries:
        try:
            result = await core.call_mcp_tool(
                "medlineplus",
                "search_health_topics",
                {"query": query},
            )

            if is_service_error(result):
                raise RuntimeError(str(result))

            if isinstance(result, dict):
                parsed = result

                if isinstance(result.get("text"), str):
                    parsed = json.loads(result["text"])

            elif isinstance(result, str):
                parsed = json.loads(result)

            elif isinstance(result, list):
                text_items = [
                    item.get("text", "")
                    for item in result
                    if isinstance(item, dict) and item.get("text")
                ]
                parsed = json.loads(text_items[0]) if text_items else {}

            else:
                parsed = {}

            if not isinstance(parsed, dict):
                raise ValueError("Unexpected MedlinePlus response format.")

            if parsed.get("error"):
                raise RuntimeError(str(parsed["error"]))

            articles = parsed.get("results", [])

            if not isinstance(articles, list):
                raise ValueError("MedlinePlus returned an invalid article list.")

            added_for_query = 0

            for article in articles:
                if not isinstance(article, dict):
                    continue

                url = str(article.get("url", "")).strip()

                if not url.startswith("https://medlineplus.gov/"):
                    continue

                if url in seen_urls:
                    continue

                raw_title = str(article.get("title", ""))
                title = html.unescape(re.sub(r"<[^>]*>", " ", raw_title))
                title = " ".join(title.split())

                if not title:
                    continue

                summary = html.unescape(re.sub(
                    r"<[^>]*>",
                    " ",
                    str(article.get("summary", "")),
                ))
                summary = " ".join(summary.split())

                # The title must share a word with the query, or carry
                # MedlinePlus's match highlight (a synonym: "hypertension"
                # -> "High Blood Pressure"). A word in the summary alone
                # lets in unrelated pages (Flu Shot for "headache fever").
                if 'class="qt' not in raw_title and not any(
                    re.search(rf"\b{re.escape(word)}\b", title.lower())
                    for word in query.split()
                ):
                    continue

                seen_urls.add(url)

                relevant_results.append({
                    "title": title,
                    "url": url,
                    "summary": summary,
                    "source": "MedlinePlus.gov",
                    "search_topic": query,
                })

                added_for_query += 1

                if added_for_query >= 2 or len(relevant_results) >= 5:
                    break

            if len(relevant_results) >= 5:
                break

        except Exception:
            logger.exception("MedlinePlus search failed (request_id=%s)",
                             _request_id_var.get())
            errors.append(f"MedlinePlus search for '{query}' failed")

    # The articles share the per-source cap equally.
    for item in relevant_results:
        item["summary"] = _truncate(
            item["summary"],
            retrieved_source_max_chars() // len(relevant_results),
        )

    if relevant_results:
        status = "results_found"
        message = (
            "MedlinePlus returned health-topic articles matching "
            "the requested search topics. These are educational "
            "sources, not a diagnosis."
        )

    elif errors:
        status = "service_error"
        message = (
            "MedlinePlus could not complete the health-topic searches. "
            "Please try again later."
        )

    else:
        status = "no_results"
        message = (
            "MedlinePlus did not return usable articles matching "
            "the requested health topics."
        )

    response_data = {
        "status": status,
        "original_question": raw_query,
        "searched_topics": search_queries,
        "result_count": len(relevant_results),
        "results": relevant_results,
        "source": "MedlinePlus.gov",
        "message": message,
        "disclaimer": (
            "Educational health information, not a diagnosis or a "
            "substitute for advice from a qualified healthcare professional."
        ),
    }

    return {
        "health_information_result": json.dumps(
            response_data,
            indent=2,
            ensure_ascii=False,
        ),
        "specialist_errors": errors,
    }



ICD_CODE_PATTERN = re.compile(
    r"\b[0-9A-Z][A-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,2})?\b", re.IGNORECASE
)


async def icd_information_agent(state: ClinicalState) -> dict:
    """Search the WHO ICD-11 classification service."""

    text = state.get("normalized_input", "").strip()

    # A code ("5A11"): look it up directly; WHO search is text-only.
    code = ICD_CODE_PATTERN.search(text)

    if code:
        info = parse_tool_json(await core.call_mcp_tool(
            "who_icd", "get_icd11_code_info", {"code": code.group(0).upper()}
        ))

        if isinstance(info, dict) and info.get("stemId"):
            result = await core.call_mcp_tool(
                "who_icd", "get_icd11_entity", {"entity_uri": info["stemId"]}
            )
            return {
                "icd_information_result": result,
                "specialist_errors": (
                    ["WHO ICD-11 service: " + result]
                    if is_service_error(result) else []
                ),
            }

    search_term = re.sub(
        r"\b(icd-?11|icd|code|classification|diagnosis)\b",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip(" ?.,:")

    if not search_term:
        search_term = text

    result = await core.call_mcp_tool(
        "who_icd",
        "search_icd11",
        {
            "search_term": search_term,
        },
    )

    errors = []

    if is_service_error(result):
        errors.append("WHO ICD-11 service: " + result)

    return {
        "icd_information_result": result,
        "specialist_errors": errors,
    }


SPECIALIST_FUNCTIONS = {
    "hospital_agent": hospital_agent,
    "drug_safety_agent": drug_safety_agent,
    "medication_information_agent": medication_information_agent,
    "health_information_agent": health_information_agent,
    "icd_information_agent": icd_information_agent,
}


async def specialist_orchestrator(state: ClinicalState) -> dict:
    """Execute selected specialist agents concurrently."""

    selected_agents = state.get("selected_agents", [])

    if not selected_agents:
        selected_agents = ["health_information_agent"]

    async def run_one_specialist(agent_name: str):
        agent_function = SPECIALIST_FUNCTIONS.get(agent_name)

        if agent_function is None:
            return (
                agent_name,
                {},
                [f"Unknown specialist: {agent_name}"],
            )

        try:
            result = await agent_function(state)
            result = dict(result)

            errors = result.pop("specialist_errors", [])

            return agent_name, result, errors

        except Exception:
            # Isolated per specialist; details only in the server log.
            logger.exception("%s failed (request_id=%s)",
                             agent_name, _request_id_var.get())
            return agent_name, {}, [f"{agent_name} failed"]

    # Specialists run concurrently with asyncio.gather inside this one node
    # rather than as LangGraph Send fan-out: ClinicalState has no reducers,
    # so parallel branches writing the same keys (specialist_errors,
    # workflow_status) would conflict, and run_one_specialist keeps each
    # specialist's exception isolated from the others.
    results = await asyncio.gather(
        *[
            run_one_specialist(agent_name)
            for agent_name in selected_agents
        ]
    )

    combined_updates = {}
    specialist_errors = []
    specialist_statuses = []

    for agent_name, result, errors in results:
        # Specialists report their status in a structured field; the
        # orchestrator never inspects user-facing text.
        status = result.pop("workflow_status", None)

        if status:
            specialist_statuses.append(status)

        combined_updates.update(result)
        specialist_errors.extend(errors)

    combined_updates["specialist_errors"] = specialist_errors

    if "awaiting_confirmation" in specialist_statuses:
        combined_updates["workflow_status"] = "awaiting_confirmation"

    elif specialist_errors:
        combined_updates["workflow_status"] = (
            "specialists_completed_with_errors"
        )

    elif "awaiting_details" in specialist_statuses:
        combined_updates["workflow_status"] = "awaiting_details"

    else:
        combined_updates["workflow_status"] = "specialists_completed"

    return combined_updates
