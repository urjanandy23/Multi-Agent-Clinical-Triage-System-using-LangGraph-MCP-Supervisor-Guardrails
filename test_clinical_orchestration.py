import asyncio

import clinical_backend as backend


# ---------------------------------------------------------
# TEST 1: SINGLE-AGENT ROUTING
# ---------------------------------------------------------

async def test_single_agent_routing():

    state = {
        "normalized_input": "What are the symptoms of diabetes?"
    }

    result = await backend.supervisor_agent(state)

    assert result["selected_agents"] == [
        "health_information_agent"
    ]

    assert result["intent"] == "health_information"

    print("PASS: Single-agent routing")


# ---------------------------------------------------------
# TEST 2: HOSPITAL + HEALTH ROUTING
# ---------------------------------------------------------

async def test_hospital_and_health_routing():

    state = {
        "normalized_input": (
            "Find a cardiologist and explain diabetes symptoms"
        )
    }

    result = await backend.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "hospital_agent" in selected

    assert "health_information_agent" in selected

    assert result["intent"] == "multi_intent"

    print("PASS: Hospital and health multi-agent routing")


# ---------------------------------------------------------
# TEST 3: MEDICATION + DRUG SAFETY ROUTING
# ---------------------------------------------------------

async def test_medication_and_drug_safety_routing():

    state = {
        "normalized_input": (
            "Give me medication information and check "
            "drug interactions"
        )
    }

    result = await backend.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "medication_information_agent" in selected

    assert "drug_safety_agent" in selected

    assert result["intent"] == "multi_intent"

    print("PASS: Medication and drug safety routing")


# ---------------------------------------------------------
# TEST 4: ICD + HEALTH ROUTING
# ---------------------------------------------------------

async def test_icd_and_health_routing():

    state = {
        "normalized_input": (
            "Explain diabetes symptoms and find its ICD-11 code"
        )
    }

    result = await backend.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "health_information_agent" in selected

    assert "icd_information_agent" in selected

    print("PASS: ICD and health multi-agent routing")


# ---------------------------------------------------------
# TEST 5: DEFAULT ROUTING
# ---------------------------------------------------------

async def test_default_routing():

    state = {
        "normalized_input": "Hello"
    }

    result = await backend.supervisor_agent(state)

    assert result["selected_agents"] == [
        "health_information_agent"
    ]

    print("PASS: Default health-information routing")


# ---------------------------------------------------------
# TEST 6: MULTI-AGENT ORCHESTRATION
# ---------------------------------------------------------

async def test_parallel_orchestration():

    original_functions = backend.SPECIALIST_FUNCTIONS.copy()

    async def fake_hospital_agent(state):
        await asyncio.sleep(0.01)

        return {
            "hospital_results": "Mock hospital results"
        }

    async def fake_health_agent(state):
        await asyncio.sleep(0.01)

        return {
            "health_information_result": "Mock health results"
        }

    try:
        backend.SPECIALIST_FUNCTIONS.clear()

        backend.SPECIALIST_FUNCTIONS.update({
            "hospital_agent": fake_hospital_agent,
            "health_information_agent": fake_health_agent,
        })

        state = {
            "normalized_input": "Find a doctor and explain diabetes",
            "selected_agents": [
                "hospital_agent",
                "health_information_agent",
            ],
        }

        result = await backend.specialist_orchestrator(state)

        assert result["hospital_results"] == (
            "Mock hospital results"
        )

        assert result["health_information_result"] == (
            "Mock health results"
        )

        assert result["specialist_errors"] == []

        assert result["workflow_status"] == (
            "specialists_completed"
        )

        print("PASS: Multiple specialists executed and results merged")

    finally:
        backend.SPECIALIST_FUNCTIONS.clear()

        backend.SPECIALIST_FUNCTIONS.update(
            original_functions
        )


# ---------------------------------------------------------
# TEST 7: SPECIALIST FAILURE IS ISOLATED
# ---------------------------------------------------------

async def test_specialist_failure_isolation():

    original_functions = backend.SPECIALIST_FUNCTIONS.copy()

    async def failing_hospital_agent(state):
        raise RuntimeError("Simulated hospital service failure")

    async def working_health_agent(state):
        return {
            "health_information_result": "Mock health result"
        }

    try:
        backend.SPECIALIST_FUNCTIONS.clear()

        backend.SPECIALIST_FUNCTIONS.update({
            "hospital_agent": failing_hospital_agent,
            "health_information_agent": working_health_agent,
        })

        state = {
            "normalized_input": "Find a doctor and explain diabetes",
            "selected_agents": [
                "hospital_agent",
                "health_information_agent",
            ],
        }

        result = await backend.specialist_orchestrator(state)

        assert result["health_information_result"] == (
            "Mock health result"
        )

        assert len(result["specialist_errors"]) == 1

        assert "hospital_agent failed" in (
            result["specialist_errors"][0]
        )

        print("PASS: One specialist failure does not stop another")

    finally:
        backend.SPECIALIST_FUNCTIONS.clear()

        backend.SPECIALIST_FUNCTIONS.update(
            original_functions
        )


# ---------------------------------------------------------
# RUN ALL TESTS
# ---------------------------------------------------------

async def main():

    await test_single_agent_routing()

    await test_hospital_and_health_routing()

    await test_medication_and_drug_safety_routing()

    await test_icd_and_health_routing()

    await test_default_routing()

    await test_parallel_orchestration()

    await test_specialist_failure_isolation()

    print("\nALL PHASE 8 ORCHESTRATION TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())