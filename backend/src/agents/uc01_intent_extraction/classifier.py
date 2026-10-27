"""OpenAI-backed structured classifier."""

import json
import os
from typing import Any

from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from .prompt import REPAIR_PROMPT, SYSTEM_PROMPT, get_system_prompt
from .schemas import IntentResult, validate_result
from .validators import entity_validation_errors


class ClassificationFailure(RuntimeError):
    """Raised when classification output fails validation."""


class IntentClassifier:
    """Classify user messages into the UC-01 intent schema."""

    def __init__(self, model: str | None = None, client: Any = None):
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        self.client = client
        if self.client is None:
            self.client = ChatOpenAI(model=self.model, temperature=0)
        self.structured = self.client.with_structured_output(IntentResult)

    def classify(
        self,
        message: str,
        previous: Any = None,
        errors: list[str] | None = None,
        workspace: str | None = None,
    ) -> IntentResult:
        sys_prompt = get_system_prompt(workspace) if workspace else SYSTEM_PROMPT
        if previous is None:
            messages = [("system", sys_prompt), ("human", message)]
        else:
            repair = REPAIR_PROMPT.format(
                errors="; ".join(errors or []),
                previous=json.dumps(
                    previous,
                    ensure_ascii=False,
                    default=str,
                ),
                message=message,
            )
            messages = [("system", sys_prompt), ("human", repair)]

        raw = self.structured.invoke(messages)
        try:
            result = validate_result(raw)
        except (ValidationError, ValueError, TypeError) as exc:
            raise ClassificationFailure(str(exc)) from exc

        errors = entity_validation_errors(result)
        if errors:
            raise ClassificationFailure("; ".join(errors))
        return result
