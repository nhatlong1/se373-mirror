"""skills/ticket-triage contract: required sections, sibling files, enums in sync with code, safe script."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from ticket_support import wrong_color

from schemas.ticket import Category, Priority, TicketDraft, TicketStatus
from tools import TICKET_TOOLS
from tools.ticket_rules import check_ticket

SKILL = Path(__file__).resolve().parents[3] / "skills" / "ticket-triage"
SKILL_MD = (SKILL / "SKILL.md").read_text(encoding="utf-8")


def load_script():
    spec = importlib.util.spec_from_file_location(
        "validate_ticket", SKILL / "scripts" / "validate_ticket.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode, before = (
        True,
        sys.dont_write_bytecode,
    )  # no __pycache__ inside the skill folder
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def test_skill_contract_has_all_required_sections():
    front = re.match(r"^---\n(.*?)\n---\n", SKILL_MD, re.DOTALL)
    assert (
        front
        and "name: ticket-triage" in front.group(1)
        and "description:" in front.group(1)
    )
    for heading in (
        "Purpose",
        "When to Use",
        "Inputs and Outputs",
        "Step-by-Step Execution Workflow",
        "Constraints and Negative Triggers",
        "Concrete Examples",
        "Final Check",
    ):
        assert re.search(rf"^## {heading}", SKILL_MD, re.MULTILINE), heading


def test_skill_sibling_files_exist():
    for path in set(
        re.findall(r"`((?:references|scripts|assets)/[\w./-]+)`", SKILL_MD)
    ):
        assert (SKILL / path).is_file(), path


def test_skill_lists_exactly_the_code_enums_and_tools():
    taxonomy = (SKILL / "references" / "triage-taxonomy.md").read_text(encoding="utf-8")
    tools_ref = (SKILL / "references" / "ticket-tools.md").read_text(encoding="utf-8")
    for value in [*Category, *Priority, *TicketStatus]:
        assert f"`{value}`" in taxonomy, value
    for tool in TICKET_TOOLS:
        assert f"`{tool}`" in tools_ref and f"`{tool}" in SKILL_MD, tool

    template = json.loads(
        (SKILL / "assets" / "ticket-response-template.json").read_text(encoding="utf-8")
    )
    props = template["properties"]
    assert props["category"]["enum"] == list(Category)
    assert props["priority"]["enum"] == list(Priority)
    assert props["ticket_status"]["enum"] == list(TicketStatus)


def test_skill_script_runs_no_commands():
    tree = ast.parse(
        (SKILL / "scripts" / "validate_ticket.py").read_text(encoding="utf-8")
    )
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported |= {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert imported <= {"__future__", "argparse", "json", "re", "sys"}
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not calls & {"eval", "exec", "open", "__import__", "compile"}


@pytest.mark.parametrize(
    "override",
    [
        {},
        {"summary": "x" * 301},
        {"summary": "Hoa giao sai màu"},
        {"details": ""},
        {"priority_reason": "gấp"},
        {
            "summary": "Bó hoa giao hồng trắng thay vì hồng đỏ như đã đặt; khách muốn đổi đúng màu."
        },
        {
            "summary": "Đơn MM10001 giao sai màu, khách muốn đổi; gọi lại số 0912 345 678 giúp khách."
        },
        {"category": "health_safety", "priority": "normal"},
        {"category": "health_safety", "priority": "urgent"},
        {"related_order_or_booking": None},
    ],
)
def test_skill_script_agrees_with_platform_validator(override):
    args = wrong_color(**override)
    draft = TicketDraft.model_validate({k: v for k, v in args.items() if k != "phone"})
    script = load_script().validate(
        args["category"],
        args["priority"],
        args["priority_reason"],
        args["summary"],
        args["details"],
        args["related_order_or_booking"],
    )
    assert script["valid"] == (check_ticket(draft) == [])


def test_skill_has_no_business_data():
    for path in SKILL.rglob("*"):
        if path.suffix in {".md", ".json", ".py"}:
            text = path.read_text(encoding="utf-8").lower()
            for business in (
                "mộc miên",
                "iron việt",
                "moc-mien",
                "iron-viet",
                "mm10",
                "bks0",
            ):
                assert business not in text, (path.name, business)
