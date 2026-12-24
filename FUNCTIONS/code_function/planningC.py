from typing import Literal, Optional
from pydantic import BaseModel, Field
from langchain_google_genai import ChatGoogleGenerativeAI

from layers.config import get_settings
from .promptsC import CODE_ANALYSIS_PROMPT, CODE_PLANNING_PROMPT


class NeedPlan(BaseModel):
    should_plan: bool = Field(
        description="True only for multi-file, ambiguous or algorithmically hard tasks"
    )


class CodeAnalysis(BaseModel):
    task_type: Literal["write", "debug", "refactor", "explain", "review"]
    goal: str
    language: Optional[str] = None
    io_spec: str = Field(description="Input/output format with examples")
    function_signature: Optional[str] = Field(
    default=None,
    description="Exact function/class signature, e.g. solve(nums: list[int], target: int) -> list[int]. None if not a code-writing task."
    )
    edge_cases: list[str]
    constraints: list[str]
    missing_information: list[str]
    needs_clarification: bool

class CodeStep(BaseModel):
    step_id: int
    title: str
    description: str
    files: list[str] = []
    depends_on: list[int] = []
    verification: str = Field(description="Test or command that proves this step is done")


class CodePlan(BaseModel):
    approach: str = Field(description="Chosen algorithm/design and why")
    steps: list[CodeStep]
    test_cases: list[str] = Field(description="Including edge cases, written before the code")
    final_output: str

class CodeBreaker:
    def __init__(self):
        settings = get_settings()
        self.llm = ChatGoogleGenerativeAI(
            model=settings.base_model, api_key=settings.google_api_key, timeout=500
        )
        self.needplan_llm = self.llm.with_structured_output(NeedPlan)
        self.analysis_llm = self.llm.with_structured_output(CodeAnalysis)
        self.plan_llm = self.llm.with_structured_output(CodePlan)

    async def check_need(self, query: str, code: Optional[str] = None,error: Optional[str] = None) -> NeedPlan:
        return await self.needplan_llm.ainvoke(
            f"""Check the request, code and error, and decide if a multi-step plan is required.
Answer True only for complex or multi-part requests, False for simple ones.

User request:
{query}

Code:
{code or "N/A"}

Error:
{error or "N/A"}
"""
        )

    async def make_analysis(self, query: str, code: Optional[str] = None,error: Optional[str] = None) -> CodeAnalysis:
        return await self.analysis_llm.ainvoke(
            f"""{CODE_ANALYSIS_PROMPT}

User request:
{query}

Code:
{code or "N/A"}

Error:
{error or "N/A"}
"""
        )

    async def make_plan(self, query: str, analysis: CodeAnalysis,code: Optional[str] = None) -> CodePlan:
        return await self.plan_llm.ainvoke(
            f"""{CODE_PLANNING_PROMPT}

User request:
{query}

Existing code:
{code or "N/A"}

Analysis:
{analysis.model_dump_json()}

Small steps banao. Har step ki verification likho. Test cases code se pehle likho.
"""
        )


async def create_plan(query: str, code: Optional[str] = None,error: Optional[str] = None) -> tuple[CodePlan, Optional[CodeAnalysis]]:
    breaker = CodeBreaker()

    need = await breaker.check_need(query=query, code=code, error=error)
    if not need.should_plan:
        return CodePlan(
            approach="",
            steps=[],
            test_cases=[],
            final_output="Answer the question directly",
        ), None

    analysis = await breaker.make_analysis(query=query, code=code, error=error)
    plan = await breaker.make_plan(query=query, analysis=analysis, code=code)
    print(f'[PLAN,ANALYSIS]:{plan, analysis}')
    return plan, analysis