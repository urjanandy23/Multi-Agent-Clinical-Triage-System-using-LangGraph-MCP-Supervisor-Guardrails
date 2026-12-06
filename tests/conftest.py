"""Shared test configuration.

Unit tests must never reach Groq, MCP servers, HTTP APIs or a database.
The autouse fixture below replaces the LLM and the MCP tool helper with
fakes that fail loudly unless a test installs its own behaviour.
"""

import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Importing backend builds the Groq client, which needs a key value.
# A dummy value is enough because no request is ever sent in unit tests.
os.environ.setdefault("GROQ_API_KEY", "test-key-not-used")


class FakeLLMResponse:
    def __init__(self, content: str):
        self.content = content


class FakeStructuredLLM:
    def __init__(self, parent, schema):
        self.parent = parent
        self.schema = schema

    async def ainvoke(self, prompt, *args, **kwargs):
        name = self.schema.__name__
        self.parent.structured_prompts.append((name, prompt))

        if name not in self.parent.structured:
            # Unconfigured structured calls fail, so the code under test
            # takes its deterministic fallback (rules / keyword router).
            raise RuntimeError(f"no fake structured response for {name}")

        response = self.parent.structured[name]

        if isinstance(response, Exception):
            raise response

        return response(prompt) if callable(response) else response


class FakeLLM:
    """Records prompts and returns a fixed answer.

    structured maps a schema class name -> dict | callable | Exception for
    with_structured_output(schema).ainvoke().
    """

    def __init__(self, answer: str = "Mock LLM answer."):
        self.answer = answer
        self.prompts: list = []
        self.structured: dict = {}
        self.structured_prompts: list = []

    async def ainvoke(self, prompt, *args, **kwargs):
        self.prompts.append(prompt)
        return FakeLLMResponse(self.answer)

    def with_structured_output(self, schema, **kwargs):
        return FakeStructuredLLM(self, schema)


class FakeMCP:
    """Stand-in for backend.call_mcp_tool.

    responses maps tool_name -> str | callable(arguments) -> str.
    Every call is recorded in .calls as (server, tool, arguments).
    """

    def __init__(self):
        self.responses: dict = {}
        self.calls: list = []

    async def __call__(self, server_name, tool_name, arguments):
        self.calls.append((server_name, tool_name, dict(arguments)))

        if tool_name not in self.responses:
            raise AssertionError(
                f"Unexpected MCP call in a unit test: {server_name}.{tool_name}"
            )

        response = self.responses[tool_name]
        return response(arguments) if callable(response) else response

    def called(self, tool_name: str) -> bool:
        return any(call[1] == tool_name for call in self.calls)


@pytest.fixture(autouse=True)
def fake_services(monkeypatch):
    """Isolate every test from the LLM and the MCP servers."""

    import backend

    fake_llm = FakeLLM()
    fake_mcp = FakeMCP()

    monkeypatch.setattr(backend, "llm", fake_llm)
    monkeypatch.setattr(backend, "call_mcp_tool", fake_mcp)

    # Each test gets its own in-memory conversation store.
    from langgraph.checkpoint.memory import InMemorySaver

    monkeypatch.setattr(
        backend, "_active_graph", backend.build_graph(InMemorySaver())
    )

    return {"llm": fake_llm, "mcp": fake_mcp}


@pytest.fixture
def fake_llm(fake_services):
    return fake_services["llm"]


@pytest.fixture
def fake_mcp(fake_services):
    return fake_services["mcp"]
