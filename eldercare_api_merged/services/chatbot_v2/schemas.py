"""Strict structured output schema for the single chatbot v2 model call."""

from pydantic import BaseModel, ConfigDict, Field


class FactUsed(BaseModel):
    """One exact lipid reading cited in the assistant's answer."""

    model_config = ConfigDict(extra="forbid")

    parameter: str = Field(min_length=1)
    date: str = Field(min_length=1)
    value: float


class ChatbotV2Output(BaseModel):
    """Structured response returned by the single chatbot v2 model call."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=4000)
    is_urgent: bool = False
    is_out_of_scope: bool = False
    facts_used: list[FactUsed] = Field(default_factory=list, max_length=60)
