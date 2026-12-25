"""Classifier using structured output; it knows nothing about individual businesses.

The business profile is passed in on every call.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from core.config import load_agent_config
from core.llm import build_chat_model

from .prompt import REPAIR_TEMPLATE, build_system_prompt, build_user_message
from .schemas import LLMIntentOutput, validate_llm_output
from .tenant import TenantProfile

logger = logging.getLogger(__name__)


class ClassificationFailure(RuntimeError):
    """The model output violates the schema / consistency rules.

    `raw` is the invalid output (if any), fed into the self-repair loop.
    """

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
        self.model = model or load_agent_config().llm_model
        if client is None:
            client = build_chat_model(model=self.model)
        self.client = client
        self.structured = client.with_structured_output(LLMIntentOutput)
        self._now = now

    @property
    def now(self) -> datetime | None:
        """Fixed clock given to the constructor (tests); None = the real current time."""
        return self._now

    def classify(
        self,
        message: str,
        profile: TenantProfile,
        *,
        history: list[str] | None = None,
        previous: Any = None,
        errors: list[str] | None = None,
        config: RunnableConfig | None = None,
    ) -> LLMIntentOutput:
        system = build_system_prompt(profile, self._now)
        user = build_user_message(message, history)
        if errors:
            logger.debug(
                "Running intent classification repair pass workspace_id=%s errors=%d",
                profile.workspace_id,
                len(errors),
            )
            repair = REPAIR_TEMPLATE.format(
                errors="; ".join(e for e in errors if e) or "unknown",
                previous=json.dumps(previous, ensure_ascii=False, default=str),
            )
            user = repair + "\n" + user
        invoke_kwargs = {"config": config} if config is not None else {}
        try:
            raw = self.structured.invoke([("system", system), ("human", user)], **invoke_kwargs)
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "Intent classifier model output rejected workspace_id=%s model=%s: %s",
                profile.workspace_id,
                self.model,
                type(exc).__name__,
            )
            raise ClassificationFailure(f"model output rejected: {exc}") from exc
        try:
            return validate_llm_output(raw)
        except (ValidationError, ValueError, TypeError) as exc:
            logger.warning(
                "Intent classifier output failed validation workspace_id=%s model=%s: %s",
                profile.workspace_id,
                self.model,
                type(exc).__name__,
            )
            raise ClassificationFailure(str(exc), raw=_dump(raw)) from exc
