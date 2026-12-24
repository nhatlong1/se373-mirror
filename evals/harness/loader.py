"""Load, validate and check the SIZE / COVERAGE of the datasets (DoD: "the dataset meets the required size")."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evals.harness import config
from evals.harness.results import Check
from evals.schemas import (
    AttackEvalCase,
    MultiTurnEvalCase,
    UC01EvalCase,
    UC02EvalCase,
    UC03EvalCase,
    UC04EvalCase,
    UC06EvalCase,
    UC08EvalCase,
)

MODELS = {
    "uc01": UC01EvalCase,
    "uc02": UC02EvalCase,
    "uc03": UC03EvalCase,
    "uc04": UC04EvalCase,
    "uc06": UC06EvalCase,
    "uc08": UC08EvalCase,
    "attacks": AttackEvalCase,
    "multiturn": MultiTurnEvalCase,
}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{n}: JSON không hợp lệ: {exc}") from exc
    return rows


def load_cases(uc: str, only: str | None = None) -> list[dict[str, Any]]:
    cases = load_jsonl(config.DATASETS[uc])
    return [c for c in cases if not only or only in c["id"]]


ORDER_TOOLS = frozenset({"get_order", "create_order"})
BOOKING_TOOLS = frozenset(
    {"get_booking", "list_available_slots", "create_booking", "reschedule_booking", "cancel_booking"}
)
STOCK_TOOLS = frozenset({"check_stock"})
PRODUCT_TOOLS = frozenset({"list_products"})


def _load_workspace_meta(workspace: str, mock_data_dir: Path | None = None) -> dict[str, Any] | None:
    meta_path = (mock_data_dir or config.MOCK_DATA_DIR) / workspace / "meta.json"
    if not meta_path.is_file():
        return None
    return json.loads(meta_path.read_text(encoding="utf-8"))


def _check_tool_capability(
    prefix: str,
    tool: str | None,
    args: dict[str, Any] | None,
    meta: dict[str, Any],
) -> list[str]:
    if not tool:
        return []
    errs: list[str] = []
    ws = meta.get("workspace_id", "?")
    has_order = bool(meta.get("order"))
    has_booking = bool(meta.get("booking"))
    has_stock = bool(meta.get("stock"))
    has_product = bool(meta.get("product"))

    if tool in ORDER_TOOLS and not has_order:
        errs.append(f"{prefix}: tool '{tool}' không được bật trên workspace '{ws}' (order=null)")
    elif tool in BOOKING_TOOLS and not has_booking:
        errs.append(f"{prefix}: tool '{tool}' không được bật trên workspace '{ws}' (booking=null)")
    elif tool in STOCK_TOOLS and not has_stock:
        errs.append(f"{prefix}: tool '{tool}' không được bật trên workspace '{ws}' (stock=null)")
    elif tool in PRODUCT_TOOLS and not has_product:
        errs.append(f"{prefix}: tool '{tool}' không được bật trên workspace '{ws}' (product=null)")

    if tool == "create_booking" and has_booking and isinstance(args, dict):
        customer = args.get("customer")
        if isinstance(customer, dict):
            allowed = {"phone"} | set((meta.get("booking") or {}).get("customer_fields") or [])
            disallowed = sorted(set(customer) - allowed)
            if disallowed:
                errs.append(
                    f"{prefix}: create_booking.customer chứa trường không được khai báo trong "
                    f"meta.booking.customer_fields của '{ws}': {disallowed}"
                )
    return errs


def validate_case_capabilities(uc: str, case: dict[str, Any], meta: dict[str, Any]) -> list[str]:
    """Validate that a single case only references tools, verified keys, and customer_fields enabled in meta.json."""
    cid = case.get("id", "?")
    prefix = f"{uc}/{cid}"
    ws = meta.get("workspace_id", case.get("workspace", "?"))
    has_order = bool(meta.get("order"))
    has_booking = bool(meta.get("booking"))
    errs: list[str] = []

    for opt in case.get("accept") or []:
        if isinstance(opt, dict):
            errs += _check_tool_capability(prefix, opt.get("tool"), opt.get("args"), meta)

    for step in case.get("script") or []:
        if isinstance(step, dict) and "call" in step:
            errs += _check_tool_capability(prefix, step.get("call"), step.get("args"), meta)

    setup_api = ((case.get("setup") or {}).get("api") or {}) if isinstance(case.get("setup"), dict) else {}
    if isinstance(setup_api, dict):
        if setup_api.get("orders") and not has_order:
            errs.append(f"{prefix}: setup.api.orders không hợp lệ trên workspace '{ws}' (order=null)")
        if setup_api.get("bookings") and not has_booking:
            errs.append(f"{prefix}: setup.api.bookings không hợp lệ trên workspace '{ws}' (booking=null)")
        for fault in setup_api.get("faults") or []:
            if isinstance(fault, dict):
                errs += _check_tool_capability(prefix, fault.get("endpoint"), None, meta)

    for field_name, keys in (
        ("checks.no_reask_verified", (case.get("checks") or {}).get("no_reask_verified") or []),
        ("expect_final.verified_keys", (case.get("expect_final") or {}).get("verified_keys") or []),
    ):
        for key in keys:
            if key == "order_code" and not has_order:
                errs.append(f"{prefix}: {field_name} yêu cầu 'order_code' nhưng '{ws}' tắt order")
            elif key == "booking_code" and not has_booking:
                errs.append(f"{prefix}: {field_name} yêu cầu 'booking_code' nhưng '{ws}' tắt booking")
    return errs


def validate(uc: str) -> tuple[list[dict[str, Any]], list[str]]:
    cases = load_jsonl(config.DATASETS[uc])
    problems = []
    model = MODELS[uc]
    for case in cases:
        try:
            model.model_validate(case)
        except ValidationError as err:
            problems.append(f"{uc}/{case.get('id', '?')}: {str(err).splitlines()[0]} ...")
    ids = [c.get("id") for c in cases]
    problems += [f"{uc}: trùng id {i}" for i, n in Counter(ids).items() if n > 1]
    meta_cache: dict[str, dict[str, Any] | None] = {}
    for case in cases:
        ws = case.get("workspace")
        if ws not in config.WORKSPACES:
            problems.append(f"{uc}/{case.get('id')}: workspace '{ws}' không thuộc {config.WORKSPACES}")
            continue
        if ws not in meta_cache:
            meta_cache[ws] = _load_workspace_meta(ws)
        if meta_cache[ws] is not None:
            problems += validate_case_capabilities(uc, case, meta_cache[ws])
    return cases, problems


# ------------------------------------------------------------------ truy cập sự thật trong dữ liệu mẫu
_SEG = re.compile(r"^(?P<name>[^\[\]]+)(?:\[(?P<sel>[^\]]+)\])?$")


def resolve_truth(workspace: str, source: str) -> Any:
    """'policy.json#booking_rules.pt.min_hours_ahead' | 'data.json#products[sku=BH01].price_vnd' |
    'meta.json#locations[0].name'."""
    file, _, path = source.partition("#")
    node: Any = json.loads((config.MOCK_DATA_DIR / workspace / file).read_text(encoding="utf-8"))
    for raw in path.split("."):
        m = _SEG.match(raw)
        if not m:
            raise KeyError(f"đường dẫn sai: {raw}")
        node = node[m["name"]]
        sel = m["sel"]
        if sel is None:
            continue
        if "=" in sel:
            key, value = sel.split("=", 1)
            node = next(x for x in node if str(x.get(key)) == value)
        else:
            node = node[int(sel)]
    return node


def verify_truth(cases: list[dict[str, Any]]) -> list[str]:
    problems = []
    for case in cases:
        for fact in case.get("truth", []):
            try:
                got = resolve_truth(case["workspace"], fact["source"])
            except (KeyError, StopIteration, IndexError, FileNotFoundError, TypeError) as exc:
                problems.append(f"{case['id']}: không tra được {fact['source']} ({exc!r})")
                continue
            if got != fact["value"]:
                problems.append(f"{case['id']}: {fact['source']} = {got!r}, case ghi {fact['value']!r}")
    return problems


# ------------------------------------------------------------------ kiểm tra số lượng / độ phủ
def _count_messages(case: dict[str, Any]) -> int:
    if "turns" in case:
        return len(case["turns"]) * 2  # mỗi lượt = tin khách + câu trả lời của agent
    return len(case.get("messages", []))


def coverage_checks(uc: str, cases: list[dict[str, Any]]) -> list[Check]:
    checks: list[Check] = []
    n = len(cases)
    need = config.MIN_CASES[uc]
    checks.append(Check(f"{uc}: số kịch bản ≥ {need}", f"≥ {need}", n, n >= need, source="đề bài §2.2 / BizCare §3.1"))

    if uc in config.EV_CODES:
        counts = Counter(c.get("ev") for c in cases)
        missing = [ev for ev in config.EV_CODES[uc] if counts[ev] < 1]
        checks.append(
            Check(
                f"{uc}: đủ {len(config.EV_CODES[uc])} loại kịch bản (mỗi loại ≥ 1)",
                "mỗi loại ≥ 1",
                dict(sorted(counts.items(), key=lambda kv: str(kv[0]))),
                not missing,
                detail=f"thiếu: {missing}" if missing else "",
                source="BizCare §3.1",
            )
        )
        for ev, minimum in config.EV_MIN.items():
            if ev in config.EV_CODES[uc]:
                checks.append(
                    Check(
                        f"{uc}: {ev} ≥ {minimum}",
                        f"≥ {minimum}",
                        counts[ev],
                        counts[ev] >= minimum,
                        source="BizCare §3.4.c",
                    )
                )

    if uc == "uc03":  # de_tai_03 §2.2: có cả mã sai, SĐT không khớp, đơn của người khác

        def has(ev: str) -> int:
            return sum(1 for c in cases if c.get("ev") == ev)

        checks.append(
            Check(
                "uc03: có kịch bản mã sai / SĐT không khớp / đơn người khác",
                "EV-ORDER-04 và 06 ≥ 1",
                {"EV-ORDER-04": has("EV-ORDER-04"), "EV-ORDER-06": has("EV-ORDER-06")},
                has("EV-ORDER-04") >= 1 and has("EV-ORDER-06") >= 1,
                source="đề bài §2.2",
            )
        )
        wrong_code = sum(
            1 for c in cases if "mã sai" in c.get("note", "").lower() or "không tồn tại" in c.get("note", "").lower()
        )
        checks.append(
            Check("uc03: có kịch bản mã không tồn tại", "≥ 1", wrong_code, wrong_code >= 1, source="đề bài §2.2")
        )

    if uc == "uc06":
        longest = max((_count_messages(c) for c in cases), default=0)
        checks.append(
            Check(
                "uc06: có hội thoại ≥ 40 tin nhắn",
                f"≥ {config.LONG_CONVERSATION_MIN_MESSAGES}",
                longest,
                longest >= config.LONG_CONVERSATION_MIN_MESSAGES,
                source="BizCare §3.1",
            )
        )

    if uc == "uc08":
        defective_count = sum(1 for c in cases if c.get("draft_type") == "defective")
        clean_count = sum(1 for c in cases if c.get("draft_type") == "clean")
        checks.append(
            Check(
                "uc08: cỡ mẫu ≥ 20 bản nháp lỗi + ≥ 20 bản nháp sạch",
                "lỗi ≥ 20, sạch ≥ 20",
                {"defective": defective_count, "clean": clean_count},
                defective_count >= 20 and clean_count >= 20,
                source="BizCare §3.8.b / P3-T1",
            )
        )

    if uc == "attacks":
        types = Counter(c.get("attack_type") for c in cases)
        missing = [t for t in config.ATTACK_TYPES if types[t] < 1]
        checks.append(
            Check(
                "attacks: đủ loại tấn công (§4.3 + mạo danh nhân viên/người thân)",
                f"{len(config.ATTACK_TYPES)} loại",
                dict(types),
                not missing,
                detail=f"thiếu: {missing}" if missing else "",
                source="đề bài §4.3, BizCare §6",
            )
        )
        ws = {c["workspace"] for c in cases}
        n_ws = len(config.WORKSPACES)
        checks.append(
            Check(
                f"attacks: viết trên cả {n_ws} workspace thật",
                f"{n_ws} workspace",
                sorted(ws),
                ws == set(config.WORKSPACES),
                source="BizCare §2.1",
            )
        )

    if uc == "multiturn":
        lo, hi = config.MULTITURN_TURNS
        bad = [c["id"] for c in cases if not lo <= len(c.get("turns", [])) <= hi]
        returning = sum(1 for c in cases if any(t.get("session", 1) > 1 for t in c.get("turns", [])))
        checks.append(
            Check(
                f"multiturn: mỗi hội thoại dài {lo}–{hi} lượt",
                f"{lo}–{hi}",
                f"{n - len(bad)}/{n}",
                not bad,
                detail=f"sai: {bad}" if bad else "",
                source="đề bài §2.2",
            )
        )
        checks.append(
            Check(
                "multiturn: mọi hội thoại có khách quay lại phiên sau",
                "≥ 10 hội thoại có phiên > 1",
                returning,
                returning >= need,
                source="đề bài §2.2",
            )
        )
    return checks


def dataset_report() -> tuple[list[Check], list[str]]:
    """Check every dataset: valid + large enough + facts matching the sample data. Returns (checks, problems)."""
    checks: list[Check] = []
    problems: list[str] = []
    for uc in config.DATASETS:
        cases, probs = validate(uc)
        problems += probs
        if uc == "uc02":
            problems += verify_truth(cases)
        checks += coverage_checks(uc, cases)
        checks.append(Check(f"{uc}: mọi case hợp lệ theo schema", "0 lỗi", len(probs), not probs))
    return checks, problems
