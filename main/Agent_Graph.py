import asyncio
import base64
import io
import re
from typing import Annotated, Any, Literal, Optional, TypedDict
from urllib.parse import urlparse

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field, model_validator
from pypdf import PdfReader

from FUNCTIONS.Research_function.memory import MemoryManager
from FUNCTIONS.Research_function.planning import ProblemAnalysis, createPlan
from FUNCTIONS.Research_function.prompts import DETAILED_RESEARCH_PROMPT, URL_SEARCH_PROMPT
from FUNCTIONS.Research_function.tools import fetch_page, get_information, get_search, search_raw
from layers.config import get_settings

memory = InMemoryStore()
checkpointer = MemorySaver()

BLOCKED_DOMAINS = (
    "medium.com",
    "substack.com",
    "blogspot.com",
    "wordpress.com",
    "wixsite.com",
    "weebly.com",
    "tumblr.com",
    "dev.to",
    "hashnode.dev",
    "quora.com",
    "reddit.com",
    "linkedin.com/pulse",
)
BLOG_HINTS = ("/blog", "/blogs", "/post/", "/posts/", "blog.", "weblog")
URL_PATTERN = re.compile(r"https?://\S+")
CITE = re.compile(r"\[([^\[\]]*?(?:S\d+|U\d+)[^\[\]]*?)\]")

KEY_FINDINGS_HINTS = (
    "key finding",
    "key findings",
    "only findings",
    "sirf key findings",
    "bas key findings",
    "key findings only",
)


class FromUrl(BaseModel):
    id: str = ""
    title: Optional[str] = None
    url: str
    publisher: Optional[str] = None
    published_date: Optional[str] = None
    snippet: Optional[str] = None
    credibility: Literal["high", "medium", "low"] = "medium"
    source_type: Literal[
        "research_paper",
        "official_report",
        "news",
        "company_blog",
        "government",
        "analysis",
        "other",
    ] = "other"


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
    impact: Optional[str] = None


class MakeResearch(BaseModel):
    title: str
    executive_summary: str
    key_findings: list[KeyFinding] = Field(min_length=1, max_length=7)
    sections: list[ResearchSection] = Field(min_length=1, max_length=6)
    practical_implications: list[str] = Field(default_factory=list)
    limitations: list[ResearchLimitation] = Field(default_factory=list)
    freshness_note: Optional[str] = None
    sources: list[FromUrl] = Field(default_factory=list)

    @model_validator(mode="after")
    def enforce_clean_citations_and_sources(self) -> "MakeResearch":
        valid_map = {
            s.id: s
            for s in self.sources
            if not Research.is_blocked_source(
                url=s.url,
                title=s.title or "",
                snippet=s.snippet or "",
                source_type=s.source_type,
                credibility=s.credibility,
            )
        }

        texts = [
            self.executive_summary or "",
            *(s.content or "" for s in self.sections),
            *(f"{kf.finding} {kf.importance}" for kf in self.key_findings),
            *(self.practical_implications or []),
            *(f"{l.limitation} {l.impact or ''}" for l in self.limitations),
        ]
        order: list[str] = []
        for t in texts:
            for group in CITE.findall(t):
                for sid in re.findall(r"S\d+", group):
                    if sid in valid_map and sid not in order:
                        order.append(sid)

        if not order:
            return self

        remap = {old: f"S{i + 1}" for i, old in enumerate(order)}

        def fix(text: Optional[str]) -> str:
            if not text:
                return ""

            def _sub(m: re.Match) -> str:
                raw_group = m.group(1)
                u_ids = list(dict.fromkeys(re.findall(r"U\d+", raw_group)))
                s_ids = [remap[s] for s in re.findall(r"S\d+", raw_group) if s in remap]
                s_ids = list(dict.fromkeys(s_ids))
                merged = u_ids + s_ids
                return f"[{', '.join(merged)}]" if merged else ""

            out = CITE.sub(_sub, text)
            return re.sub(r"[ \t]+([.,;:])", r"\1", out).strip()

        def fix_ids(ids: list[str]) -> list[str]:
            out: list[str] = []
            for i in ids:
                if i.startswith("U") and i not in out:
                    out.append(i)
                elif i in remap and remap[i] not in out:
                    out.append(remap[i])
            return out

        self.executive_summary = fix(self.executive_summary)
        self.freshness_note = fix(self.freshness_note) if self.freshness_note else None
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
            lim.impact = fix(lim.impact) if lim.impact else None

        final_sources: list[FromUrl] = []
        for old_id, new_id in remap.items():
            src = valid_map[old_id]
            src.id = new_id
            final_sources.append(src)

        self.sources = final_sources
        return self


class UrlList(BaseModel):
    sources: list[FromUrl] = Field(
        default_factory=list,
        description="Filtered, non-duplicate, relevant sources matching the research scope.",
    )


class StateClass(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    Urls: Optional[list[str]]
    snippets: list[str]
    titles: list[str]
    dates: list
    planing: list
    analysis: Optional[ProblemAnalysis]
    user_doc_context: Optional[str]
    user_doc_chunks: list[str]
    user_doc_pages: list[str]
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
            timeout=500,
        )

        self.fallbackModel = ChatGoogleGenerativeAI(
            model=getattr(self.setting, "fallback_model", self.setting.base_model),
            api_key=self.setting.google_api_key,
            temperature=0.2,
            timeout=500,
        )

        self.BaseTool = self.baseModel.bind_tools(tools=self.tools)
        self.FallBackTool = self.fallbackModel.bind_tools(tools=self.tools)

        self.BaseUrl = self.baseModel.with_structured_output(UrlList, include_raw=True)
        self.FallBackUrl = self.fallbackModel.with_structured_output(UrlList, include_raw=True)

        self.BaseResearch = self.baseModel.with_structured_output(MakeResearch, include_raw=True)
        self.FallBackResearch = self.fallbackModel.with_structured_output(MakeResearch, include_raw=True)

        self.graph = self.builgGraph()

    @staticmethod
    def is_key_findings_only(query: str) -> bool:
        q = (query or "").lower()
        return any(h in q for h in KEY_FINDINGS_HINTS)

    @staticmethod
    def is_blocked_source(
        url: str,
        title: str = "",
        snippet: str = "",
        source_type: str = "",
        credibility: str = "",
    ) -> bool:
        if source_type == "company_blog" or credibility == "low":
            return True
        u = (url or "").lower().strip()
        if not u:
            return True
        host = urlparse(u).netloc.lower()
        if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
            return True
        if any(h in u for h in BLOG_HINTS):
            return True
        t = (title or "").lower()
        s = (snippet or "").lower()
        if " personal blog" in t or "opinion blog" in t or "sponsored post" in s:
            return True
        return False

    @staticmethod
    def chunk_text(
        text: str,
        chunk_size: int = 1800,
        overlap: int = 200,
        max_chunks: int = 8,
    ) -> list[str]:
        clean = re.sub(r"\s+", " ", (text or "")).strip()
        if not clean:
            return []
        chunks: list[str] = []
        start = 0
        step = max(1, chunk_size - overlap)
        while start < len(clean) and len(chunks) < max_chunks:
            part = clean[start : start + chunk_size].strip()
            if part:
                chunks.append(part)
            start += step
        return chunks

    @classmethod
    def extract_pdf_pages_and_chunks(cls, message: Any) -> tuple[list[str], list[str]]:
        content = getattr(message, "content", message)
        if not isinstance(content, list):
            return [], []

        pages_out: list[str] = []
        all_chunks: list[str] = []

        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "file" and part.get("data"):
                try:
                    raw = base64.b64decode(part["data"])
                    reader = PdfReader(io.BytesIO(raw))
                    for idx, page in enumerate(reader.pages, start=1):
                        ptxt = (page.extract_text() or "").strip()
                        if ptxt:
                            pages_out.append(f"[Page {idx}] {ptxt}")
                    full_text = "\n\n".join(pages_out)
                    all_chunks.extend(cls.chunk_text(full_text))
                except Exception as e:
                    print(f"[extract_pdf_pages_and_chunks] PDF parse failed: {e}")

        return pages_out, all_chunks

    @staticmethod
    def get_query(state: StateClass) -> str:
        for message in reversed(state.get("messages", [])):
            if isinstance(message, HumanMessage):
                content = message.content
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    parts = [
                        p.get("text", "")
                        for p in content
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    return " ".join(t for t in parts if t).strip()
                return str(content)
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
        blocks: list[str] = []

        chunks = state.get("user_doc_chunks") or []
        if chunks:
            chunk_lines = "\n".join(f"[U1-C{i+1}] {c}" for i, c in enumerate(chunks))
            blocks.append(f"[U1 - Uploaded PDF Chunks]\n{chunk_lines}")
        elif state.get("user_doc_context"):
            blocks.append(state["user_doc_context"])

        for i, (u, s, t, d) in enumerate(
            zip(urls, state.get("snippets", []), state.get("titles", []), dates)
        ):
            blocks.append(
                f"[S{i + 1}] {t or 'Untitled'}\nURL: {u}\nPublished: {d or 'unknown'}\nContent: {s}"
            )
        return "\n\n".join(blocks)

    async def search_one(self, q: str):
        try:
            return await search_raw(q)
        except Exception as e:
            print(f"[search_one] '{q}' failed: {e}")
            return []

    async def multi_search(self, queries: list[str], max_sources: int = 15):
        extra = [self.search_one(queries[0])] if queries else []
        results = await asyncio.gather(
            *[self.search_one(q) for q in queries],
            *extra,
        )
        seen, merged = set(), []
        for batch in results:
            for r in batch or []:
                url = (r.get("url") or "").strip()
                title = r.get("title") or ""
                snippet = r.get("snippet") or ""
                if not url or url in seen:
                    continue
                if self.is_blocked_source(url=url, title=title, snippet=snippet):
                    continue
                seen.add(url)
                merged.append(r)
        return merged[:max_sources]

    async def enrich(self, sources, top: int = 6):
        def is_valid(url: str) -> bool:
            parts = url.split("://", 1)
            return len(parts) == 2 and parts[0] in ("http", "https") and "@" not in parts[1].split("/")[0]

        valid = [s for s in sources if is_valid(s.get("url", ""))]
        texts = await asyncio.gather(
            *[fetch_page(s["url"], 3500) for s in valid[:top]]
        )
        for s, t in zip(valid[:top], texts):
            if t and not str(t).startswith("Error"):
                s["snippet"] = t
        return sources

    async def _run_tools(self, model, system_prompt: str, query: str, p: Optional[dict] = None):
        search_queries = (p or {}).get("queries") or [query]
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(
                content=(
                    f"User question:\n{query}\n\n"
                    "Search using these queries:\n" + "\n".join(f"- {q}" for q in search_queries)
                )
            ),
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

    async def IngestUserSource(self, state: StateClass) -> dict:
        last_msg = state["messages"][-1]
        query = self.get_query(state)
        pages, chunks = self.extract_pdf_pages_and_chunks(last_msg)
        urls = list(dict.fromkeys(URL_PATTERN.findall(query)))

        parts: list[str] = []
        if chunks:
            parts.append("[U1 - Uploaded PDF]\n" + "\n\n".join(f"[C{i+1}] {c}" for i, c in enumerate(chunks)))

        if urls:
            fetched = await asyncio.gather(*(fetch_page(u, 4000) for u in urls[:2]))
            url_blocks = []
            for u, content in zip(urls[:2], fetched):
                clean_content = content if content and not str(content).startswith("Error") else "Fetch failed or inaccessible."
                url_blocks.append(f"URL: {u}\nContent: {clean_content}")
                chunks.extend(self.chunk_text(clean_content, chunk_size=1500, overlap=150, max_chunks=4))
            parts.append("[U1 - User-Provided URL]\n" + "\n\n".join(url_blocks))

        return {
            "user_doc_context": "\n\n".join(parts) if parts else None,
            "user_doc_chunks": chunks,
            "user_doc_pages": pages,
        }

    async def makePlan(self, state: StateClass) -> dict:
        try:
            query = self.get_query(state)
            docs = state.get("user_doc_context")
            out = await createPlan(query, docs=docs)
            plan, analysis = out if isinstance(out, tuple) else (out, None)
            return {"planing": [plan.model_dump()], "analysis": analysis}
        except Exception as e:
            print(f"[makePlan] failed: {e}")
            return {"planing": [], "analysis": None}

    @staticmethod
    def get_plan_dict(state: StateClass) -> Optional[dict]:
        plan = state.get("planing", [])
        print(f"[PLAN]:{plan}")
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
                "snippets": [s.get("snippet") or "" for s in sources],
                "titles": [s.get("title") or "Untitled" for s in sources],
                "dates": [s.get("published_date") for s in sources],
                "model_used": [],
                "error": None,
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0),
            }
        except Exception as e:
            return {
                "error": str(e),
                "retry_countSimpleSearch": state.get("retry_countSimpleSearch", 0) + 1,
            }

    async def UseFallBackSearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        print("Fallback search active")
        try:
            query = self.get_query(state)
            enhance_prompt = self.enhance_prompt(state.get("analysis"))
            plan = state.get("planing", [])
            plan_dict = self.get_plan_dict(state)
            user_memory = self.memory_manager.get_user_memory(config, store)
            doc_ctx = state.get("user_doc_context") or "None"
            system_prompt = (
                f"{URL_SEARCH_PROMPT}\n\nPlan:\n{plan}\n\n"
                f"Enhanced query:\n{enhance_prompt}\n\nUser Source [U1]:\n{doc_ctx}\n\nMemory:\n{user_memory}"
            )

            tool_messages, tool_input_tokens, tool_output_tokens = await self._run_tools(
                self.FallBackTool, system_prompt, query, plan_dict
            )

            FallBackResponse = await self.FallBackUrl.ainvoke(tool_messages)
            result = self.validate_response(FallBackResponse)
            usage = self.get_usage(FallBackResponse)

            filtered_sources = [
                s
                for s in result.sources
                if not self.is_blocked_source(
                    url=s.url,
                    title=s.title or "",
                    snippet=s.snippet or "",
                    source_type=s.source_type,
                    credibility=s.credibility,
                )
            ]

            return {
                "Urls": [s.url for s in filtered_sources],
                "snippets": [s.snippet or "" for s in filtered_sources],
                "titles": [s.title or "Untitled" for s in filtered_sources],
                "dates": [s.published_date for s in filtered_sources],
                "model_used": [getattr(self.setting, "fallback_model", self.setting.base_model)],
                "error": None,
                "input_tokens": state.get("input_tokens", 0) + tool_input_tokens + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + tool_output_tokens + usage.get("output_tokens", 0),
            }
        except Exception as e:
            return {"error": str(e)}

    def _build_research_messages(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> list:
        query = self.get_query(state)
        plan = state.get("planing", [])
        user_memory = self.memory_manager.get_user_memory(config, store)
        focus_rule = (
            "MODE: KEY FINDINGS ONLY. Keep key_findings sharp and primary; keep sections and prose minimal."
            if self.is_key_findings_only(query)
            else "MODE: FULL AUDIT & RESEARCH. Cite [U1] for user-provided source and [S1..Sn] for external evidence."
        )
        return [
            SystemMessage(
                content=(
                    f"{DETAILED_RESEARCH_PROMPT}\n\n{focus_rule}\n\n"
                    f"Plan:\n{plan}\n\n"
                    f"Sources (cite [U1] for user doc/URL and [S1..Sn] for external sources):\n{self.build_sources(state)}\n\n"
                    f"Memory:\n{user_memory}"
                )
            ),
            HumanMessage(content=query),
        ]

    def makeBaseResearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            BaseResponse = self.BaseResearch.invoke(
                self._build_research_messages(state, config, store)
            )
            result = self.validate_response(BaseResponse)
            usage = self.get_usage(BaseResponse)

            return {
                "research_result": result,
                "model_used": [self.setting.base_model],
                "error": None,
                "retry_countResearch": state.get("retry_countResearch", 0),
                "input_tokens": state.get("input_tokens", 0) + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + usage.get("output_tokens", 0),
            }
        except Exception as e:
            return {
                "retry_countResearch": state.get("retry_countResearch", 0) + 1,
                "error": str(e),
            }

    def makeFallResearch(self, state: StateClass, config: RunnableConfig, store: BaseStore) -> dict:
        try:
            FallBackResponse = self.FallBackResearch.invoke(
                self._build_research_messages(state, config, store)
            )
            result = self.validate_response(FallBackResponse)
            usage = self.get_usage(FallBackResponse)

            return {
                "research_result": result,
                "model_used": [getattr(self.setting, "fallback_model", self.setting.base_model)],
                "error": None,
                "input_tokens": state.get("input_tokens", 0) + usage.get("input_tokens", 0),
                "output_tokens": state.get("output_tokens", 0) + usage.get("output_tokens", 0),
            }
        except Exception as e:
            return {"error": str(e)}

    def error_handler(self, state: StateClass) -> dict:
        return {
            "messages": [
                AIMessage(content="I ran into a problem while processing that request.")
            ],
            "error": state.get("error") or "Unknown error",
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
        graph.add_node("IngestUserSource", self.IngestUserSource)
        graph.add_node("Plan", self.makePlan)
        graph.add_node("BaseSearch", self.makeBaseSearch)
        graph.add_node("UseFallBackSearch", self.UseFallBackSearch)
        graph.add_node("BaseResearch", self.makeBaseResearch)
        graph.add_node("makeFallResearch", self.makeFallResearch)
        graph.add_node("error_handler", self.error_handler)
        graph.add_node("finishResearch", self.finishResearch)

        graph.add_edge(START, "Memory")
        graph.add_edge("Memory", "IngestUserSource")
        graph.add_edge("IngestUserSource", "Plan")
        graph.add_edge("Plan", "BaseSearch")

        graph.add_conditional_edges(
            "BaseSearch",
            self.routing_after_processSEARCH,
            {"done": "BaseResearch", "fallback": "UseFallBackSearch", "error": "error_handler"},
        )

        graph.add_conditional_edges(
            "UseFallBackSearch",
            self.routing_after_fallbackSEARCH,
            {"done": "BaseResearch", "error": "error_handler"},
        )

        graph.add_conditional_edges(
            "BaseResearch",
            self.routing_after_processRESEARCH,
            {"done": "finishResearch", "fallback": "makeFallResearch", "error": "error_handler"},
        )

        graph.add_conditional_edges(
            "makeFallResearch",
            self.routing_after_fallbackRESEARCH,
            {"done": "finishResearch", "error": "error_handler"},
        )

        graph.add_edge("finishResearch", END)
        graph.add_edge("error_handler", END)

        return graph.compile(store=memory, checkpointer=checkpointer)