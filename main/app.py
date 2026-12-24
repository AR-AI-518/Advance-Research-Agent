from contextlib import asynccontextmanager
import logging
import time
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.messages import HumanMessage

from layers.config import get_settings
from layers.models import ChatResponse, UserRequest

from .container import Platform
from .devepos import plat

logging.basicConfig(
    filename="app.log",
    level=logging.INFO,
    format="%(asctime)s %(message)s",
)
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.platform = Platform(get_settings())
    yield
    await app.state.platform.aclose()


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://localhost:3000",
        "http://localhost:8501",
        "http://127.0.0.1:8501",
    ],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["content-type", "x-request-id"],
)


@app.middleware("http")
async def info(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    start = time.perf_counter()

    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > 100000:
        return JSONResponse({"detail": "Request body too large"}, status_code=413)

    response = await call_next(request)
    took = time.perf_counter() - start

    response.headers["X-Request-ID"] = rid
    response.headers["X-Process-Time"] = f"{took:.2f}s"
    logger.info("[%s] %s %s %s %.2fs", rid, request.method, request.url.path, response.status_code, took)
    return response


@app.exception_handler(HTTPException)
async def log_http_error(request: Request, exc: HTTPException):
    logger.warning("[HTTP %s] %s", exc.status_code, exc.detail)
    return await http_exception_handler(request, exc)


def _message_to_text(msg) -> str:
    if msg is None:
        return ""
    if hasattr(msg, "content"):
        content = msg.content
        if isinstance(content, list):
            return "\n".join(
                part.get("text", str(part)) if isinstance(part, dict) else str(part)
                for part in content
            )
        return str(content)
    if isinstance(msg, (tuple, list)) and len(msg) >= 2:
        return str(msg[1])
    return str(msg)


@app.post("/chat", response_model=ChatResponse)
async def chat(req: UserRequest, request: Request):
    p = plat(request)
    m = p.research.memory_manager
    config = m.make_thread(user_id=req.user_id)

    if req.thread_id:
        config["configurable"]["thread_id"] = req.thread_id

    text = p.sanitizer.clean_text(req.message)
    if not text:
        raise HTTPException(400, "Empty message")
    if p.sanitizer.check_input(text):
        raise HTTPException(400, "Request blocked: prompt injection detected")
    text = p.pii.mask(text)

    initial_state = {
        "messages": [HumanMessage(content=text)],
        "Urls": [],
        "snippets": [],
        "titles": [],
        "planing": [],
        "memory": None,
        "research_result": None,
        "retry_countSimpleSearch": 0,
        "retry_countResearch": 0,
        "error": None,
        "model_used": [],
        "input_tokens": 0,
        "output_tokens": 0,
        "allow_workspace_read": getattr(req, "allow_workspace_read", False),
    }

    target = await p.router.select(text) if req.mode == "auto" else req.mode
    agent = p.graphs.get(target)
    if agent is None:
        raise HTTPException(status_code=400, detail=f"Unknown graph mode: {target!r}")

    result = await agent.ainvoke(initial_state, config=config)

    if result.get("error"):
        raise HTTPException(502, detail=f"Research failed: {result.get('error')}")

    if target == "coding":
        messages = result.get("messages") or []
        reply_text = _message_to_text(messages[-1]) if messages else ""
        data = {
            "mode": "coding",
            "reply": reply_text,
            "code": result.get("code", ""),
            "tests_passed": result.get("tests_passed"),
            "test_result": result.get("test_result", ""),
        }
    else:
        research_out = result.get("research_result")
        if hasattr(research_out, "model_dump"):
            data = research_out.model_dump()
        else:
            messages = result.get("messages") or []
            data = {"reply": _message_to_text(messages[-1]) if messages else ""}

    return {
        "reply": data,
        "thread_id": config["configurable"]["thread_id"],
    }


@app.get("/plan/{thread_id}")
async def get_plan(thread_id: str, request: Request, mode: str | None = None):
    graphs = plat(request).graphs
    config = {"configurable": {"thread_id": thread_id}}

    if not isinstance(graphs, dict):
        state = await graphs.aget_state(config)
        values = getattr(state, "values", None) or {}
        return {
            "thread_id": thread_id,
            "graph_used": "default",
            "plan": values.get("planing"),
        }

    candidates = (
        [mode]
        if mode
        else ["research", "default", "agent", "coding", *graphs.keys()]
    )
    seen: set[str] = set()
    for name in candidates:
        if not name or name in seen or name not in graphs:
            continue
        seen.add(name)
        state = await graphs[name].aget_state(config)
        values = getattr(state, "values", None) or {}
        plan = values.get("planing")
        if plan or mode == name:
            return {
                "thread_id": thread_id,
                "graph_used": name,
                "plan": plan,
            }

    return {"thread_id": thread_id, "graph_used": None, "plan": None}


@app.get("/memory/{thread_id}")
async def get_memory(thread_id: str, request: Request):
    graph = plat(request).research.graph
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    values = getattr(state, "values", None) or {}
    return {"memory": values.get("memory")}
# cd Advance-Research-Agent
#  uv run uvicorn main.app:app --reload --loop asyncio


# {
#   "message": "Build a production-ready structured AI agent using Python, LangChain, LangGraph, and Pydantic. The agent must evaluate my code assistant through complex coding tasks, debugging, refactoring, algorithm design, and unit test generation. Implement typed graph state, conditional routing, checkpointing, bounded retries, error handling, and structured JSON outputs. Include configurable assistant endpoints, deterministic test cases, isolated code execution, scoring from 0 to 100, detailed feedback, and JSON reports. Organize the project into modular files with dependency configuration, environment examples, README, and pytest tests. First inspect the existing project, then implement the solution, run available tests, fix failures, and report any remaining limitations.",
#   "thread_id": "code_assistant_test_001",
#   "user_id": "user_001",
#   "mode": "auto"
# }


