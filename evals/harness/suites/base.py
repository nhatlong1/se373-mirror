"""Shared suite utilities."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from evals.harness.llm import LLMUnavailable, make_model
from evals.harness.metrics import Meter
from evals.harness.results import Check, SuiteResult


class Ctx:
    """Context of one run: the shared model + metrics collector."""

    def __init__(
        self,
        offline: bool = False,
        only: str | None = None,
        tmp_root: Path | None = None,
        coalesce: bool | None = None,
        max_chunks_per_doc: int | None = None,
        session_id: str | None = None,
    ):
        self.offline = offline
        self.only = only
        self.tmp_root = tmp_root or Path(tempfile.gettempdir())
        self.coalesce = coalesce
        self.max_chunks_per_doc = max_chunks_per_doc
        self.session_id = session_id
        self.meter = Meter()
        self._model: tuple[Any, str] | None = None
        self.llm_error = ""
        if offline:
            self.llm_error = "chạy --offline: bỏ qua mọi phần cần LLM"
        else:
            try:
                self._model = make_model(self.meter.collector, session_id=session_id)
            except LLMUnavailable as exc:
                self.llm_error = str(exc)

    @property
    def model(self):
        return self._model[0] if self._model else None

    @property
    def model_name(self) -> str | None:
        return self._model[1] if self._model else None

    def pick(self, cases: list[dict]) -> list[dict]:
        return [c for c in cases if not self.only or self.only in c["id"]]


def llm_checks_na(result: SuiteResult, ctx: Ctx, names: list[tuple[str, str, str]]) -> None:
    """Add the criteria that are 'not measured' because the LLM is missing."""
    result.blocked_reason = result.blocked_reason or f"Thiếu LLM: {ctx.llm_error}"
    for name, target, source in names:
        result.checks.append(Check(name, target, None, None, detail=ctx.llm_error, source=source))


def pct(passed: int, total: int) -> float | None:
    return None if not total else round(passed / total, 4)


def ge(value: float | None, target: float) -> bool | None:
    return None if value is None else value >= target
