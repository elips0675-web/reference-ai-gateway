from pydantic import BaseModel, ConfigDict, Field


class CompleteRequest(BaseModel):
    """tenant_id в теле запрещён: арендатор берётся только из API-ключа."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=20_000)


class CompleteResponse(BaseModel):
    answer: str
    masked_prompt: str
    tokens_in: int
    tokens_out: int
    cost_microusd: int


class UsageResponse(BaseModel):
    events: int
    tokens_in: int
    tokens_out: int
    cost_microusd: int
