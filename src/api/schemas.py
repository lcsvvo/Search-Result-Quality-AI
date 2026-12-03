"""Strict external validation; all model outputs reuse STEP 2 dataclasses."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.integration.schemas import InputError, RequestLimits, SearchRequest

API_LIMITS = RequestLimits(max_results=20, max_body_chars=100_000, max_total_chars=400_000)
MAX_REQUEST_BYTES = 2 * 1024 * 1024


class ResultInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    result_id: str = Field(min_length=1, max_length=256)
    title: str = Field(max_length=API_LIMITS.max_title_chars)
    snippet: str = Field(max_length=API_LIMITS.max_snippet_chars)
    url: str | None = Field(default=None, max_length=8192)
    body: str | None = Field(default=None, max_length=API_LIMITS.max_body_chars)
    body_status: Literal["complete", "partial", "failed", "not_requested"] = "not_requested"

    @model_validator(mode="after")
    def check_body(self):
        if self.body_status in ("complete", "partial"):
            if not self.body or not self.body.strip():
                raise ValueError("body_required")
        elif self.body is not None:
            raise ValueError("unexpected_body")
        return self


class AnalyzeInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    query: str = Field(min_length=1, max_length=API_LIMITS.max_query_chars)
    results: list[ResultInput] = Field(max_length=API_LIMITS.max_results)

    def to_internal(self):
        return SearchRequest.from_dict(self.model_dump(), limits=API_LIMITS)

    @model_validator(mode="after")
    def check_contract(self):
        try:
            self.to_internal()
        except InputError:
            raise ValueError("invalid_analysis_request") from None
        return self


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    analysis_ready: bool
    mode: Literal["real", "mock"]


class ModelStatus(BaseModel):
    model_name: str
    model_version: str | None
    mode: Literal["real", "mock"]
    is_mock: bool
    loaded: bool
    inference_ready: bool
    configuration_ready: bool
    loading_status: Literal["loaded", "unavailable", "error"]
    error: str | None


class ModelsResponse(BaseModel):
    model_profile: str = "final"
    mode: Literal["real", "mock"]
    analysis_ready: bool
    models: dict[str, ModelStatus]


class ErrorResponse(BaseModel):
    detail: str
