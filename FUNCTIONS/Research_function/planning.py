from pydantic import BaseModel, Field
from typing import Optional
from langchain_google_genai import ChatGoogleGenerativeAI

from layers.config import get_settings

from .prompts import PLAN_REVISION_PROMPT,PROBLEM_ANALYSIS_PROMPT,PLAN_VALIDATION_PROMPT,PROBLEM_PLANNING_PROMPT

class needPlan(BaseModel):
    should_plan: bool = Field(
        description="True only if the query is complex or multi-part and needs a plan"
    )


class ProblemAnalysis(BaseModel):
    should_enhance : bool = Field(description="Enhance the user query and make it enhance for better result if the plan is need to make but the query is very weak")
    enhance_prompt: str = Field(
        default=None,
        description="Improved version of the query. Only fill when should_enhance is True."
    )
    goal: str = Field(description="Main goal of the user")
    requirements: list[str] = Field(description="Important requirements")
    constraints: list[str] = Field(description="Limitations or rules")
    missing_information: list[str] = Field(
        description="Information required before completing the task"
    )


class Task(BaseModel):
    task_id: int
    title: str
    description: str
    depends_on: list[int] = Field(
        description="Task IDs that must finish before this task"
    )


class ProblemPlan(BaseModel):
    tasks: list[Task]
    queries : list[str] = Field(
    description="Exactly 4-6 web search queries search queries must cover different angles",
    min_length=3,
    max_length=6,
)
    final_output: str


class PlanValidation(BaseModel):
    is_valid: bool = Field(description="True if the plan is correct")
    missing_steps: list[str]
    risks: list[str]
    improvement: str

class ProblemBreaker:
    def __init__(self):
        settings = get_settings()
        self.llm = ChatGoogleGenerativeAI(model=settings.base_model, api_key=settings.google_api_key,)

        self.needplan_llm = self.llm.with_structured_output(needPlan)
        self.analysis_llm = self.llm.with_structured_output(ProblemAnalysis)
        self.plan_llm = self.llm.with_structured_output(ProblemPlan)
        self.validation_llm = self.llm.with_structured_output(PlanValidation)

    async def check_need(self, user_request: str) -> needPlan:
        return await self.needplan_llm.ainvoke(
            f"""
Check the user request and decide if a multi-step plan is required.
Answer True only for complex or multi-part requests, False for simple ones.

User request:
{user_request}
"""
        )
    async def analyze_problem(self, user_request: str,documents:Optional[str] = None) -> ProblemAnalysis:
        return await self.analysis_llm.ainvoke(
            f"""
{PROBLEM_ANALYSIS_PROMPT}
User request:
{user_request}
Document (optional):
{documents}
"""
        )


    async def make_plan(self,query:str, analysis: ProblemAnalysis,documents:Optional[str] = None) -> ProblemPlan:  
        enhanced = f"Enhanced query:\n{analysis.enhance_prompt}\n\n" if analysis.should_enhance and analysis.enhance_prompt else ""  # CHANGED
        return await self.plan_llm.ainvoke(                                  
            f"""
{PROBLEM_PLANNING_PROMPT}

Orignal user request:
{query}

Document (optional):
{documents}

Enhanced prompt:
{enhanced}

Goal:
{analysis.goal}

Requirements:
{analysis.requirements}

Constraints:
{analysis.constraints}

Make small tasks. Add dependencies only when needed.
"""
        )

    async def validate_plan(                                                 # CHANGED
        self,
        plan: ProblemPlan,
        analysis: ProblemAnalysis
    ) -> PlanValidation:
        return await self.validation_llm.ainvoke(                            # CHANGED
            f"""
{PLAN_VALIDATION_PROMPT}
Goal:
{analysis.goal}

Requirements:
{analysis.requirements}

Plan:
{plan.model_dump_json()}

Find missing steps, risks, and improvements.
"""
        )

    async def revise_plan(                                                   # CHANGED
        self,
        old_plan: ProblemPlan,
        analysis: ProblemAnalysis,
        validation: PlanValidation
    ) -> ProblemPlan:
        return await self.plan_llm.ainvoke(                                  # CHANGED
            f"""
{PLAN_REVISION_PROMPT}

Goal:
{analysis.goal}

Old plan:
{old_plan.model_dump_json()}

Validation:
{validation.model_dump_json()}

Fix all missing steps and risks.
"""
        )


async def createPlan(query: str,docs:Optional[str] = None) -> tuple[ProblemPlan, Optional[ProblemAnalysis]]:
    breaker = ProblemBreaker()

    need = await breaker.check_need(query)
    if not need.should_plan and not docs:
        return ProblemPlan(
            tasks=[],
            queries=[query],
            final_output="Answer the question directly using search results.",
        ), None

    analysis = await breaker.analyze_problem(user_request=query,documents=docs)
    plan = await breaker.make_plan(query=query, analysis=analysis,documents=docs)
    if not plan.queries:
        plan.queries = [query]
    validation = await breaker.validate_plan(plan, analysis)

    if not validation.is_valid:
        plan = await breaker.revise_plan(
            old_plan=plan, analysis=analysis, validation=validation
        )
        if not plan.queries:
            plan.queries = [query]

    return plan, analysis

# How is Pakistan's solar adoption affecting its national grid and electricity prices?