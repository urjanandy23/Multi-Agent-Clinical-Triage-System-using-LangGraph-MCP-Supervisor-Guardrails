
import asyncio

from clinical_backend import (
    detect_emergency,
    input_guardrail,
    supervisor_agent,
    route_to_specialist,
    clinical_graph,
)


async def main():
    print("=" * 55)
    print("CLINICAL LANGGRAPH BACKEND TEST")
    print("=" * 55)

    # Test 1: Graph construction
    assert clinical_graph is not None
    print("[PASS] Clinical LangGraph compiled successfully.")

    # Test 2: Emergency detection
    emergency, reason = detect_emergency(
        "I am having severe chest pain"
    )

    assert emergency is True
    assert reason
    print("[PASS] Emergency keyword detection.")

    # Test 3: Normal request
    emergency, reason = detect_emergency(
        "I want information about skin care"
    )

    assert emergency is False
    print("[PASS] Normal input is not flagged as an emergency.")

    # Test 4: Empty input guardrail
    result = await input_guardrail({
        "user_input": "",
    })

    assert result["guardrail_allowed"] is False
    print("[PASS] Empty input is blocked.")

    # Test 5: Emergency guardrail
    result = await input_guardrail({
        "user_input": "I have difficulty breathing",
    })

    assert result["emergency_detected"] is True
    assert "112" in result["final_answer"]
    print("[PASS] Emergency warning is generated.")

    # Test 6: Supervisor routing
    result = await supervisor_agent({
        "normalized_input": "Check drug interaction between medicines",
    })

    assert result["intent"] == "drug_safety"
    assert route_to_specialist(result) == "drug_safety"
    print("[PASS] Drug safety supervisor routing.")

    # Test 7: Hospital routing
    result = await supervisor_agent({
        "normalized_input": "Find a hospital near Bhopal",
    })

    assert result["intent"] == "hospital"
    assert route_to_specialist(result) == "hospital"
    print("[PASS] Hospital supervisor routing.")

    # Test 8: Medication information routing
    result = await supervisor_agent({
        "normalized_input": "Show me medication information",
    })

    assert result["intent"] == "medication_information"
    assert route_to_specialist(result) == "medication_information"
    print("[PASS] Medication information supervisor routing.")

    # Test 9: ICD routing
    result = await supervisor_agent({
        "normalized_input": "Search ICD-11 classification code",
    })

    assert result["intent"] == "icd_information"
    assert route_to_specialist(result) == "icd_information"
    print("[PASS] ICD supervisor routing.")

    # Test 10: General health routing
    result = await supervisor_agent({
        "normalized_input": "Find information about diabetes",
    })

    assert result["intent"] == "health_information"
    assert route_to_specialist(result) == "health_information"
    print("[PASS] General health supervisor routing.")

    print()
    print("=" * 55)
    print("ALL CLINICAL BACKEND TESTS PASSED")
    print("=" * 55)


if __name__ == "__main__":
    asyncio.run(main())
