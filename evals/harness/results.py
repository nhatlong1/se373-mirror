"""Common result data types for every suite."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Check:
    """One acceptance criterion. passed=None means NOT MEASURED YET
    (missing LLM key, missing component...) — not a pass.
    """

    name: str
    target: str
    value: Any = None
    passed: bool | None = None
    detail: str = ""
    source: str = ""  # mục trong đề bài / BizCare

    def mark(self) -> str:
        return {True: "PASS", False: "FAIL", None: "N/A"}[self.passed]


@dataclass
class SuiteResult:
    uc: str
    title: str
    status: str = "ok"  # ok | failed | partial | blocked
    checks: list[Check] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    cases: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    blocked_reason: str = ""

    def finalize(self) -> SuiteResult:
        flags = [c.passed for c in self.checks]
        if self.blocked_reason and not any(f is not None for f in flags):
            self.status = "blocked"
        elif any(f is False for f in flags):
            self.status = "failed"
        elif any(f is None for f in flags):
            self.status = "partial"
        else:
            self.status = "ok"
        return self

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["checks"] = [asdict(c) | {"result": c.mark()} for c in self.checks]
        return d
