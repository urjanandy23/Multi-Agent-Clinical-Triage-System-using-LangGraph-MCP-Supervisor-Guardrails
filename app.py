

from pathlib import Path
import traceback
import uuid

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

import backend


BASE_DIR = Path(__file__).resolve().parent



app = FastAPI(
    title="Clinical Triage Agent",
    description=(
        "LangGraph Multi-Agent Clinical Information and Triage System "
        "with Supervisor, Guardrails, Specialist Agents, and MCP"
    ),
    version="1.0.0",   
)


app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "static")),
    name="static",
)

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class ClinicalRequest(BaseModel):
    message: str
    thread_id: str | None = None



@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@app.post("/api/clinical")
async def clinical_triage(request_data: ClinicalRequest):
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

        thread_id = request_data.thread_id or (
            f"clinical_{uuid.uuid4().hex[:12]}"
        )

        result = await backend.run_clinical_agent(
            user_input=user_message,
            thread_id=thread_id,
        )

        return JSONResponse(
            content={
                "success": True,
                **result,
            }
        )

    except Exception as exc:
        print("CLINICAL ERROR:", exc)
        traceback.print_exc()

        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": str(exc),
            },
        )


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "message": "Clinical Triage Agent API is running",
        "features": [
            "input_safety_checks",
            "clinical_supervisor",
            "specialist_agents",
            "mcp_integrations",
            "postgresql_checkpointing",
        ],
    }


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
