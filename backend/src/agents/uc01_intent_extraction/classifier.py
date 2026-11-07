"""Bộ phân loại dùng structured output; không biết gì về từng tiệm (hồ sơ tiệm đưa vào mỗi lần gọi)."""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from .prompt import REPAIR_TEMPLATE, build_system_prompt, build_user_message
from .schemas import LLMIntentOutput, validate_llm_output
from .tenant import TenantProfile


class ClassificationFailure(RuntimeError):
    """Output của model sai schema/nhất quán. `raw` là output sai (nếu có) để đưa vào vòng tự sửa."""

    def __init__(self, message: str, raw: Any = None):
        super().__init__(message)
        self.raw = raw


def _dump(raw: Any) -> Any:
    if hasattr(raw, "model_dump"):
        return raw.model_dump(mode="json")
    return raw


class IntentClassifier:
    def __init__(
        self,
        model: str | None = None,
        client: Any = None,
        now: datetime | None = None,
    ):
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        if client is None:
            from langchain_openai import ChatOpenAI

            client = ChatOpenAI(model=self.model, temperature=0)
        self.client = client
        self.structured = client.with_structured_output(LLMIntentOutput)
        self._now = now

    def classify(
        self,
        message: str,
        profile: TenantProfile,
        *,
        history: list[str] | None = None,
        previous: Any = None,
        errors: list[str] | None = None,
    ) -> LLMIntentOutput:
        system = build_system_prompt(profile, self._now)
        user = build_user_message(message, history)
        if errors:
            repair = REPAIR_TEMPLATE.format(
                errors="; ".join(e for e in errors if e) or "unknown",
                previous=json.dumps(previous, ensure_ascii=False, default=str),
            )
            user = repair + "\n" + user
        try:
            raw = self.structured.invoke([("system", system), ("human", user)])
        except (ValidationError, ValueError, TypeError) as exc:
            raise ClassificationFailure(f"model output rejected: {exc}") from exc
        try:
            return validate_llm_output(raw)
        except (ValidationError, ValueError, TypeError) as exc:
            raise ClassificationFailure(str(exc), raw=_dump(raw)) from exc
