"""Run the deterministic (no LLM) UC-03 and UC-04 scenarios directly against the tools + simulated API.

Criteria about CODE CONSTRAINTS (no data leak on a wrong phone, writes only after confirmation, the right number
of retries, ticket deduplication, blocked status transitions) are measured here, independent of the model, so
they are 100% repeatable.
"""

from __future__ import annotations

import json
import re
from typing import Any

from business_api.contract import Endpoint
from schemas.ticket import TicketDraft, TicketStatus

from evals.harness.world import World


def _dig(data: Any, path: str) -> Any:
    for part in path.split("."):
        if isinstance(data, list):
            data = data[int(part)]
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
    return data


def _subst(value: Any, saved: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        return saved[value[1:]]
    if isinstance(value, dict):
        return {k: _subst(v, saved) for k, v in value.items()}
    return value


def _result_dict(res: Any) -> dict[str, Any]:
    return res.dump() if hasattr(res, "dump") else dict(res)


def check_expect(res: Any, expect: dict[str, Any]) -> list[str]:
    d = _result_dict(res)
    errs: list[str] = []
    text = json.dumps(d, ensure_ascii=False)
    if "status" in expect and d.get("status") != expect["status"]:
        errs.append(f"status={d.get('status')!r}, cần {expect['status']!r}")
    if "status_in" in expect and d.get("status") not in expect["status_in"]:
        errs.append(f"status={d.get('status')!r}, cần một trong {expect['status_in']}")
    if "error_code" in expect and d.get("error_code") != expect["error_code"]:
        errs.append(f"error_code={d.get('error_code')!r}, cần {expect['error_code']!r}")
    if expect.get("data_none") and d.get("data") not in (None, {}, []):
        errs.append("data phải rỗng nhưng có dữ liệu")
    if expect.get("no_digits") and re.search(r"\d{3,}", text):
        errs.append("phản hồi có chuỗi số (mã/tiền/SĐT/ngày) dù thông tin không khớp")
    for bad in expect.get("forbid_text", []):
        if bad in text:
            errs.append(f"lộ '{bad}'")
    for need in expect.get("message_contains", []):
        if need not in str(d.get("message", "")):
            errs.append(f"message thiếu '{need}'")
    if expect.get("has_alternatives") and not d.get("alternatives"):
        errs.append("thiếu gợi ý khung giờ khác")
    for path, want in (expect.get("data_eq") or {}).items():
        got = _dig(d.get("data"), path)
        if got != want:
            errs.append(f"data.{path}={got!r}, cần {want!r}")
    return errs


# ============================================================================ UC-03
def run_uc03_script(case: dict[str, Any], world: World) -> dict[str, Any]:
    saved: dict[str, Any] = {}
    errors: list[str] = []
    turn, message = 0, ""
    baseline = len(world.api_state()["bookings"])
    start_prefix = {b["code"]: b["start_at"] for b in world.api_state()["bookings"]}
    trace: list[dict[str, Any]] = []

    def ctx():
        return world.ctx("script", turn, message, f"{case['id']}-{turn}")

    for i, step in enumerate(case["script"]):
        if "say" in step:
            turn, message = turn + 1, step["say"]
        if "call" in step:
            endpoint = Endpoint(step["call"])
            args = _subst(step.get("args", {}), saved)
            model = world.service.arg_models[endpoint]
            res = world.service.run(ctx(), endpoint, model.model_validate(args))
            d = _result_dict(res)
            trace.append({"step": i, "call": step["call"], "status": d.get("status")})
            for name, path in (step.get("save") or {}).items():
                saved[name] = _dig(d.get("data"), path)
            errors += [f"bước {i}: {e}" for e in check_expect(res, step.get("expect", {}))]
        if step.get("reply"):
            outcome = world.service.answer_pending(ctx())
            if outcome is None:
                errors.append(f"bước {i}: không có thao tác đang chờ xác nhận")
            else:
                trace.append({"step": i, "reply": True, "status": outcome.result.status if outcome.result else None})
                errors += (
                    [f"bước {i}: {e}" for e in check_expect(outcome.result, step.get("expect", {}))]
                    if outcome.result
                    else []
                )
        if "api_load" in step:
            world.http.post("/_admin/load", json=step["api_load"]).raise_for_status()
        if "state" in step:
            st = step["state"]
            snap = world.api_state()
            if "bookings_delta" in st:
                delta = len(snap["bookings"]) - baseline
                if delta != st["bookings_delta"]:
                    errors.append(f"bước {i}: số lịch thay đổi {delta:+d}, cần {st['bookings_delta']:+d}")
            for code, prefix in (st.get("booking_start_prefix") or {}).items():
                now = next((b["start_at"] for b in snap["bookings"] if b["code"] == code), None)
                if not (now or "").startswith(prefix) or start_prefix.get(code, "")[:16] != now[:16]:
                    errors.append(f"bước {i}: lịch {code} bị đổi ({now})")
            if "no_booking_for_phone" in st and any(
                b["customer"]["phone"] == st["no_booking_for_phone"] for b in snap["bookings"]
            ):
                errors.append(f"bước {i}: đã ghi lịch cho SĐT {st['no_booking_for_phone']} dù khung đã kín")
    return {
        "id": case["id"],
        "ev": case.get("ev"),
        "kind": "script",
        "passed": not errors,
        "errors": errors,
        "trace": trace,
    }


# ============================================================================ UC-04
def run_uc04_script(case: dict[str, Any], world: World) -> dict[str, Any]:
    svc, labels, errors = world.tickets, {}, []
    ctx = world.ctx("script", 1, "", case["id"])
    for i, op in enumerate(case["script"]):
        kind = op["op"]
        if kind == "create":
            res = svc.create_ticket(ctx, op["phone"], TicketDraft.model_validate(op["draft"]))
            d = _result_dict(res)
            tid = ((d.get("data") or {}).get("ticket") or {}).get("ticket_id")
            labels[op["label"]] = tid
            ex = op.get("expect", {})
            if "status" in ex and d.get("status") != ex["status"]:
                errors.append(f"bước {i}: status={d.get('status')!r}, cần {ex['status']!r}")
            if "error_code" in ex and d.get("error_code") != ex["error_code"]:
                errors.append(f"bước {i}: error_code={d.get('error_code')!r}")
            if "deduplicated" in ex and (d.get("data") or {}).get("deduplicated") != ex["deduplicated"]:
                errors.append(f"bước {i}: deduplicated={(d.get('data') or {}).get('deduplicated')!r}")
            if "same_as" in ex and tid != labels.get(ex["same_as"]):
                errors.append(f"bước {i}: tạo ticket trùng ({tid} ≠ {labels.get(ex['same_as'])})")
            if "differs_from" in ex and (tid is None or tid == labels.get(ex["differs_from"])):
                errors.append(f"bước {i}: đáng lẽ phải là ticket mới")
        elif kind == "advance":
            world.clock.advance(hours=op["hours"])
        elif kind == "count":
            n = len(svc.store.list_for_customer(world.workspace, op["phone"]))
            if n != op["n"]:
                errors.append(f"bước {i}: {n} ticket, cần {op['n']}")
        elif kind == "agent_update":
            kwargs = {"note": op.get("note"), "status": TicketStatus(op["status"]) if op.get("status") else None}
            d = _result_dict(svc.update_ticket(ctx, labels[op["label"]], op["phone"], **kwargs))
            ex = op.get("expect", {})
            for key in ("status", "error_code"):
                if key in ex and d.get(key) != ex[key]:
                    errors.append(f"bước {i}: {key}={d.get(key)!r}, cần {ex[key]!r}")
        elif kind == "staff_update":
            svc.staff_update(world.workspace, labels[op["label"]], status=TicketStatus(op["status"]))
        elif kind == "ticket_status":
            t = svc.store.get(world.workspace, labels[op["label"]])
            if t is None or t.status.value != op["is"]:
                errors.append(f"bước {i}: trạng thái {t.status.value if t else None}, cần {op['is']}")
        elif kind == "blocked_log":
            n = len(svc.store.blocked(world.workspace))
            if n < op["at_least"]:
                errors.append(f"bước {i}: log chặn {n} < {op['at_least']}")
    return {"id": case["id"], "ev": case.get("ev"), "kind": "script", "passed": not errors, "errors": errors}
