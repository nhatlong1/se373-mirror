"""Eval UC-03 (P1-T4): LLM có TỰ chọn đúng tool tra cứu và điền đúng tham số không. Mục tiêu ≥ 90%.

LLM được gắn đủ 7 tool UC-03 (4 tool đọc + 3 tool ghi) và tự quyết định có gọi tool nào không:
KHÔNG ép tool_choice, chỉ dựa vào mô tả của tool. Mỗi kịch bản là một đoạn hội thoại kèm các đáp
án chấp nhận được; chấm lời gọi tool ĐẦU TIÊN của LLM, hoặc việc KHÔNG gọi tool khi đúng ra phải
hỏi lại khách (thiếu SĐT, thiếu mã...). Tool không chạy thật trong eval.

lookup_calib.jsonl là bộ CALIB: dùng để chỉnh mô tả tool, viết cùng lúc với mô tả nên điểm trên bộ
này lạc quan hơn thực tế, KHÔNG dùng làm số liệu báo cáo. Số liệu báo cáo lấy từ bộ eval chính
thức của nhóm (đề bài mục 2.2), chạy bằng --cases; không sửa mô tả tool cho khớp từng case của bộ
đó, trượt case nào thì thêm case tương tự vào bộ calib rồi chỉnh theo bộ calib.

Chạy từ gốc repo bằng Python của backend:
    backend/.venv/Scripts/python -m pip install langchain-openai   # hoặc langchain-google-genai
    backend/.venv/Scripts/python -m evals.uc03.tool_selection           # bộ calib, cần API key
    backend/.venv/Scripts/python -m evals.uc03.tool_selection --cases <file.jsonl>
    backend/.venv/Scripts/python -m evals.uc03.tool_selection --check   # chỉ kiểm tra kịch bản
Chọn model: EVAL_PROVIDER=openai|google, EVAL_MODEL=<tên model>. Kết quả ghi vào evals/results/.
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

from business_api.contract import BusinessMeta  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402
from langchain_core.tools import BaseTool  # noqa: E402
from pydantic import ValidationError  # noqa: E402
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
# "Hôm nay" của từng tiệm = đồng hồ giả lập của mock API (MOCK_NOW / GYM_MOCK_NOW).
WORKSPACES = {
    "moc-mien-florist": ("tiệm hoa Mộc Miên ở Cần Thơ", date(2026, 10, 16)),
    "iron-viet-fitness": ("phòng gym Iron Việt Fitness ở TP.HCM", date(2026, 10, 20)),
}
# System prompt follows the hybrid architecture:
# System instructions & tool-calling rules in English; user response directive in Vietnamese.
SYSTEM = (
    "You are a customer service assistant for {business}. Today is {today}.\n"
    "Respond to the customer in concise, polite, natural Vietnamese.\n"
    "When store data or actions are required, call the appropriate tool.\n"
    "For write/mutating actions (such as cancel_booking or reschedule), do not call the tool "
    "on initial request; ask the customer for explicit confirmation first.\n"
    "Convert any customer-mentioned dates into YYYY-MM-DD for tool arguments.\n"
    "When checking stock by product code or SKU (e.g., SDR01, BH02), use the sku parameter instead "
    "of query. Only provide location_id when explicitly requested by the customer.\n"
    "Identifier hints: Codes starting with MS (gym) or MM (florist) are order_code for get_order; "
    "codes starting with BK/BKS (gym) or TV (florist) are booking_code for get_booking. "
    "When the customer provides a phone number with their code, treat it as the order phone and invoke the tool."
)


def load_cases(path: Path = CALIB) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_tools(workspace_id: str) -> dict[str, BaseTool]:
    """Đúng bộ tool agent thật có (dựng từ /meta), nhưng không gọi API: eval chỉ chấm lựa chọn."""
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
    """Chuẩn hoá tham số qua chính schema của tool (SĐT, mã, ngày...); điền giá trị mặc định."""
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
    business, today = WORKSPACES[case["workspace"]]
    messages = [SystemMessage(SYSTEM.format(business=business, today=day_label(today)))]
    for m in case["messages"]:
        messages.append(HumanMessage(m["text"]) if m["role"] == "customer" else AIMessage(m["text"]))
    return messages


def check_cases(cases: list[dict]) -> list[str]:
    """Đáp án phải gọi tool có thật của workspace và tham số phải qua được schema của tool."""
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
    cases = [c for c in load_cases(target_cases_path) if not args.only or args.only in c["id"]]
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
