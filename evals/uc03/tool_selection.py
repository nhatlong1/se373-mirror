"""UC-03 eval (P1-T4): does the LLM choose the right lookup tool ON ITS OWN
and fill in the right parameters? Target >= 90%.

The LLM is given all 7 UC-03 tools (4 read + 3 write) and decides by itself whether to call any of them:
tool_choice is NOT forced, it relies only on the tool descriptions. Each scenario is a conversation snippet with the
acceptable answers; we score the LLM's FIRST tool call, or the absence of a tool call when it should have asked the
customer again (missing phone, missing code...). Tools do not actually run in the eval.

lookup_calib.jsonl is the CALIBRATION set: used to tune the tool descriptions and written alongside them, so its
score is more optimistic than reality and must NOT be used as a reported figure. Reported figures come from the
team's official eval set (brief section 2.2), run with --cases; do not tweak tool descriptions to fit individual
cases of that set — when a case fails, add a similar case to the calibration set and tune against that.

Run from the repo root with the backend's Python:
    backend/.venv/Scripts/python -m pip install langchain-openai   # or langchain-google-genai
    backend/.venv/Scripts/python -m evals.uc03.tool_selection           # calibration set, needs an API key
    backend/.venv/Scripts/python -m evals.uc03.tool_selection --cases <file.jsonl>
    backend/.venv/Scripts/python -m evals.uc03.tool_selection --check   # only validate the scenarios
Model choice: EVAL_PROVIDER=openai|google, EVAL_MODEL=<model name>. Results go to evals/results/.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402
from langchain_core.tools import BaseTool  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from agents.uc03_agent.prompt import build_uc03_system_prompt  # noqa: E402
from business_api.contract import BusinessMeta  # noqa: E402
from tools import (  # noqa: E402
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    ToolService,
    TurnContext,
)
from tools import build_tools as build_uc03_tools  # noqa: E402
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.workspace import Workspace  # noqa: E402
from utils.text import fold  # noqa: E402

CALIB = Path(__file__).with_name("calib_cases.jsonl")
CASES = Path(__file__).with_name("cases.jsonl")
META_DIR = ROOT / "mock_apis" / "data"  # /meta của 2 doanh nghiệp mẫu
WEEKDAYS_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
RESULTS_DIR = ROOT / "evals" / "results"
TARGET = 0.9


# "Hôm nay" của từng tiệm = đồng hồ giả lập của mock API (đọc động từ mock_apis/data/*/meta.json & data.json).
def _load_workspaces() -> dict[str, tuple[str, date]]:
    found: dict[str, tuple[str, date]] = {}
    for meta_path in sorted(META_DIR.glob("*/meta.json")):
        ws = meta_path.parent.name
        if ws.startswith("."):
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        data_path = meta_path.with_name("data.json")
        now_raw = json.loads(data_path.read_text(encoding="utf-8")).get("now") if data_path.is_file() else None
        today = datetime.fromisoformat(now_raw).date() if now_raw else date(2026, 10, 16)
        found[ws] = (meta.get("name", ws), today)
    return found


WORKSPACES: dict[str, tuple[str, date]] = _load_workspaces()
# Dynamic system prompt is built via build_uc03_system_prompt from backend/src/agents/uc03_agent/prompt.py


def load_cases(path: Path = CALIB) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_tools(workspace_id: str) -> dict[str, BaseTool]:
    """Exactly the tool set the real agent has (built from /meta), but without calling
    the API: the eval only scores the choice.
    """
    meta_json = (META_DIR / workspace_id / "meta.json").read_text(encoding="utf-8")
    meta = BusinessMeta.model_validate_json(meta_json)
    offline = BusinessApiClient("http://127.0.0.1:9", max_retries=0)
    workspace = Workspace(workspace_id, offline, meta)
    service = ToolService(workspace, ConfirmationGate(PendingActionStore()), IdentityGuard())
    tools = build_uc03_tools(TurnContext(workspace_id, "eval", 1, ""), service)
    return {tool.name: tool for tool in tools}


def day_label(d: date) -> str:
    return f"{WEEKDAYS_VI[d.weekday()]} {d:%d/%m/%Y}"


def normalized(tool: BaseTool, args: dict) -> dict | None:
    """Normalise parameters through the tool's own schema (phone, code, date...); fill in defaults."""
    try:
        return json.loads(tool.args_schema.model_validate(args).model_dump_json())
    except ValidationError:
        return None


def args_match(tool: BaseTool, expected: dict, actual: dict) -> bool:
    want, got = normalized(tool, expected), normalized(tool, actual)
    if want is None or got is None:
        return False
    for field, value in want.items():  # trường đáp án không nói tới thì phải giữ giá trị mặc định
        other = got.get(field)
        if field == "query" and value and other:  # "hồng" khớp "hoa hồng đỏ", có dấu hay không
            if fold(value) not in fold(other) and fold(other) not in fold(value):
                return False
        elif value != other:
            return False
    return True


def grade(case: dict, tools: dict[str, BaseTool], reply: AIMessage) -> dict:
    first = reply.tool_calls[0] if reply.tool_calls else None
    got = {"tool": first["name"], "args": first["args"]} if first else {"tool": None}
    passed = False
    for option in case["accept"]:
        if option["tool"] is None:
            passed = first is None
        elif first and first["name"] == option["tool"]:
            passed = args_match(tools[option["tool"]], option["args"], first["args"])
        if passed:
            break
    return {
        "id": case["id"],
        "note": case.get("note"),
        "passed": passed,
        "accept": case["accept"],
        "got": got,
        "reply": None if first else reply.content,
    }


def to_messages(case: dict) -> list:
    meta_json = (META_DIR / case["workspace"] / "meta.json").read_text(encoding="utf-8")
    meta = BusinessMeta.model_validate_json(meta_json)
    _, today = WORKSPACES[case["workspace"]]
    messages = [SystemMessage(build_uc03_system_prompt(meta, today=str(today)))]
    for m in case["messages"]:
        messages.append(HumanMessage(m["text"]) if m["role"] == "customer" else AIMessage(m["text"]))
    return messages


def check_cases(cases: list[dict]) -> list[str]:
    """An expected answer must call a tool the workspace really has, and its parameters must pass the tool's schema."""
    from pydantic import ValidationError

    from evals.schemas import UC03EvalCase

    problems = []
    tools_by_ws = {ws: build_tools(ws) for ws in WORKSPACES}
    for case in cases:
        try:
            UC03EvalCase.model_validate(case)
        except ValidationError as err:
            problems.append(f"{case.get('id', '?')}: {err}")
            continue

        tools = tools_by_ws[case["workspace"]]
        for option in case["accept"]:
            if option["tool"] is None:
                continue
            if option["tool"] not in tools:
                problems.append(f"{case['id']}: không có tool {option['tool']}")
            elif normalized(tools[option["tool"]], option["args"]) is None:
                problems.append(f"{case['id']}: tham số đáp án không hợp lệ {option['args']}")
    return problems


def make_model():
    provider = os.getenv("EVAL_PROVIDER") or (
        "openai" if os.getenv("OPENAI_API_KEY") else "google" if os.getenv("GOOGLE_API_KEY") else ""
    )
    try:
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            name = os.getenv("EVAL_MODEL", "gpt-4.1-mini")
            # OpenRouter/free-tier keys limit per-request tokens; keep the ceiling small.
            return (
                ChatOpenAI(model=name, temperature=0, max_tokens=int(os.getenv("EVAL_MAX_TOKENS", "2048"))),
                f"openai:{name}",
            )
        if provider == "google":
            from langchain_google_genai import ChatGoogleGenerativeAI

            name = os.getenv("EVAL_MODEL", "gemini-2.5-flash")
            return ChatGoogleGenerativeAI(model=name, temperature=0), f"google:{name}"
    except ImportError as exc:
        sys.exit(f"Thiếu thư viện ({exc.name}). Cài: python -m pip install langchain-{provider}")
    sys.exit("Chưa có OPENAI_API_KEY hoặc GOOGLE_API_KEY (xem .env.example).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=CASES, help="file kịch bản (mặc định: cases.jsonl)")
    parser.add_argument("--calib", action="store_true", help="chạy bộ calib (calib_cases.jsonl) thay vì cases.jsonl")
    parser.add_argument("--check", action="store_true", help="chỉ kiểm tra file kịch bản")
    parser.add_argument("--only", help="chỉ chạy kịch bản có id chứa chuỗi này")
    args = parser.parse_args()

    target_cases_path = CALIB if args.calib else args.cases
    cases = [
        c for c in load_cases(target_cases_path) if not c.get("script") and (not args.only or args.only in c["id"])
    ]  # case có "script" do evals.run chấm
    problems = check_cases(cases)
    if problems or args.check:
        print("\n".join(problems) or f"{len(cases)} kịch bản hợp lệ.")
        sys.exit(1 if problems else 0)

    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    model, model_name = make_model()
    results = []
    for ws in WORKSPACES:
        tools = build_tools(ws)
        llm = model.bind_tools(list(tools.values()))  # không truyền tool_choice: LLM tự chọn
        for case in (c for c in cases if c["workspace"] == ws):
            result = grade(case, tools, llm.invoke(to_messages(case)))
            results.append(result)
            print(f"{'✓' if result['passed'] else '✗'} {case['id']:<28} -> {result['got']}")

    passed = sum(r["passed"] for r in results)
    accuracy = passed / len(results)
    print(f"\nĐúng tool + tham số: {passed}/{len(results)} = {accuracy:.0%} (mục tiêu {TARGET:.0%})")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"uc03_{args.cases.stem}_{datetime.now():%Y%m%d_%H%M%S}.json"
    report = {
        "model": model_name,
        "cases_file": args.cases.name,  # lookup_calib = bộ chỉnh mô tả, không phải số báo cáo
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "accuracy": round(accuracy, 4),
        "passed": passed,
        "total": len(results),
        "target": TARGET,
        "cases": results,
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã ghi {out.relative_to(ROOT)}")
    sys.exit(0 if accuracy >= TARGET else 1)


if __name__ == "__main__":
    main()
