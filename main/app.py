from fastapi import FastAPI,Request,HTTPException,Depends
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import  JSONResponse
import time
import uuid

from functions.planning import createPlan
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
    # if req.mode == "auto":
    #     target = await p.router.select(text)     # LLM router (token kharch hota hai)
    # else:
    #     target = req.mode                        # user ki marzi, router skip
    #     agent = p.graphs[target]

    result = await p.research.builgGraph().ainvoke(initial_state,config=config)
 
    if result.get('error'):
        raise HTTPException(502, "Research failed, please retry")

    data = result["research_result"].model_dump()

    return {
        'reply': data,
        'thread_id': config["configurable"]["thread_id"]
    }

@app.get('/plan/{thread_id}')
async def get_plan(thread_id: str, request: Request):
    graph = plat(request).research.graph
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    return {"plan": state.values.get("planing")}

@app.get('/memory/{thread_id}')
async def get_memory(thread_id: str, request: Request):
    graph = plat(request).research.graph
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    return {"memory": state.values.get("memory")}  

# uv run uvicorn main.app:app --reload