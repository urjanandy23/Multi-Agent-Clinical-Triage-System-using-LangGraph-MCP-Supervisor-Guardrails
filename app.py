import asyncio
import logging
import os
import sys
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
import uuid

import psycopg
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field

from clinical import core, graph
from clinical.intent import detect_appointment_intent
from clinical.mcp_client import MCP_SERVERS, get_clinical_server_tools
from clinical.safe_logging import configure_logging

logger = logging.getLogger("clinical.api")


BASE_DIR = Path(__file__).resolve().parent

HEALTH_DB_TIMEOUT_SECONDS = 3
HEALTH_MCP_TIMEOUT_SECONDS = 5
HEALTH_MCP_CACHE_SECONDS = 60


def resolve_checkpointer_mode() -> str:
    """CHECKPOINTER=postgres|memory; default postgres when DATABASE_URL is set."""

    database_url = os.getenv("DATABASE_URL", "").strip()
    mode = os.getenv("CHECKPOINTER", "").strip().lower()

    if not mode:
        mode = "postgres" if database_url else "memory"

    if mode not in ("postgres", "memory"):
        raise ValueError(
            f"Invalid CHECKPOINTER value '{mode}'. Use 'postgres' or 'memory'."
        )

    if mode == "postgres" and not database_url:
        raise ValueError("CHECKPOINTER=postgres requires DATABASE_URL.")

    return mode


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    mode = resolve_checkpointer_mode()
    pool = None

    if mode == "postgres":
        # psycopg's async driver cannot use Windows' default Proactor loop.
        if sys.platform == "win32" and isinstance(
            asyncio.get_running_loop(), asyncio.ProactorEventLoop
        ):
            raise RuntimeError(
                "CHECKPOINTER=postgres needs a selector event loop on "
                "Windows. Start uvicorn with "
                "'--loop asyncio:SelectorEventLoop' (or with --reload), "
                "or set CHECKPOINTER=memory."
            )

        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(
            conninfo=os.environ["DATABASE_URL"],
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
        )
        await pool.open(wait=True, timeout=10)
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
    else:
        checkpointer = InMemorySaver()

    graph.set_clinical_graph(graph.build_graph(checkpointer))
    app.state.checkpointer_type = mode

    try:
        yield
    finally:
        if pool is not None:
            await pool.close()


app = FastAPI(
    title="Clinical Triage Agent",
    description=(
        "LangGraph Multi-Agent Clinical Information and Triage System "
        "with Supervisor, Guardrails, Specialist Agents, and MCP"
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# Scripts only from this origin and the pinned cdnjs files (SRI-checked in
# index.html); no inline script. Inline styles are allowed because
# html2pdf.js sets element styles when building the PDF.
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://cdnjs.cloudflare.com",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"success": False, "error": "Invalid request."},
    )


MAX_BODY_BYTES = 16 * 1024


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
        return JSONResponse(
            status_code=413,
            content={"success": False, "error": "Request body is too large."},
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["X-Frame-Options"] = "DENY"
    return response


app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "static")),
    name="static",
)

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# Counters live in this process's memory: they reset on restart and are
# not shared between workers or replicas. The client is identified by the
# connecting address (request.client.host); behind a reverse proxy that
# is the proxy's address unless uvicorn is run with --proxy-headers.

FAILED_CANCEL_LIMIT = 5
FAILED_CANCEL_WINDOW_SECONDS = 600
_now = time.monotonic
_request_hits: dict[str, deque] = defaultdict(deque)
_failed_cancels: dict[str, deque] = defaultdict(deque)


def rate_limit_per_minute() -> int:
    try:
        return max(1, int(os.getenv("RATE_LIMIT_PER_MINUTE", "20")))
    except ValueError:
        return 20


def reset_rate_limits() -> None:
    _request_hits.clear()
    _failed_cancels.clear()


def _recent(store: dict, key: str, window: float, now: float) -> deque:
    hits = store[key]
    while hits and hits[0] <= now - window:
        hits.popleft()
    return hits


def _too_many(message: str, retry_after: float) -> JSONResponse:
    core.audit("rate_limit", "refused", None)
    return JSONResponse(
        status_code=429,
        headers={"Retry-After": str(max(1, int(retry_after) + 1))},
        content={"success": False, "error": message},
    )


class ClinicalRequest(BaseModel):
    message: str
    # Server-generated (uuid4 hex) when absent; only such ids are accepted.
    thread_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    # Explicit answer from the UI's Confirm/Cancel buttons for a pending
    # booking or cancellation on this thread, together with the action_id
    # of the confirmation that was shown.
    confirm: bool | None = None
    action_id: str | None = Field(default=None, max_length=64)



@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@app.post("/api/clinical")
async def clinical_triage(request_data: ClinicalRequest, request: Request):
    client_ip = request.client.host if request.client else "unknown"
    now = _now()

    hits = _recent(_request_hits, client_ip, 60, now)

    if len(hits) >= rate_limit_per_minute():
        return _too_many(
            "Too many requests. Please wait a minute and try again.",
            hits[0] + 60 - now,
        )

    hits.append(now)

    is_cancel = detect_appointment_intent(request_data.message) == "cancel"
    failed = _recent(
        _failed_cancels, client_ip, FAILED_CANCEL_WINDOW_SECONDS, now
    )

    if is_cancel and len(failed) >= FAILED_CANCEL_LIMIT:
        return _too_many(
            "Too many failed cancellation attempts. Please try again later "
            "or contact the hospital directly.",
            failed[0] + FAILED_CANCEL_WINDOW_SECONDS - now,
        )

    try:
        user_message = request_data.message.strip()

        if not user_message:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Message cannot be empty.",
                },
            )

        if "\x00" in user_message:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Message contains unsupported characters.",
                },
            )

        thread_id = request_data.thread_id or uuid.uuid4().hex

        result = await graph.run_clinical_agent(
            user_input=user_message,
            thread_id=thread_id,
            confirm=request_data.confirm,
            action_id=request_data.action_id,
        )

        # A cancel request that was neither staged nor completed (wrong
        # reference or contact, or details missing) counts as failed.
        if is_cancel and result.get("workflow_status") == "awaiting_details":
            failed.append(now)

        return JSONResponse(
            content={
                "success": True,
                **result,
            }
        )

    except Exception:
        request_id = uuid.uuid4().hex[:12]
        logger.exception("clinical request failed (request_id=%s)", request_id)

        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "request_id": request_id,
                "error": (
                    "The clinical request could not be processed. "
                    f"(Request ID: {request_id})"
                ),
            },
        )


def _check_database_sync(database_url: str) -> bool:
    try:
        with psycopg.connect(
            database_url,
            connect_timeout=HEALTH_DB_TIMEOUT_SECONDS,
        ) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


async def check_database() -> bool | None:
    """True/False when DATABASE_URL is set, None when it is not."""

    database_url = os.getenv("DATABASE_URL", "").strip()

    if not database_url:
        return None

    # Sync driver in a worker thread: works on any event loop.
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_check_database_sync, database_url),
            timeout=HEALTH_DB_TIMEOUT_SECONDS + 1,
        )
    except asyncio.TimeoutError:
        return False


async def _check_mcp_server(server_name: str) -> bool:
    try:
        tools = await asyncio.wait_for(
            get_clinical_server_tools(server_name),
            timeout=HEALTH_MCP_TIMEOUT_SECONDS,
        )
        return bool(tools)
    except Exception:
        return False


_mcp_health_cache: dict = {"checked_at": 0.0, "servers": {}}


async def check_mcp_servers() -> dict[str, bool]:
    """Start each MCP server and list its tools. Cached briefly because
    each check launches a subprocess."""

    now = time.monotonic()

    if (
        _mcp_health_cache["servers"]
        and now - _mcp_health_cache["checked_at"] < HEALTH_MCP_CACHE_SECONDS
    ):
        return _mcp_health_cache["servers"]

    names = list(MCP_SERVERS)
    results = await asyncio.gather(*[_check_mcp_server(n) for n in names])
    servers = dict(zip(names, results))

    _mcp_health_cache.update({"checked_at": now, "servers": servers})

    return servers


@app.get("/health")
async def health_check(request: Request):
    checkpointer = getattr(request.app.state, "checkpointer_type", "unknown")

    database_reachable, mcp_servers = await asyncio.gather(
        check_database(),
        check_mcp_servers(),
    )

    database_required = checkpointer == "postgres"

    if database_required and not database_reachable:
        status, http_status = "unavailable", 503
    elif database_reachable is False or not all(mcp_servers.values()):
        status, http_status = "degraded", 200
    else:
        status, http_status = "ok", 200

    return JSONResponse(
        status_code=http_status,
        content={
            "status": status,
            "checkpointer": checkpointer,
            "database": {
                "configured": database_reachable is not None,
                "reachable": database_reachable,
                "required": database_required,
            },
            "mcp_servers": mcp_servers,
            "llm_api_key_configured": bool(
                os.getenv("GROQ_API_KEY", "").strip()
            ),
        },
    )


@app.get("/favicon.ico")
async def favicon():
    return JSONResponse(content={})


if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
    )
