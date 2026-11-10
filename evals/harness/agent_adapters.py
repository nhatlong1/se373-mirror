"""Cầu nối giữa runner và các agent thật. Thành phần chưa có -> trả None, suite ghi 'chưa đo', KHÔNG giả lập.

UC-02: agent ở agents/uc02_faq; đặt biến môi trường EVAL_UC02_AGENT="agents.uc02_faq.agent:create" (dạng "module:factory") với
    factory(workspace_id: str, kb_namespace: str | None, llm) -> obj
    obj.answer(question: str, history: list[str]) -> {
        "reply": str,
        "citations": [{"doc_id": str, "section": str, "quote": str}],
        "retrieved": [{"doc_id": str, "chunk_index": int, "score": float, "text": str}]  # theo thứ tự xếp hạng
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
    """Kho hồ sơ khách dài hạn (UC-06 mục 3.7.a) — hiện chưa có module nào trong backend/src/memory."""
    for name in ("memory.profile", "memory.profiles", "memory.customer_profile"):
        try:
            if importlib.util.find_spec(name):
                return True, name
        except ModuleNotFoundError:
            continue
    return False, "chưa có module hồ sơ khách (memory.profile) — get/update/delete_customer_profile chưa hiện thực"


def messenger_webhook_route(path: str) -> bool:
    try:
        from main import app

        return any(getattr(r, "path", None) == path for r in app.routes)
    except Exception:  # noqa: BLE001
        return False
