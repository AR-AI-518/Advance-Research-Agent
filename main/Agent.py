import asyncio                                                              

from layers.config import get_settings
from functions.memory import MemoryManager
from functions.planning import createPlan,ProblemAnalysis
from functions.tools import get_search, get_information, search_raw, fetch_page   
from functions.prompts import URL_SEARCH_PROMPT, DETAILED_RESEARCH_PROMPT

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.store.memory import InMemoryStore
from langgraph.store.base import BaseStore
from langgraph.checkpoint.memory import MemorySaver
from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langsmith import traceable

from pydantic import BaseModel, Field
from typing import TypedDict, Annotated, Optional
from langgraph.graph.message import add_messages

memory = InMemoryStore()
checkpointer = MemorySaver()

class FromUrl(BaseModel):
    urls: list[str] = Field(description="List of relevant, valid source URLs.")
    snippets: list[str] = Field(description="A concise explanation of each source in 2-3 sentences.")
    titles: list[str] = Field(description="Short, descriptive titles corresponding to each source.")

class MakeResearch(BaseModel):
    query: str = Field(description="The user's original research question.")
    summary: str = Field(description="A concise, factual summary of the research findings.")
    key_findings: list[str] = Field(description="Important findings supported by the collected sources.")
    sources: list[FromUrl] = Field(description="Source URLs, titles, and snippets used in the research.")
    limitations: list[str] = Field(default_factory=list, description="Missing information, conflicting evidence, or research limitations.")

class StateClass(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    Urls: Optional[list[str]]
    snippets: list[str]
    titles: list[str]
    planing: list
    analysis: Optional[ProblemAnalysis]
    memory: object
    research_result: Optional[MakeResearch]
    retry_countSimpleSearch: int
    retry_countResearch: int
    error: Optional[str]
    model_used: list[str]
    input_tokens: int
    output_tokens: int

class Research:
    def __init__(self):
        self.setting = get_settings()
        self.memory_manager = MemoryManager()
        self.tools = [get_search, get_information]
        self.tool_map = {tool.name: tool for tool in self.tools}
        self.tool_node = ToolNode(self.tools)

        self.baseModel = ChatGoogleGenerativeAI(
        model=self.setting.base_model,
        api_key=self.setting.google_api_key,
        TimeoutError=500
        )

        self.fallbackModel= ChatGoogleGenerativeAI(
        model=self.setting.base_model,
        api_key=self.setting.google_api_key,
        TimeoutError=500
        )

        self.BaseTool = self.baseModel.bind_tools(tools=self.tools)
        self.FallBackTool = self.fallbackModel.bind_tools(tools=self.tools)

        self.BaseUrl = self.baseModel.with_structured_output(FromUrl, include_raw=True)
        self.FallBackUrl = self.fallbackModel.with_structured_output(FromUrl, include_raw=True)

        self.BaseResearch = self.baseModel.with_structured_output(MakeResearch, include_raw=True)
        self.FallBackResearch = self.fallbackModel.with_structured_output(MakeResearch, include_raw=True)

        self.graph = self.builgGraph()

    @staticmethod
    def get_query(state: StateClass) -> str:
        for message in reversed(state.get("messages", [])):
            if isinstance(message, HumanMessage):
                return str(message.content)
        raise ValueError("No human message found in state.")

    @staticmethod
    def get_usage(response: dict) -> dict:
        raw = response.get("raw")
        return getattr(raw, "usage_metadata", None) or {}

    @staticmethod
    def enhance_prompt(p: Optional[ProblemAnalysis] = None):
        if p is not None and p.should_enhance and p.enhance_prompt:
            return p.enhance_prompt
        return "Enhance prompt not reqired"

    @staticmethod
    def validate_response(response: dict):
        if response.get("parsing_error"):
            raise ValueError(str(response["parsing_error"]))
        result = response.get("parsed")
        if result is None:
            raise ValueError("Structured output was not returned.")
        return result

    # ADDED: plan state mein list[dict] hota hai, pehla element nikalne ka helper
    @staticmethod
    def get_plan_dict(state: StateClass) -> Optional[dict]:
        plan = state.get("planing", [])
        return plan[0] if plan else None

    # ---------------- ADDED: multi-query search helpers ----------------
    async def search_one(self, q: str):
        try:
            return await asyncio.to_thread(search_raw, q)
        except Exception as e:
            print(f"[search_one] '{q}' failed: {e}")
            return []

    async def multi_search(self, queries: list[str], max_sources: int = 10):
        results = await asyncio.gather(*[self.search_one(q) for q in queries])
        seen, merged = set(), []
        for batch in results:
            for r in batch:
                if r["url"] in seen:
                    continue
                seen.add(r["url"])
                merged.append(r)
        return merged[:max_sources]

    async def enrich(self, sources, top: int = 3):
        texts = await asyncio.gather(
            *[asyncio.to_thread(fetch_page, s["url"], 1500) for s in sources[:top]]
        )
        for s, t in zip(sources[:top], texts):
            if not t.startswith("Error:"):
                s["snippet"] = t
        return sources
    # ---------------------------------------------------------------------

    def _run_tools(self, model, system_prompt: str, query: str, p: Optional[dict] = None):   # FIXED: p optional dict
        search_queries = (p or {}).get("queries") or [query]                                  # FIXED: dict se
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=(
                f"User question:\n{query}\n\n"
                "Search using these queries:\n" + "\n".join(f"- {q}" for q in search_queries)
            )),
        ]

        total_input_tokens = 0
        total_output_tokens = 0

        for _ in range(4):
            response = model.invoke(messages)
            usage = getattr(response, "usage_metadata", None) or {}
            total_input_tokens += usage.get("input_tokens", 0)
            total_output_tokens += usage.get("output_tokens", 0)
            messages.append(response)

            route = tools_condition({"messages": [response]})
            if route != "tools":
                break

            tool_result = self.tool_node.invoke({"messages": [response]})
            messages.extend(tool_result.get("messages", []))

        messages.append(HumanMessage(content="Return the final structured result now."))

        return messages, total_input_tokens, total_output_tokens

    def MakeMemory(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            self.memory_manager.make_memory(self.get_query(state), config, store)
        except Exception as e:
            print(f"[MakeMemory] memory save failed: {e}")
        return {"memory": self.memory_manager.get_user_memory(config, store)}

    async def makePlan(self, state: StateClass) -> dict:
        try:
            out = await createPlan(self.get_query(state))
            plan, analysis = out if isinstance(out, tuple) else (out, None)
            return {"planing": [plan.model_dump()], "analysis": analysis}
        except Exception as e:
            print(f"[makePlan] failed: {e}")
            return {"planing": [], "analysis": None}

    async def makeBaseSearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:   # FIXED: async, multi-query
        try:
            query = self.get_query(state)
            plan_dict = self.get_plan_dict(state)
            queries = (plan_dict or {}).get("queries") or [query]

            sources = await self.multi_search(queries)
            if not sources:
                raise ValueError("No sources found")
            sources = await self.enrich(sources)

            return {
                "Urls": [s["url"] for s in sources],
                "snippets": [s["snippet"] for s in sources],
                "titles": [s["title"] for s in sources],
                "model_used": [],
                "error": None,
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0),
            }
        except Exception as e:
            return {
                "error": str(e),
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0) + 1
            }

    def UseFallBackSearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            query = self.get_query(state)
            enhance_prompt = self.enhance_prompt(state.get("analysis"))
            plan = state.get("planing", [])
            plan_dict = self.get_plan_dict(state)                          # ADDED
            user_memory = self.memory_manager.get_user_memory(config, store)
            system_prompt = (
                f"{URL_SEARCH_PROMPT}\n\nPlan:\n{plan}\n\n"
                f"Enhanced query:\n{enhance_prompt}\n\nMemory:\n{user_memory}"
            )

            tool_messages, tool_input_tokens, tool_output_tokens = self._run_tools(
                self.FallBackTool, system_prompt, query, plan_dict         # FIXED: plan_dict pass
            )

            FallBackResponse = self.FallBackUrl.invoke(tool_messages)
            result = self.validate_response(FallBackResponse)
            usage = self.get_usage(FallBackResponse)

            return {
                "Urls": result.urls,
                "snippets": result.snippets,
                "titles": result.titles,
                "model_used": [self.setting.fallback_model],
                "error": None,
                "input_tokens": state.get("input_tokens", 0) + tool_input_tokens + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + tool_output_tokens + usage.get("output_tokens", 0)
            }
        except Exception as e:
            return {"error": str(e)}

    def makeBaseResearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            query = self.get_query(state)
            plan = state.get("planing", [])
            Urls = state.get("Urls") or []
            Snipits = state.get("snippets", [])
            Title = state.get("titles", [])
            user_memory = self.memory_manager.get_user_memory(config, store)

            BaseResponse = self.BaseResearch.invoke([
                SystemMessage(content=(
                    f"{DETAILED_RESEARCH_PROMPT}\n\n"
                    f"Plan:\n{plan}\n\n"
                    f"URLs:\n{Urls}\n\n"
                    f"Snippets:\n{Snipits}\n\n"
                    f"Titles:\n{Title}\n\n"
                    f"Memory:\n{user_memory}"
                )),
                HumanMessage(content=query)
            ])

            result = self.validate_response(BaseResponse)
            usage = self.get_usage(BaseResponse)

            return {
                "research_result": result,
                "model_used": [self.setting.base_model],
                "error": None,
                "retry_countResearch": state.get("retry_countResearch", 0),
                "input_tokens": state.get("input_tokens", 0) + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + usage.get("output_tokens", 0)
            }
        except Exception as e:
            return {
                "retry_countResearch": state.get("retry_countResearch", 0) + 1,
                "error": str(e)
            }

    def makeFallResearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            query = self.get_query(state)
            plan = state.get("planing", [])
            Urls = state.get("Urls") or []
            Snipits = state.get("snippets", [])
            Title = state.get("titles", [])
            user_memory = self.memory_manager.get_user_memory(config, store)

            FallBackResponse = self.FallBackResearch.invoke([
                SystemMessage(content=(
                    f"{DETAILED_RESEARCH_PROMPT}\n\n"
                    f"Plan:\n{plan}\n\n"
                    f"URLs:\n{Urls}\n\n"
                    f"Snippets:\n{Snipits}\n\n"
                    f"Titles:\n{Title}\n\n"
                    f"Memory:\n{user_memory}"
                )),
                HumanMessage(content=query)
            ])

            result = self.validate_response(FallBackResponse)
            usage = self.get_usage(FallBackResponse)

            return {
                "research_result": result,
                "model_used": [self.setting.fallback_model],
                "error": None,
                "input_tokens": state.get("input_tokens", 0) + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + usage.get("output_tokens", 0)
            }
        except Exception as e:
            return {"error": str(e)}

    def error_handler(self, state: StateClass) -> dict:
        return {
            "messages": [
                AIMessage(content="I ran into a problem while processing that request.")
            ],
            "error": state.get("error") or "Unknown error"
        }

    @staticmethod
    def routing_after_processSEARCH(state: StateClass):
        if state.get("error") is None:
            return "done"
        if state.get("retry_countSimpleSearch", 0) < 2:
            return "fallback"
        return "error"

    @staticmethod
    def routing_after_fallbackSEARCH(state: StateClass):
        if state.get("error") is None:
            return "done"
        return "error"

    @staticmethod
    def routing_after_processRESEARCH(state: StateClass):
        if state.get("error") is None:
            return "done"
        if state.get("retry_countResearch", 0) < 2:
            return "fallback"
        return "error"

    @staticmethod
    def routing_after_fallbackRESEARCH(state: StateClass):
        if state.get("error") is None:
            return "done"
        return "error"

    @staticmethod
    def finishResearch(state: StateClass) -> dict:
        result = state.get("research_result")
        if result is None:
            return {
                "messages": [AIMessage(content="Research completed, but no structured result was returned.")]
            }
        return {
            "messages": [AIMessage(content=result.model_dump_json(indent=2))]
        }

    def builgGraph(self):
        graph = StateGraph(StateClass)

        graph.add_node("Memory", self.MakeMemory)
        graph.add_node("Plan", self.makePlan)
        graph.add_node("BaseSearch", self.makeBaseSearch)
        graph.add_node("UseFallBackSearch", self.UseFallBackSearch)
        graph.add_node("BaseResearch", self.makeBaseResearch)
        graph.add_node("makeFallResearch", self.makeFallResearch)
        graph.add_node("error_handler", self.error_handler)
        graph.add_node("finishResearch", self.finishResearch)

        graph.add_edge(START, "Memory")
        graph.add_edge("Memory", "Plan")
        graph.add_edge("Plan", "BaseSearch")

        graph.add_conditional_edges(
            "BaseSearch",
            self.routing_after_processSEARCH,
            {
                "done": "BaseResearch",
                "fallback": "UseFallBackSearch",
                "error": "error_handler"
            }
        )

        graph.add_conditional_edges(
            "UseFallBackSearch",
            self.routing_after_fallbackSEARCH,
            {
                "done": "BaseResearch",
                "error": "error_handler"
            }
        )

        graph.add_conditional_edges(
            "BaseResearch",
            self.routing_after_processRESEARCH,
            {
                "done": "finishResearch",
                "fallback": "makeFallResearch",
                "error": "error_handler"
            }
        )

        graph.add_conditional_edges(
            "makeFallResearch",
            self.routing_after_fallbackRESEARCH,
            {
                "done": "finishResearch",
                "error": "error_handler"
            }
        )

        graph.add_edge("finishResearch", END)
        graph.add_edge("error_handler", END)

        return graph.compile(store=memory, checkpointer=checkpointer)