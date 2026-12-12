import asyncio

from layers.config import get_settings
from functions.memory import MemoryManager
from functions.planning import createPlan, ProblemAnalysis
from functions.tools import get_search, get_information, search_raw, fetch_page
from functions.prompts import URL_SEARCH_PROMPT, DETAILED_RESEARCH_PROMPT

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.store.memory import InMemoryStore
from langgraph.store.base import BaseStore
from langgraph.checkpoint.memory import MemorySaver
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

import re
from pydantic import BaseModel, Field,model_validator
from typing import TypedDict, Annotated, Optional, Literal
from langgraph.graph.message import add_messages

memory = InMemoryStore()
checkpointer = MemorySaver()


BLOG_HINTS = ("/blog", "blog.", "substack.com", "medium.com")



CITE = re.compile(r"\[([^\[\]]*?S\d+[^\[\]]*?)\]")


class FromUrl(BaseModel):
    id: str = ""
    title: str
    url: str
    publisher: str | None = None
    published_date: str | None = None
    snippet: str | None = None
    credibility: Literal["high", "medium", "low"] = "medium"
    source_type: Literal["research_paper", "official_report", "news", "company_blog", "government", "analysis", "other"] = "other"


class ResearchSection(BaseModel):
    heading: str
    content: str
    source_ids: list[str] = Field(default_factory=list)


class KeyFinding(BaseModel):
    finding: str
    importance: str
    source_ids: list[str] = Field(default_factory=list)


class ResearchLimitation(BaseModel):
    limitation: str
    impact: str


class MakeResearch(BaseModel):
    title: str
    executive_summary: str
    key_findings: list[KeyFinding] = Field(min_length=3, max_length=7)
    sections: list[ResearchSection] = Field(min_length=3, max_length=6)
    practical_implications: list[str] = Field(default_factory=list)
    limitations: list[ResearchLimitation] = Field(default_factory=list)
    freshness_note: str
    sources: list[FromUrl] = Field(min_length=1)

    @model_validator(mode="after")
    def enforce_clean_citations_and_sources(self) -> "MakeResearch":
        valid_map = {
            s.id: s for s in self.sources
            if s.source_type != "company_blog" and s.credibility != "low" and "/blog" not in s.url.lower()
        }

        texts = [
            self.executive_summary,
            *(s.content for s in self.sections),
            *(f"{kf.finding} {kf.importance}" for kf in self.key_findings),
            *self.practical_implications,
            *(f"{l.limitation} {l.impact}" for l in self.limitations),
        ]
        order = []
        for t in texts:
            for group in CITE.findall(t):
                for sid in re.findall(r"S\d+", group):
                    if sid in valid_map and sid not in order:
                        order.append(sid)

        if not order:                      # kuch bhi cite nahi hua, to kuch na badlo
            return self

        remap = {old: f"S{i+1}" for i, old in enumerate(order)}

        def fix(text: str) -> str:
            def _sub(m: re.Match) -> str:
                ids = [remap[s] for s in re.findall(r"S\d+", m.group(1)) if s in remap]
                ids = list(dict.fromkeys(ids))
                return f"[{', '.join(ids)}]" if ids else ""
            out = CITE.sub(_sub, text)
            return re.sub(r"[ \t]+([.,;:])", r"\1", out).strip()

        def fix_ids(ids: list[str]) -> list[str]:
            return [remap[i] for i in ids if i in remap]

        self.executive_summary = fix(self.executive_summary)
        self.freshness_note = fix(self.freshness_note)
        self.practical_implications = [fix(p) for p in self.practical_implications]

        for sec in self.sections:
            sec.content = fix(sec.content)
            sec.source_ids = fix_ids(sec.source_ids)

        for kf in self.key_findings:
            kf.finding = fix(kf.finding)
            kf.importance = fix(kf.importance)
            kf.source_ids = fix_ids(kf.source_ids)

        for lim in self.limitations:
            lim.limitation = fix(lim.limitation)
            lim.impact = fix(lim.impact)

        final_sources = []
        for old_id, new_id in remap.items():
            src = valid_map[old_id]
            src.id = new_id
            final_sources.append(src)

        self.sources = final_sources
        return self
    
class UrlList(BaseModel):
    sources: list[FromUrl] = Field(default_factory=list, description="Filtered, non-duplicate, relevant sources matching the research scope.")


class StateClass(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    Urls: Optional[list[str]]
    snippets: list[str]
    titles: list[str]
    dates: list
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
            temperature=0.2,
            timeout=500
        )

        self.fallbackModel = ChatGoogleGenerativeAI(
            model=self.setting.base_model,
            api_key=self.setting.google_api_key,
            temperature=0.2,
            timeout=500
        )

        self.BaseTool = self.baseModel.bind_tools(tools=self.tools)
        self.FallBackTool = self.fallbackModel.bind_tools(tools=self.tools)

        self.BaseUrl = self.baseModel.with_structured_output(UrlList, include_raw=True)
        self.FallBackUrl = self.fallbackModel.with_structured_output(UrlList, include_raw=True)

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
        return "Enhance prompt not required"

    @staticmethod
    def validate_response(response: dict):
        if response.get("parsing_error"):
            raise ValueError(str(response["parsing_error"]))
        result = response.get("parsed")
        if result is None:
            raise ValueError("Structured output was not returned.")
        return result


    @staticmethod
    def build_sources(state: StateClass) -> str:
        urls = state.get("Urls") or []
        dates = (state.get("dates") or []) + [None] * len(urls)
        return "\n\n".join(
            f"[S{i+1}] {t}\nURL: {u}\nPublished: {d or 'unknown'}\nContent: {s}"
            for i, (u, s, t, d) in enumerate(zip(urls, state.get("snippets", []), state.get("titles", []), dates))
        )
    async def search_one(self, q: str, ):
        try:
            return await search_raw(q)
        except Exception as e:
            print(f"[search_one] '{q}' failed: {e}")
            return []

    async def multi_search(self, queries: list[str], max_sources: int = 15):
        results = await asyncio.gather(
            *[self.search_one(q) for q in queries],
            self.search_one(queries[0]),   # ek extra academic search
        )
        seen, merged = set(), []
        for batch in results:
            for r in batch:
                if r["url"] in seen:
                    continue
                seen.add(r["url"])
                merged.append(r)
        merged.sort(key=lambda r: any(h in r["url"] for h in BLOG_HINTS))   # blogs aakhir mein
        return merged[:max_sources]

    async def enrich(self, sources, top: int = 3):
        def is_valid(url: str) -> bool:
            parts = url.split("://", 1)
            return len(parts) == 2 and parts[0] in ("http", "https") and "@" not in parts[1].split("/")[0]

        valid = [s for s in sources if is_valid(s.get("url", ""))]
        texts = await asyncio.gather(
            *[fetch_page(s["url"], 1500) for s in valid[:top]]
        )
        for s, t in zip(valid[:top], texts):
            if not t.startswith("Error"):
                s["snippet"] = t
        return sources

    async def _run_tools(self, model, system_prompt: str, query: str, p: Optional[dict] = None):
        search_queries = (p or {}).get("queries") or [query]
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
            response = await model.ainvoke(messages)
            usage = getattr(response, "usage_metadata", None) or {}
            total_input_tokens += usage.get("input_tokens", 0)
            total_output_tokens += usage.get("output_tokens", 0)
            messages.append(response)

            route = tools_condition({"messages": [response]})
            if route != "tools":
                break

            tool_result = await self.tool_node.ainvoke({"messages": [response]})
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

    @staticmethod    
    def get_plan_dict(state: StateClass) -> Optional[dict]:
            plan = state.get("planing", [])
            print(f'[PLAN]:{plan}')
            return plan[0] if plan else None
    
    async def makeBaseSearch(self, state: StateClass) -> dict:
        try:
            query = self.get_query(state)
            plan_dict = self.get_plan_dict(state)
            queries = (plan_dict or {}).get("queries") or [query]
            print(f"[DEBUG] queries: {queries}")

            sources = await self.multi_search(queries)
            if not sources:
                raise ValueError("No sources found")
            sources = await self.enrich(sources)

            return {
                "Urls": [s["url"] for s in sources],
                "snippets": [s["snippet"] for s in sources],
                "titles": [s["title"] for s in sources],
                "dates": [s.get("published_date") for s in sources],
                "model_used": [],
                "error": None,
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0),
            }
        except Exception as e:
            return {
                "error": str(e),
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0) + 1
            }

    async def UseFallBackSearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        print("Fallback search active")
        try:
            query = self.get_query(state)
            enhance_prompt = self.enhance_prompt(state.get("analysis"))
            plan = state.get("planing", [])
            plan_dict = self.get_plan_dict(state)
            user_memory = self.memory_manager.get_user_memory(config, store)
            system_prompt = (
                f"{URL_SEARCH_PROMPT}\n\nPlan:\n{plan}\n\n"
                f"Enhanced query:\n{enhance_prompt}\n\nMemory:\n{user_memory}"
            )

            tool_messages, tool_input_tokens, tool_output_tokens = await self._run_tools(
                self.FallBackTool, system_prompt, query, plan_dict
            )

            FallBackResponse = await self.FallBackUrl.ainvoke(tool_messages)
            result = self.validate_response(FallBackResponse)
            usage = self.get_usage(FallBackResponse)

            return {
                "Urls": [s.url for s in result.sources],
                "snippets": [s.snippet or "" for s in result.sources],
                "titles": [s.title for s in result.sources],
                "dates": [s.published_date for s in result.sources],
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
            user_memory = self.memory_manager.get_user_memory(config, store)

            BaseResponse = self.BaseResearch.invoke([
                SystemMessage(content=(
                    f"{DETAILED_RESEARCH_PROMPT}\n\n"
                    f"Plan:\n{plan}\n\n"
                    f"Sources (cite them by these IDs):\n{self.build_sources(state)}\n\n"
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
            user_memory = self.memory_manager.get_user_memory(config, store)

            FallBackResponse = self.FallBackResearch.invoke([
                SystemMessage(content=(
                    f"{DETAILED_RESEARCH_PROMPT}\n\n"
                    f"Plan:\n{plan}\n\n"
                    f"Sources (cite them by these IDs):\n{self.build_sources(state)}\n\n"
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
            {"done": "BaseResearch", "fallback": "UseFallBackSearch", "error": "error_handler"}
        )

        graph.add_conditional_edges(
            "UseFallBackSearch",
            self.routing_after_fallbackSEARCH,
            {"done": "BaseResearch", "error": "error_handler"}
        )

        graph.add_conditional_edges(
            "BaseResearch",
            self.routing_after_processRESEARCH,
            {"done": "finishResearch", "fallback": "makeFallResearch", "error": "error_handler"}
        )

        graph.add_conditional_edges(
            "makeFallResearch",
            self.routing_after_fallbackRESEARCH,
            {"done": "finishResearch", "error": "error_handler"}
        )

        graph.add_edge("finishResearch", END)
        graph.add_edge("error_handler", END)

        return graph.compile(store=memory, checkpointer=checkpointer)