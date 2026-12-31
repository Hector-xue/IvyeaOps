"""Admin-only shopping monitoring HTTP surface."""
from __future__ import annotations

import re
from typing import Literal, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.errors import ServiceError
from app.services import shopping, shopping_insights, shopping_storage as store

router = APIRouter()


class Limits(BaseModel):
    daily_limit: int = Field(ge=0, le=10000000, strict=True)
    reserve: int = Field(ge=0, le=10000000, strict=True)
    api_key: Optional[SecretStr] = None


class Question(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=500)
    mode: Literal["natural", "control", "asin"]
    kind: Literal["category", "scene", "budget", "feature", "pain", "compare", "accuracy", "combo"]


class Draft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: str = ""
    version: int = 0
    name: str = Field(min_length=1, max_length=100)
    asin: str = Field(pattern="^[A-Z0-9]{10}$")
    site: Literal["US", "JP"]
    brand: str = Field(min_length=1, max_length=80)
    facts: str = Field(default="", max_length=20000)
    competitors: list[str] = Field(default_factory=list, max_length=30)
    questions: list[Question] = Field(default_factory=list, max_length=50)
    repeats: int = Field(default=1, ge=1, le=10, strict=True)
    frequency: Literal["off", "daily", "weekly"] = "off"
    archived: bool = False

    def task(self, generate=False):
        if any(a == self.asin or not re.fullmatch("[A-Z0-9]{10}", a) for a in self.competitors):
            raise ServiceError(400, "请检查竞品 ASIN")
        if generate:
            return self.model_dump()
        if not self.questions:
            raise ServiceError(400, "请至少配置一道问题")
        seen = set()
        for q in self.questions:
            key = (" ".join(q.prompt.casefold().split()), q.mode == "asin")
            if key in seen:
                raise ServiceError(400, "问题重复，请使用重复采样次数")
            seen.add(key)
            if q.mode == "asin" and self.site != "US":
                raise ServiceError(400, "指定商品问答仅支持美国站")
            if q.mode == "natural" and (q.kind in ("compare", "accuracy") or self.asin in q.prompt.upper()
                    or any(a in q.prompt.upper() for a in self.competitors)
                    or re.search(r"(?<![a-z0-9])" + re.escape(self.brand) + r"(?![a-z0-9])", q.prompt, re.I)):
                raise ServiceError(400, "带有目标商品、品牌或对比提示的问题请改用对照或指定 ASIN 模式")
        return self.model_dump()


class TaskRef(BaseModel):
    task_id: str


class Execute(TaskRef):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{12,96}$")
    version: int
    change_id: str = ""
    retry_run_id: str = ""


class Stop(BaseModel):
    run_id: str


class Change(TaskRef):
    before: str = Field(max_length=50000)
    after: str = Field(max_length=50000)
    changed: float


@router.get("/settings")
def settings():
    return store.public_settings()


@router.post("/settings")
def configure(body: Limits):
    secret = body.api_key.get_secret_value() if body.api_key is not None else None
    return store.configure(secret, body.daily_limit, body.reserve)


@router.post("/check")
async def check():
    return await shopping.check()


@router.get("/tasks")
def tasks():
    return store.tasks()


@router.post("/tasks")
def save(body: Draft):
    return store.save(body.task())


@router.post("/questions")
async def questions(body: Draft):
    return {"questions": await shopping_insights.questions(body.task(generate=True))}


@router.post("/run")
async def start(body: Execute):
    return shopping.start(**body.model_dump())


@router.post("/stop")
def stop(body: Stop):
    return shopping.stop(body.run_id)


@router.get("/board")
def board(task_id: str = "", mode: str = "", kind: str = "", start: str = "", end: str = "",
          asin: str = "", site: str = "", run_id: str = "", page: int = Query(1, ge=1), prompt: str = ""):
    return shopping.board(task_id, mode, kind, start, end, asin, site, run_id, page, prompt)


@router.get("/samples/{sample_id}")
def sample(sample_id: str):
    return shopping.sample(sample_id)


@router.post("/changes")
def change(body: Change):
    return store.change(**body.model_dump())


@router.post("/analyze")
async def analyze(body: TaskRef):
    return await shopping.analyze(body.task_id)
