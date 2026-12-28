"""Shared task and result cursors for both tool transports."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class OpsToolTaskBody(BaseModel):
    task_id: str = Field(..., min_length=1, max_length=80)
    wait: float = Field(default=20.0, ge=0, le=60)
    context: dict[str, Any] = Field(default_factory=dict)


class OpsToolResultBody(BaseModel):
    result_id: str = Field(..., min_length=1, max_length=80)
    path: str = Field(default="", max_length=300)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=0, ge=0, le=5000)
    query: str = Field(default="", max_length=200)
    context: dict[str, Any] = Field(default_factory=dict)
