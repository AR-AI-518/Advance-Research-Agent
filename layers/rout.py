from typing import Literal
from pydantic import BaseModel, Field
from langchain_google_genai.chat_models import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage
from layers.config import Settings

Target = Literal["writing", "coding", "research", "chat"]


class Route(BaseModel):
    target: Target = Field(description="Which graph should handle this message.")


ROUTER_PROMPT = """Classify the user's message into strictly one of these labels:
- coding: any code, Python/JS/SQL, stack traces, bugs, refactoring, APIs, tests, JSON/code blocks
- writing: emails, essays, rewriting text, summaries, captions, creative copy (when NOT code)
- research: web search, current events, facts, comparisons, citations, pricing/releases
- chat: greetings, casual talk, personal questions, very short non-technical messages

Rules:
- If the message contains code, traceback, function names, or asks to fix/run/write/modify code -> coding.
- Return ONLY the structured target."""


class Router:
    def __init__(self, settings: Settings):
        self.settings = settings
        base_llm = ChatGoogleGenerativeAI(
            model=self.settings.base_model,
            api_key=self.settings.google_api_key,
            timeout=20,
            temperature=0,
        )
        self.llm = base_llm.with_structured_output(Route)

    async def select(self, text: str) -> Target:
        try:
            r = await self.llm.ainvoke(
                [SystemMessage(content=ROUTER_PROMPT), HumanMessage(content=text)]
            )
            if r is None or not getattr(r, "target", None):
                raise ValueError("Structured output returned None/empty target")

            print(f"[TARGET]: {r.target}")
            return r.target
        except Exception as e:
            print(f"[ROUTER ERROR..]: {type(e).__name__}: {e}")
            return "coding"