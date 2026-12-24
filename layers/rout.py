from typing import Literal
from pydantic import BaseModel, Field
from langchain_google_genai.chat_models import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage
from layers.config import Settings

Target = Literal["writing", "coding", "research", "chat"]


class Route(BaseModel):
    target: Target = Field(description="Which graph should handle this message.")


ROUTER_PROMPT = """Classify the user's message into exactly one:
- writing: emails, essays, rewriting, summaries, creative text
- coding: write/debug/explain code, errors, programming
- research: needs web search, facts, comparisons, sources, up-to-date info
- chat: greetings, small talk, simple questions"""


class Router:
    def __init__(self, settings:Settings):
        self.settings= settings
        self.llm = ChatGoogleGenerativeAI(
            model=self.settings.base_model,
            api_key=self.settings.google_api_key,
            timeout=20,
        )
        self.llm = self.llm.with_structured_output(Route)

    async def select(self, text: str) -> Target:
        try:
            r = await self.llm.ainvoke(
                [SystemMessage(content=ROUTER_PROMPT), HumanMessage(content=text)]
            )
            print(f"[TARGET........]:{ r.target}")

            return r.target
        except Exception:
            return "chat"      