from fastapi import FastAPI,Request,HTTPException,Depends
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import  JSONResponse
import time
import uuid

from .devepos import plat
from .container import Platform
from layers.config import get_settings
from layers.models import UserRequest, ChatResponse

from langchain_core.messages import HumanMessage

import logging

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

app=FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins='https://localhost:3000',
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers='content-type'
)
@app.middleware('http')
async def info(request:Request,call_next):
    rid=request.headers.get('x-request-id') or uuid.uuid4().hex[:12]
    start=time.perf_counter()
    took = time.perf_counter() - start
    length=request.headers.get("content-length")
    if length and length.isdigit() and int(length) > 100000:
        return JSONResponse({"detail": "Request body too large"}, status_code=413)
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    response.headers["X-Process-Time"] = f"{took:.2f}s"
    logger.info(f"[{rid}] {request.method} {request.url.path} {response.status_code} {took:.2f}s")

    return response


@app.post('/chat', response_model=ChatResponse)
async def chat(req:UserRequest,request: Request ):
    p=plat(request)
    m=p.research.memory_manager
    config=m.make_thread(user_id=req.user_id)

    if req.thread_id:
        config["configurable"]["thread_id"]=req.thread_id

    text = p.sanitizer.clean_text(req.message)
    if not text:
        raise HTTPException(400, "Empty message")
    if p.sanitizer.check_input(text):
        raise HTTPException(400, "Request blocked: prompt injection detected")
    text = p.pii.mask(text)

    initial_state = {
        "messages": [HumanMessage(content=text)],
        "Urls": [], "snippets": [], "titles": [], "planing": [],
        "memory": None, "research_result": None,
        "retry_countSimpleSearch": 0, "retry_countR   esearch": 0,
        "error": None, "model_used": [],
        "input_tokens": 0, "output_tokens": 0,
    }
    if req.mode == "auto":
        target = await p.router.select(text)
    else:
        target = req.mode

    agent = p.graphs.get(target)
    if agent is None:
        raise HTTPException(status_code=400, detail=f"Unknown graph mode: {target!r}")

    result = await agent.ainvoke(initial_state, config=config)

 
    if result.get('error'):
        detail=f"Research failed: {result.get('error')}"
        raise HTTPException(502, detail=detail)
    if target == "coding":
        last_msg = result["messages"][-1]
        reply_text = (
            last_msg.content
            if hasattr(last_msg, "content")
            else last_msg[1]
        )
        data = {
            "mode": "coding",
            "reply": reply_text,
            "code": result.get("code", ""),
            "tests_passed": result.get("tests_passed"),
            "test_result": result.get("test_result", ""),
        }
    else:
        research_out = result.get("research_result")
        data = (
            research_out.model_dump()
            if hasattr(research_out, "model_dump")
            else {"reply": result.get("messages", [])[-1]}
        )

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
        graph = graphs[name]
        state = await graph.aget_state(config)
        values = getattr(state, "values", None) or {}
        plan = values.get("planing")
        if plan or mode == name:
            return {
                "thread_id": thread_id,
                "graph_used": name,
                "plan": plan,
            }
    return {
        "thread_id": thread_id,
        "graph_used": None,
        "plan": None,
    }


@app.get('/memory/{thread_id}')
async def get_memory(thread_id: str, request: Request):
    graph = plat(request).research.graph
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    return {"memory": state.values.get("memory")}  

# cd Advance-Research-Agent
#  uv run uvicorn main.app:app --reload --loop asyncio
# {
#   "message": "Write a Python module with class `RateLimiter` and function `retry_with_backoff(fn, max_retries: int = 3, base_delay: float = 0.05, max_delay: float = 0.5, jitter: bool = False)` using only the Python standard library.\n\nRequirements:\n1. `RateLimiter(rate: float, capacity: float, clock: Callable[[], float] = time.monotonic)` implementing a thread-safe token bucket (`acquire(tokens: float = 1.0, timeout: float | None = None) -> bool`). Reject non-positive `rate`/`capacity`/`tokens` and `tokens > capacity` with `ValueError`.\n2. `retry_with_backoff` retries only on transient errors specified via `retry_on: tuple[type[BaseException], ...] = (Exception,)` using exponential backoff capped at `max_delay`, and re-raises the final exception cleanly.\n3. Include clean type hints, docstrings, and zero external dependencies.",
#   "thread_id": "string",
#   "user_id": "string",
#   "mode": "auto"
# }