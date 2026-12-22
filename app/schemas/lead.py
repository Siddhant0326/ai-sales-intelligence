from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    industry: str | None
    employee_count: int | None
    location: str | None


class InteractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    direction: str
    content: str
    occurred_at: datetime


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    title: str | None
    source: str | None
    status: str
    created_at: datetime
    company: CompanyOut | None


class LeadDetailOut(LeadOut):
    interactions: list[InteractionOut]


class LeadCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=255)
    title: str | None = None
    source: str | None = None
    company_id: int | None = None


class InteractionCreate(BaseModel):
    type: Literal["email", "call", "meeting", "web_visit"]
    direction: Literal["inbound", "outbound"]
    content: str = Field(min_length=1)
    occurred_at: datetime | None = None