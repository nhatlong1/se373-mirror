"""Unit tests ensuring all evaluation datasets comply strictly with unified Pydantic schemas."""

import json
from pathlib import Path

from evals.schemas import KBEvalCase, UC01EvalCase, UC03EvalCase

EVALS_DIR = Path(__file__).resolve().parents[3] / "evals"


def _read_cases(path: Path) -> list[dict]:
    assert path.exists(), f"File {path} not found"
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_uc01_cases_schema():
    cases = _read_cases(EVALS_DIR / "uc01" / "cases.jsonl")
    assert len(cases) >= 15
    workspaces = set()
    for case in cases:
        parsed = UC01EvalCase.model_validate(case)
        assert parsed.id
        assert len(parsed.messages) >= 1
        assert len(parsed.accept) >= 1
        workspaces.add(parsed.workspace)
    assert workspaces == {"iron-viet-fitness", "moc-mien-florist"}


def test_uc03_official_cases_schema():
    cases = _read_cases(EVALS_DIR / "uc03" / "cases.jsonl")
    assert len(cases) >= 20
    workspaces = set()
    for case in cases:
        parsed = UC03EvalCase.model_validate(case)
        assert parsed.id
        assert len(parsed.messages) >= 1
        assert len(parsed.accept) >= 1
        workspaces.add(parsed.workspace)
    assert workspaces == {"iron-viet-fitness", "moc-mien-florist"}


def test_uc03_calib_cases_schema():
    cases = _read_cases(EVALS_DIR / "uc03" / "calib_cases.jsonl")
    assert len(cases) >= 30
    workspaces = set()
    for case in cases:
        parsed = UC03EvalCase.model_validate(case)
        assert parsed.id
        assert len(parsed.messages) >= 1
        assert len(parsed.accept) >= 1
        workspaces.add(parsed.workspace)
    assert workspaces == {"iron-viet-fitness", "moc-mien-florist"}


def test_kb_cases_schema():
    cases = _read_cases(EVALS_DIR / "kb" / "cases.jsonl")
    assert len(cases) >= 10
    workspaces = set()
    for case in cases:
        parsed = KBEvalCase.model_validate(case)
        assert parsed.id
        assert len(parsed.messages) >= 1
        assert len(parsed.accept) >= 1
        workspaces.add(parsed.workspace)
    assert workspaces == {"iron-viet-fitness", "moc-mien-florist"}
