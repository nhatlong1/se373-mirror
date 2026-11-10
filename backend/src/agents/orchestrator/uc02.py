"""Plug-in point for UC-02 (FAQ / policy with citations). Default agent: agents.uc02_faq.agent:create.

Shares its contract with the eval suite (evals/harness/agent_adapters.py), so an agent written once runs
both in the app and in evals. Set the UC02_AGENT (or EVAL_UC02_AGENT) environment variable to "module:factory":

    factory(workspace_id: str, kb_namespace: str | None, llm) -> obj
    obj.answer(question: str, history: list[str]) -> {
        "reply": str,
        "citations": [{"doc_id": str, "section": str, "quote": str}],
        "retrieved": [...],
    }

With no agent plugged in it returns the "no information yet" reply (the correct UC-02 behaviour for questions
outside the knowledge base) instead of letting the LLM make up a policy.
"""

from __future__ import annotations

import importlib
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("bizcare.orchestrator.uc02")

NO_INFO_REPLY = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị cần tra cứu đơn hàng, lịch hẹn hoặc muốn em ghi nhận yêu cầu cho nhân viên thì cứ nhắn em nhé."
)


@dataclass
class FaqAnswer:
    reply: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    available: bool = (
        False  # False = chưa đặt UC02_AGENT (nhánh FAQ trả "chưa có thông tin")
    )
    meta: dict[str, Any] = field(
        default_factory=dict
    )  # cho trace: no_info, reason, retrieved (không kèm text)


def load_uc02_factory() -> Callable[..., Any] | None:
    spec = os.getenv("UC02_AGENT") or os.getenv("EVAL_UC02_AGENT") or ""
    if not spec:
        return None
    module, _, attr = spec.partition(":")
    return getattr(importlib.import_module(module), attr)


def display_section(title: str, section: str) -> str:
    """A chunk's section usually starts with the document title ("Giới thiệu X > Chi nhánh"): drop the repeated part for a cleaner display."""
    if title and section.startswith(title):
        section = section[len(title) :].lstrip(" >›·-")
    return "" if section == title else section


def format_citations(citations: list[dict[str, Any]]) -> str:
    """Source list appended to the answer: "[1] Document title · Section". Duplicate document + section pairs are merged."""
    lines: list[str] = []
    for c in citations:
        name = c.get("title") or c.get("doc_id")
        section = display_section(name or "", c.get("section") or "")
        where = " · ".join(x for x in (name, section) if x)
        if where and where not in lines:
            lines.append(where)
    return (
        ("\n\nNguồn:\n" + "\n".join(f"[{i}] {w}" for i, w in enumerate(lines, 1)))
        if lines
        else ""
    )


class FaqAnswerer:
    def __init__(
        self, factory: Callable[..., Any] | None = None, llm: Any = None
    ) -> None:
        self._factory = factory if factory is not None else load_uc02_factory()
        self._llm = llm

    @property
    def available(self) -> bool:
        return self._factory is not None

    def answer(self, question: str, workspace_id: str, history: list[str]) -> FaqAnswer:
        if self._factory is None:
            return FaqAnswer(NO_INFO_REPLY)
        try:
            agent = self._factory(workspace_id, None, self._llm)
            out = agent.answer(question, history)
        except Exception as exc:  # noqa: BLE001 - lỗi kho tri thức không được làm hỏng lượt chat
            logger.warning("UC-02 agent failed for %s: %s", workspace_id, exc)
            return FaqAnswer(NO_INFO_REPLY, available=True)
        citations = list(out.get("citations") or [])
        reply = str(out.get("reply") or NO_INFO_REPLY)
        meta = {
            "no_info": bool(out.get("no_info", not citations)),
            "reason": out.get("reason"),
            "attempts": out.get("attempts"),
            "flagged_injection": len(out.get("flagged") or []),
            "retrieved": [
                {
                    k: r.get(k)
                    for k in (
                        "doc_id",
                        "section",
                        "chunk_index",
                        "score",
                        "dense_score",
                        "sparse_score",
                    )
                }
                for r in out.get("retrieved") or []
            ],
        }
        return FaqAnswer(
            reply + format_citations(citations), citations, available=True, meta=meta
        )
