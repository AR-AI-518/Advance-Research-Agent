# router.py
from typing import Literal
from pydantic import BaseModel, Field
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

Target = Literal["writing", "coding", "research", "chat"]


class Route(BaseModel):
    target: Target = Field(description="Which graph should handle this message.")


ROUTER_PROMPT = """Classify the user's message into exactly one:
- writing: emails, essays, rewriting, summaries, creative text
- coding: write/debug/explain code, errors, programming
- research: needs web search, facts, comparisons, sources, up-to-date info
- chat: greetings, small talk, simple questions"""


class Router:
    def __init__(self, settings):
        llm = ChatOpenAI(
            model="gpt-4o-mini",
            api_key=settings.openai_api_key,
            temperature=0,
            timeout=15,
            max_retries=1,
        )
        self.llm = llm.with_structured_output(Route)

    async def select(self, text: str) -> Target:
        try:
            r = await self.llm.ainvoke(
                [SystemMessage(content=ROUTER_PROMPT), HumanMessage(content=text)]
            )
            return r.target
        except Exception:
            return "chat"      