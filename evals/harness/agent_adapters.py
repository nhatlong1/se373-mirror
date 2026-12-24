"""Bridge between the runner and the real agents.

A missing component returns None and the suite records 'not measured' (no simulation).

UC-02: the agent lives in agents/uc02_faq; set the environment variable
EVAL_UC02_AGENT="agents.uc02_faq.agent:create" ("module:factory" form) with
    factory(workspace_id: str, kb_namespace: str | None, llm) -> obj
    obj.answer(question: str, history: list[str]) -> {
        "reply": str,
        "citations": [{"doc_id": str, "section": str, "quote": str}],
        "retrieved": [{"doc_id": str, "chunk_index": int, "score": float, "text": str}]  # in ranking order
    }
"""

from __future__ import annotations

import importlib
import importlib.util
import os
from typing import Any


def load_uc02_factory() -> Any | None:
    spec = os.getenv("EVAL_UC02_AGENT", "")
    if not spec:
        return None
    mod, _, attr = spec.partition(":")
    return getattr(importlib.import_module(mod), attr)


def profile_store_available() -> tuple[bool, str]:
    """Long-term customer profile store (UC-06 section 3.7.a) — checks availability of customer profile module."""
    for name in ("memory.profile", "memory.profiles", "memory.customer_profile"):
        try:
            if importlib.util.find_spec(name):
                return True, name
        except ModuleNotFoundError:
            continue
    return False, "chưa có module hồ sơ khách (memory.profile) — get/update/delete_customer_profile chưa hiện thực"


def profile_eval_wired() -> tuple[bool, str]:
    """Whether live-LLM customer profile graders are wired in the eval harness.

    Module presence (`profile_store_available()`) does not imply eval readiness:
    UC-06 live-LLM runner still skips `profile_evs` (`setup.profiles` adapter not wired)
    and multi-turn runner does not yet grade `expect_final.reuses_profile_any`.
    """
    has_store, detail = profile_store_available()
    if not has_store:
        return False, detail
    return (
        False,
        f"module {detail} đã tồn tại nhưng eval harness chưa nối adapter/grader live-LLM cho hồ sơ khách "
        "(setup.profiles và expect_final.reuses_profile_any chưa được chấm)",
    )


def messenger_webhook_route(path: str) -> bool:
    try:
        from main import app

        # Direct route check or openapi registered path check for FastAPI >= 0.110
        if any(getattr(r, "path", None) == path for r in app.routes):
            return True
        return path in app.openapi().get("paths", {})
    except Exception:  # noqa: BLE001
        return False
