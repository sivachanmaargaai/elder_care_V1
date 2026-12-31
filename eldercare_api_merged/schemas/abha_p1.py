"""Local P1 rehearsal contracts; no government identifiers are collected."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Journey = Literal["register", "link"]
Method = Literal["mobile", "abha_number", "aadhaar", "abha_address"]


class P1Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    journey: Journey
    method: Method
    consent: Literal[True]


class P1Verify(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: UUID
    otp: str = Field(pattern=r"^\d{6}$")


class P1Complete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: UUID
    address: str = Field(min_length=5, max_length=64)
