from pydantic import BaseModel, Field
from typing import Optional
# from datetime import datetime, timezone


# layers/models.py
from typing import Literal

Mode = Literal["auto", "writing", "coding", "research", "chat"]

class UserRequest(BaseModel):
    message: str = Field(max_length=4000)
    thread_id: str | None = None
    user_id:str | None = None
    mode: Mode = "auto"          # default: router faisla kare




class ChatResponse(BaseModel):
    reply: dict
    thread_id: Optional[str] = None
    # cached: bool = False
    # model_used: str
    # processing_time: float
    # time_stamp: str = Field(
    #     default_factory=lambda: datetime.now(timezone.utc).isoformat()
    # )



class MetricsCollection(BaseModel):
    total_request: int
    total_error: int
    error_rate: float
    latency_sum: float
    cache_hit_rate: float
    latency_count: int
    input_token: int
    output_token: int


class ErrorResponse(BaseModel):
    error: str
    detail: str | None = None
    user_id: str | None = None
