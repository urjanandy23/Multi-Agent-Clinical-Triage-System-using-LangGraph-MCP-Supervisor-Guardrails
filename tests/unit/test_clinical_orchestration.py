import asyncio

from clinical import router, specialists


async def test_single_agent_routing():

    state = {
        "normalized_input": "What are the symptoms of diabetes?"
    }

    result = await router.supervisor_agent(state)

    assert result["selected_agents"] == [
        "health_information_agent"
    ]

    assert result["intent"] == "health_information"

    print("PASS: Single-agent routing")


async def test_hospital_and_health_routing():

    state = {
        "normalized_input": (
            "Find a cardiologist and explain diabetes symptoms"
        )
    }

    result = await router.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "hospital_agent" in selected

    assert "health_information_agent" in selected

    assert result["intent"] == "multi_intent"

    print("PASS: Hospital and health multi-agent routing")


async def test_medication_and_drug_safety_routing():

    state = {
        "normalized_input": (
            "Give me medication information and check "
            "drug interactions"
        )
    }

    result = await router.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "medication_information_agent" in selected

    assert "drug_safety_agent" in selected

    assert result["intent"] == "multi_intent"

    print("PASS: Medication and drug safety routing")


async def test_icd_and_health_routing():

    state = {
        "normalized_input": (
            "Explain diabetes symptoms and find its ICD-11 code"
        )
    }

    result = await router.supervisor_agent(state)

    selected = result["selected_agents"]

    assert "health_information_agent" in selected

    assert "icd_information_agent" in selected

    print("PASS: ICD and health multi-agent routing")


async def test_default_routing():

    state = {
        "normalized_input": "Hello"
    }

    result = await router.supervisor_agent(state)

    assert result["selected_agents"] == [
        "health_information_agent"
    ]

    print("PASS: Default health-information routing")


async def test_parallel_orchestration():

    original_functions = specialists.SPECIALIST_FUNCTIONS.copy()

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
        specialists.SPECIALIST_FUNCTIONS.clear()

        specialists.SPECIALIST_FUNCTIONS.update({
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

        result = await specialists.specialist_orchestrator(state)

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
        specialists.SPECIALIST_FUNCTIONS.clear()

        specialists.SPECIALIST_FUNCTIONS.update(
            original_functions
        )


async def test_specialist_failure_isolation():

    original_functions = specialists.SPECIALIST_FUNCTIONS.copy()

    async def failing_hospital_agent(state):
        raise RuntimeError("Simulated hospital service failure")

    async def working_health_agent(state):
        return {
            "health_information_result": "Mock health result"
        }

    try:
        specialists.SPECIALIST_FUNCTIONS.clear()

        specialists.SPECIALIST_FUNCTIONS.update({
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

        result = await specialists.specialist_orchestrator(state)

        assert result["health_information_result"] == (
            "Mock health result"
        )

        assert len(result["specialist_errors"]) == 1

        assert "hospital_agent failed" in (
            result["specialist_errors"][0]
        )

        print("PASS: One specialist failure does not stop another")

    finally:
        specialists.SPECIALIST_FUNCTIONS.clear()

        specialists.SPECIALIST_FUNCTIONS.update(
            original_functions
        )


async def main():

    await test_single_agent_routing()

    await test_hospital_and_health_routing()

    await test_medication_and_drug_safety_routing()

    await test_icd_and_health_routing()

    await test_default_routing()

    await test_parallel_orchestration()

    await test_specialist_failure_isolation()

    print("\nALL ORCHESTRATION TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())