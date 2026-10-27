"""LangGraph workflow for UC-01."""

import os
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .classifier import IntentClassifier
from .schemas import Intent, IntentResult, Route
from .tools import GymAPI
from .trace import trace_event


class UC01State(TypedDict, total=False):
    message: str
    workspace: str
    result: dict[str, Any]
    parsed: dict[str, Any]
    attempts: int
    max_repairs: int
    tool_calls: int
    max_tool_calls: int
    tool_results: list[dict[str, Any]]
    response: str
    trace: list[dict[str, Any]]
    last_error: str
    previous_output: Any


class UC01Workflow:
    def __init__(
        self,
        classifier=None,
        api=None,
        max_repairs: int = 2,
        max_tool_calls: int | None = None,
    ):
        self.classifier = classifier or IntentClassifier()
        self.api = api or GymAPI()
        self.max_repairs = max_repairs
        self.max_tool_calls = max_tool_calls or int(
            os.getenv("UC01_MAX_TOOL_CALLS", "6")
        )

        graph = StateGraph(UC01State)
        graph.add_node("classify", self._classify)
        graph.add_node("handoff", self._handoff)
        graph.add_node("clarify", self._clarify)
        graph.add_node("lookup", self._lookup)
        graph.add_node("faq", self._faq)
        graph.add_node("synthesis", self._synthesis)
        graph.add_edge(START, "classify")
        graph.add_conditional_edges(
            "classify",
            self._after_classify,
            {
                "retry": "classify",
                "clarify": "clarify",
                "lookup": "lookup",
                "faq": "faq",
                "handoff": "handoff",
            },
        )
        for node in ("clarify", "lookup", "faq", "handoff"):
            graph.add_edge(node, "synthesis")
        graph.add_edge("synthesis", END)
        self.graph = graph.compile()

    def invoke(self, message: str, workspace: str | None = None) -> dict[str, Any]:
        return self.graph.invoke(
            {
                "message": message,
                "workspace": workspace or "iron-viet-fitness",
                "attempts": 0,
                "max_repairs": self.max_repairs,
                "tool_calls": 0,
                "max_tool_calls": self.max_tool_calls,
                "tool_results": [],
                "trace": [],
            }
        )

    def _classify(self, state: UC01State):
        attempts = state.get("attempts", 0)
        ws = state.get("workspace")
        try:
            if attempts:
                result = self.classifier.classify(
                    state["message"],
                    previous=state.get("previous_output"),
                    errors=[state.get("last_error", "")],
                    workspace=ws,
                )
            else:
                result = self.classifier.classify(state["message"], workspace=ws)

            data = result.model_dump(mode="json")
            trace = list(state.get("trace", []))
            trace_event(
                trace,
                "classify",
                attempt=attempts + 1,
                confidence=result.confidence,
                primary_intent=result.primary_intent.value,
            )
            return {
                "parsed": data,
                "result": data,
                "attempts": attempts + 1,
                "trace": trace,
                "last_error": "",
            }
        except Exception as exc:  # noqa: BLE001
            trace = list(state.get("trace", []))
            trace_event(
                trace,
                "classify_error",
                attempt=attempts + 1,
                error=str(exc),
            )
            return {
                "attempts": attempts + 1,
                "last_error": str(exc),
                "previous_output": state.get("previous_output"),
                "trace": trace,
            }

    def _after_classify(self, state: UC01State):
        if not state.get("parsed"):
            if state.get("attempts", 0) <= state.get("max_repairs", 2):
                return "retry"
            return "handoff"

        result = IntentResult.model_validate(state["parsed"])
        if result.route == Route.HANDOFF or any(
            item.intent == Intent.HUMAN_SUPPORT for item in result.intents
        ):
            return "handoff"
        if (
            result.missing_fields
            or any(item.missing_fields for item in result.intents)
            or result.route == Route.CLARIFY
        ):
            return "clarify"
        if result.route == Route.LOOKUP:
            return "lookup"
        return "faq"

    def _clarify(self, state: UC01State):
        result = IntentResult.model_validate(state["parsed"])
        fields = list(
            dict.fromkeys(
                result.missing_fields
                + [field for item in result.intents for field in item.missing_fields]
            )
        )
        ws = state.get("workspace")
        if ws == "moc-mien-florist":
            labels = {
                "order_code": "mã đơn hoa (ví dụ MM10001)",
                "booking_code": "mã lịch tư vấn (ví dụ TV2001)",
                "phone": "số điện thoại người đặt",
                "date_time": "ngày/giờ mong muốn tư vấn hoặc nhận hoa",
                "branch": "chi nhánh tiệm hoa mong muốn",
                "plan_id": "loại hoa hoặc gói dịch vụ",
            }
        else:
            labels = {
                "order_code": "mã đăng ký gói / đơn hàng (ví dụ MSXXXXXXXX)",
                "booking_code": "mã lịch tập (ví dụ BKXXXXXXXX)",
                "member_id": "mã hội viên (ví dụ MBXXXXXXXX)",
                "phone": "số điện thoại đã đăng ký",
                "date_time": "ngày/giờ mong muốn",
                "branch": "chi nhánh mong muốn",
                "plan_id": "mã gói tập",
            }
        question = (
            "Để mình kiểm tra chính xác, bạn vui lòng cung cấp: "
            + ", ".join(labels.get(field, field) for field in fields)
            + "."
        )
        trace = list(state.get("trace", []))
        trace_event(trace, "clarify", missing_fields=fields)
        return {"response": question, "trace": trace}

    def _lookup(self, state: UC01State):
        result = IntentResult.model_validate(state["parsed"])
        results = []
        calls = state.get("tool_calls", 0)
        trace = list(state.get("trace", []))
        entities = result.entities

        # Process intents sequentially and only call read-only tools.
        for item in result.intents:
            if calls >= state.get("max_tool_calls", 6):
                results.append(
                    {
                        "intent": item.intent.value,
                        "error": "tool_call_limit_reached",
                    }
                )
                break

            entities_for_intent = item.entities
            member = entities_for_intent.member_id or entities.member_id
            code = entities_for_intent.order_code or entities.order_code

            try:
                if item.intent == Intent.ORDER_STATUS and code:
                    data = self.api.lookup_registration(code, member)
                    calls += 1
                elif item.intent == Intent.MEMBERSHIP and member:
                    data = self.api.lookup_member(member)
                    calls += 1
                elif item.intent == Intent.MEMBERSHIP and code:
                    data = self.api.lookup_subscription(code)
                    calls += 1
                elif item.intent == Intent.PRICING:
                    data = self.api.search_plans()
                    calls += 1
                else:
                    data = {
                        "message": (
                            "Ý định này cần tra cứu bổ sung hoặc xử lý bởi nhân viên."
                        ),
                        "lookup_performed": False,
                    }

                results.append({"intent": item.intent.value, "data": data})
                trace_event(
                    trace,
                    "tool_call",
                    intent=item.intent.value,
                    tool_calls=calls,
                    ok=True,
                )
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {"intent": item.intent.value, "error": "API lookup failed"}
                )
                trace_event(
                    trace,
                    "tool_error",
                    intent=item.intent.value,
                    tool_calls=calls,
                    error=str(exc),
                )

        return {
            "tool_calls": calls,
            "tool_results": results,
            "trace": trace,
        }

    def _faq(self, state: UC01State):
        # Classification does not answer factual FAQ from model memory;
        # leave retrieval to downstream KB integration.
        trace = list(state.get("trace", []))
        trace_event(
            trace,
            "faq_route",
            note=("classification_complete; connect KB retriever for grounded answer"),
        )
        return {
            "tool_results": [
                {
                    "message": (
                        "Đã phân loại câu hỏi. Cần truy xuất knowledge base "
                        "để trả lời chính sách/bảng giá chính xác."
                    )
                }
            ],
            "trace": trace,
        }

    def _handoff(self, state: UC01State):
        trace = list(state.get("trace", []))
        trace_event(
            trace,
            "handoff",
            reason=state.get("last_error")
            or "human support requested or sensitive case",
        )
        return {
            "response": (
                "Mình sẽ chuyển yêu cầu này cho nhân viên hỗ trợ để kiểm tra "
                "và xử lý chính xác."
            ),
            "trace": trace,
        }

    def _synthesis(self, state: UC01State):
        if state.get("response"):
            return {}

        results = state.get("tool_results", [])
        if results and all("data" in item for item in results):
            response = (
                "Kết quả tra cứu đã được ghi nhận. Vui lòng đối chiếu "
                "thông tin bên dưới trước khi xác nhận với hội viên."
            )
        elif results:
            response = (
                "Mình đã phân loại yêu cầu. Để trả lời chính xác, cần "
                "tra cứu knowledge base hoặc nhân viên kiểm tra thêm."
            )
        else:
            response = (
                "Mình chưa thể xử lý tự động yêu cầu này; vui lòng liên hệ "
                "nhân viên hỗ trợ."
            )

        trace = list(state.get("trace", []))
        trace_event(
            trace,
            "synthesis",
            tool_calls=state.get("tool_calls", 0),
        )
        return {"response": response, "trace": trace}
