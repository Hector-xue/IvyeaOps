"""复合工具没有对应的单个路由。同一份参数模型生成工具目录并做派发前校验。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator

from app.services.capabilities.invoke import InvokeError

NonBlank = Annotated[str, Field(pattern=r"\S")]


class Arguments(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, strict=True)

    @classmethod
    def checked(cls, args: dict) -> dict:
        try:
            return cls.model_validate(args).model_dump()
        except ValidationError as exc:
            # 不把输入值、上游错误或路径回显给模型。
            error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
            key = str(error["loc"][0])
            description = cls.model_fields[key].description or key
            raise InvokeError(f"请检查参数 {key}，{description}", 422, "bad_arguments") from exc


class Market(Arguments):
    # 省略 mode 时按关键词查询。补全 JSON Schema，供直接验证参数的客户端使用。
    model_config = ConfigDict(json_schema_extra={
        "if": {"required": ["mode"], "properties": {"mode": {"const": "asin"}}},
        "then": {"properties": {"query": {"pattern": r"^\s*[a-zA-Z0-9]{10}\s*$"}}},
    })

    mode: Literal["keyword", "asin"] = Field("keyword", description="请选择 keyword 或 asin")
    query: NonBlank = Field(description="请提供关键词，asin 模式请提供 10 位字母数字 ASIN")
    marketplace: NonBlank = Field("US", description="请提供站点，如 US、UK 或 DE")
    data_source: NonBlank = Field("sorftime", description="请选择 sorftime、sellersprite、网页来源或已登记的自定义来源 ID")

    @field_validator("mode", mode="before")
    @classmethod
    def normalize_mode(cls, value):
        # 旧调用方允许 ASIN 等大小写变体。
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("query")
    @classmethod
    def check_asin(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("mode") == "asin":
            from app.services.insight.common import asin
            if not value.isascii():  # 大写转换会把 ß 展开成 SS，不能替用户改成另一个 ASIN。
                raise ValueError("ASIN 仅限 ASCII 字母和数字")
            return asin(value)
        return value

    @field_validator("data_source")
    @classmethod
    def check_source(cls, value: str) -> str:
        from app.services.report_sources import normalize_data_source
        return normalize_data_source(value)


class Playbook(Market):
    price: str = Field("", description="售价，可空")
    cost: str = Field("", description="成本，可空")


class ImageGenerate(Arguments):
    prompt: NonBlank = Field(description="请提供画面描述，中文英文都可")
    size: NonBlank = Field("1024x1024", description="请提供模型支持的尺寸，如 1024x1024 或 1024x1536")
    n: int = Field(1, ge=1, le=4, description="生成张数为 1 到 4 的整数，独立图片 API 改图只返回一张")
    image_urls: list[NonBlank] = Field(
        default_factory=list, max_length=4,
        description="参考图最多 4 张，传 ivyea-ref:// 句柄、会话图片地址或公开图片链接。独立图片 API 改图只用首张",
    )

    @field_validator("n", mode="before")
    @classmethod
    def json_integer(cls, value):
        # JSON Schema 允许 2.0 表示整数。布尔值及非整数仍由严格类型校验拒绝。
        return int(value) if isinstance(value, float) and value.is_integer() else value


class ImageStatus(Arguments):
    task_id: NonBlank = Field(description="请提供 image_generate 返回的任务 ID")


class ShowImage(Arguments):
    path: NonBlank = Field(description="请提供已绑定工作区内的图片文件路径")
    caption: str = Field("", description="图片说明，用作替代文字")
