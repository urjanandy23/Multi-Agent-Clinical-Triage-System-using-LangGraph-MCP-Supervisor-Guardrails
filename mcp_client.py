
import os
import sys
from pathlib import Path
from typing import Any

import certifi
from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_mcp_adapters.client import MultiServerMCPClient


# ---------------------------------------------------------
# Environment and project configuration
# ---------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env", override=False)

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

def require_env(name: str) -> str:
    """Return a required environment variable or raise a clear error."""
    value = os.getenv(name, "").strip()

    if not value:
        raise EnvironmentError(
            f"Missing required environment variable: {name}. "
            "Check your .env file."
        )

    return value


# ---------------------------------------------------------
# Groq language model
# ---------------------------------------------------------

_llm = None


def get_llm() -> ChatGroq:
    """The Groq client, created on first use (P6-1).

    Importing this module or backend needs no GROQ_API_KEY; only the
    first real LLM call does.
    """

    global _llm

    if _llm is None:
        _llm = ChatGroq(
            model="openai/gpt-oss-120b",
            api_key=require_env("GROQ_API_KEY"),
            temperature=0,
            # Retries, backoff and timeouts are handled by
            # backend.invoke_llm; SDK retries would multiply them.
            max_retries=0,
        )

    return _llm


# ---------------------------------------------------------
# Clinical MCP server configuration
# ---------------------------------------------------------

PYTHON_COMMAND = sys.executable
SERVER_ENV = os.environ.copy()

MCP_SERVERS = {
    "hospital_db": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "hospital_db_mcp.py")],
        "env": SERVER_ENV,
    },
    "drug_safety": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "drug_safety_mcp.py")],
        "env": SERVER_ENV,
    },
    "rxnorm": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "rxnorm_mcp_server.py")],
        "env": SERVER_ENV,
    },
    "medlineplus": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "medlineplus_mcp_server.py")],
        "env": SERVER_ENV,
    },
    "who_icd": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "who_icd_mcp_server.py")],
        "env": SERVER_ENV,
    },
    "openfda": {
        "transport": "stdio",
        "command": PYTHON_COMMAND,
        "args": [str(BASE_DIR / "openfda_mcp_server.py")],
        "env": SERVER_ENV,
    },
}


# ---------------------------------------------------------
# Multi-server MCP client
# ---------------------------------------------------------

client = MultiServerMCPClient(MCP_SERVERS)


async def get_clinical_tools() -> list[Any]:
    """Discover tools from all configured clinical MCP servers."""
    return await client.get_tools()


async def get_clinical_server_tools(server_name: str) -> list[Any]:
    """Discover tools exposed by one clinical MCP server."""
    if server_name not in MCP_SERVERS:
        raise ValueError(
            f"Unknown clinical MCP server: {server_name}. "
            f"Available servers: {', '.join(MCP_SERVERS)}"
        )

    return await client.get_tools(server_name=server_name)


async def get_clinical_tool(server_name: str, tool_name: str) -> Any:
    """Return one named tool from a clinical MCP server."""
    tools = await get_clinical_server_tools(server_name)

    for tool in tools:
        if tool.name == tool_name:
            return tool

    available = ", ".join(tool.name for tool in tools)

    raise LookupError(
        f"Tool '{tool_name}' was not found on server '{server_name}'. "
        f"Available tools: {available}"
    )
