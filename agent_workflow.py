import re
import asyncio
from typing import Annotated, Literal, Optional, TypedDict
from langchain_core.messages import ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableConfig
from langchain_google_genai.chat_models import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field

MAX_FIX_ATTEMPTS = 3
MAX_TOOL_ROUNDS = 5
MAX_DOC_RETRIES = 2

class State(TypedDict, total=False):
    prompt: str
    messages: Annotated[list, add_messages]
    tool_messages: Annotated[list, add_messages]
    planing: list
    code: str
    file_path: str
    classifier: str
    language: str
    function_signature: str
    tests: str
    test_result: str
    tests_passed: Optional[bool]
    sandbox_error: bool
    error_type: Optional[Literal["infra", "syntax", "assertion", "none"]]
    fix_attempts: int
    tool_rounds: int
    doc_retries: int
    docs_to_read: list[str]
    docs_context: str

class ClassifierResult(BaseModel):
    request_type: Literal["generate", "modify", "debug", "explain", "refactor"]
    docs_to_read: list[str] = Field(default_factory=list)

class CodeResult(BaseModel):
    summary: str
    dependencies: list[str]
    code: str
    explanation: str
    assumptions: list[str]
    docs_consulted: list[str] = Field(default_factory=list)

def classify_error(output: str) -> Literal["infra", "syntax", "assertion", "none"]:
    if not output:
        return "none"
    lowered = output.lower()
    if any(code in lowered for code in ["429", "503", "timeout", "docker daemon", "connection refused", "econnrefused"]):
        return "infra"
    if any(err in lowered for err in ["syntaxerror", "indentationerror", "cannot find module", "unresolved import"]):
        return "syntax"
    if any(fail in lowered for fail in ["assertionerror", "failed", "expected", "failing tests"]):
        return "assertion"
    return "none"

def should_continue_router(state: State) -> Literal["tools", "verify", "fix", "finish"]:
    if state.get("sandbox_error") and state.get("error_type") == "infra":
        if state.get("doc_retries", 0) < MAX_DOC_RETRIES:
            return "tools"
        return "finish"
    if not state.get("tests_passed", False):
        if state.get("fix_attempts", 0) < MAX_FIX_ATTEMPTS:
            return "fix"
        return "finish"
    return "finish"

def build_workflow():
    workflow = StateGraph(State)
    
    def entry_node(state: State) -> dict:
        return {"fix_attempts": 0, "tool_rounds": 0, "doc_retries": 0, "sandbox_error": False}
    
    workflow.add_node("entry", entry_node)
    workflow.add_edge(START, "entry")
    workflow.add_edge("entry", END)
    
    return workflow.compile(checkpointer=MemorySaver(), store=InMemoryStore())
