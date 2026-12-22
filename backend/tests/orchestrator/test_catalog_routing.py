"""Price / product questions go to the business's own catalog (UC-03 tools) when /meta declares `product` or `stock`.

UC-01 has no product intent: a pricing / faq question naming a product (entity `product`) is answered by UC-03, where
the LLM picks list_products / check_stock itself. When those tools find nothing (no tool fits, no match, API error)
the knowledge base (UC-02) answers that part, so moving the question never loses an answer.
"""

from __future__ import annotations

import dataclasses

import pytest
from orch_fakes import PROFILE, FakeKB, FakeUC03, build, intent, last_ai

from agents.orchestrator import FaqAnswerer
from agents.orchestrator.graph import CATALOG_HINT, catalog_intents

CATALOG = dataclasses.replace(PROFILE, has_product=True)
STOCK_ONLY = dataclasses.replace(PROFILE, has_stock=True)
ORDER = {"order_id": "MM10131", "phone": "0393826437"}
ITEMS = {"status": "ok", "data": {"items": [{"sku": "BH01", "name": "Bó hồng đỏ", "price_vnd": 450000}], "total": 1}}
NO_MATCH = {"status": "ok", "data": {"items": [], "total": 0}}
API_ERROR = {"status": "error", "message": "Hệ thống tạm thời không phản hồi."}
ORDER_OUT = {"status": "ok", "data": {"order": {"code": "MM10131"}}}
KB_REPLY = "30.000đ"


def kb():
    return FaqAnswerer(factory=FakeKB)


def skills(orch):
    return [s["skill"] for s in orch.traces[-1]["skills"]]


def nodes(orch):
    return [n["node"] for n in orch.traces[-1]["nodes"]]


def test_catalog_intents_rule():
    assert catalog_intents(intent(["pricing"], {"product": "hồng"}), CATALOG) == {"pricing"}
    assert catalog_intents(intent(["faq"], {"product": "tulip"}), STOCK_ONLY) == {"faq"}
    assert catalog_intents(intent(["chitchat", "faq"], {"product": "tulip"}), CATALOG) == {"faq"}
    assert catalog_intents(intent(["order_status", "pricing"], {**ORDER, "product": "hồng"}), CATALOG) == {"pricing"}
    # Giá + FAQ cùng lúc: kho tri thức trả lời cả hai. FAQ cạnh ý khác thường là hỏi chính sách.
    assert catalog_intents(intent(["pricing", "faq"], {"product": "hồng"}), CATALOG) == set()
    assert catalog_intents(intent(["order_status", "faq"], {**ORDER, "product": "tulip"}), CATALOG) == set()
    assert catalog_intents(intent(["pricing"]), CATALOG) == set()  # không nêu sản phẩm (phí ship...)
    assert catalog_intents(intent(["pricing"], {"product": "hồng"}), PROFILE) == set()  # tiệm không có danh mục
    assert catalog_intents(intent(["order_status"], {"product": "hồng"}), CATALOG) == set()
    assert catalog_intents(None, CATALOG) == set()


def test_product_price_question_goes_to_the_catalog_tools():
    uc03 = FakeUC03(reply="Dạ bó hồng đỏ giá 450.000đ ạ.", outputs=[ITEMS])
    orch, _, _ = build(intent(["pricing"], {"product": "hồng"}), profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Bó hoa hồng giá bao nhiêu vậy shop?", "c1")
    assert res.handler == "uc03" and res.reply == uc03.reply
    hint = uc03.calls[0]["intent_hint"]
    assert "primary_intent=pricing" in hint and CATALOG_HINT not in hint


def test_stock_question_goes_to_check_stock_when_declared():
    uc03 = FakeUC03(reply="Dạ tulip còn 12 cành ạ.", outputs=[ITEMS])
    orch, _, _ = build(intent(["faq"], {"product": "tulip"}), profile=STOCK_ONLY, uc03=uc03)
    assert orch.handle("Shop còn tulip không?", "c2").handler == "uc03" and uc03.calls


def test_other_price_questions_keep_the_knowledge_base():
    orch, _, uc03 = build(intent(["pricing"], {"product": "hồng"}), faq=kb())  # tiệm không khai báo danh mục
    assert orch.handle("Bó hoa hồng giá bao nhiêu?", "c3").handler == "uc02" and not uc03.calls
    orch, _, uc03 = build(intent(["pricing"]), profile=CATALOG, faq=kb())  # hỏi phí ship, không nêu sản phẩm
    assert orch.handle("Phí ship nội thành bao nhiêu?", "c4").handler == "uc02" and not uc03.calls
    orch, _, uc03 = build(intent(["pricing", "faq"], {"product": "hồng"}), profile=CATALOG, faq=kb())
    assert orch.handle("Bó hồng giá bao nhiêu, shop mở mấy giờ?", "c5").handler == "uc02" and not uc03.calls


@pytest.mark.parametrize(
    ("tool_calls", "outputs"),
    [(0, []), (1, [NO_MATCH]), (1, [API_ERROR])],
    ids=["no-tool", "no-match", "api-error"],
)
def test_catalog_miss_falls_back_to_the_knowledge_base(tool_calls, outputs):
    uc03 = FakeUC03(reply="Dạ em chưa có thông tin này ạ.", tool_calls=tool_calls, outputs=outputs)
    orch, _, _ = build(intent(["faq"], {"product": "hồng"}), profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Hoa hồng cắm bình để được mấy ngày?", "c6")
    assert uc03.calls and res.handler == "uc02"
    assert KB_REPLY in res.reply and "Nguồn:" in res.reply and uc03.reply not in res.reply
    assert last_ai(orch, "c6") == res.reply  # bộ nhớ giữ đúng câu khách nhận, không còn câu của UC-03
    assert orch.traces[-1]["handler"] == "uc02" and orch.traces[-1]["retrieval"]
    assert "policy-answer" in skills(orch)


def test_price_next_to_an_order_question_keeps_both_answers():
    asked = intent(["order_status", "pricing"], {**ORDER, "product": "hồng"})
    # Danh mục có kết quả: UC-03 trả lời cả hai ý, không gọi kho tri thức.
    uc03 = FakeUC03(reply="Dạ đơn MM10131 đang giao, bó hồng đỏ giá 450.000đ ạ.", outputs=[ORDER_OUT, ITEMS])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi, bó hồng giá bao nhiêu?", "c7")
    assert res.handler == "uc03" and res.reply == uc03.reply and "multi_intent" not in nodes(orch)
    assert CATALOG_HINT in uc03.calls[0]["intent_hint"]
    # Danh mục không có: câu tra đơn giữ nguyên, kho tri thức trả lời phần giá ngay sau.
    uc03 = FakeUC03(reply="Dạ đơn MM10131 đang giao ạ.", outputs=[ORDER_OUT])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi, bó hồng giá bao nhiêu?", "c8")
    assert res.handler == "uc03" and res.reply.index(uc03.reply) < res.reply.index(KB_REPLY)
    assert last_ai(orch, "c8") == res.reply
    assert {"order-lookup", "policy-answer"} <= set(skills(orch))


def test_greeting_and_price_go_through_the_multi_intent_path():
    asked = intent(["chitchat", "pricing"], {"product": "hồng"})
    uc03 = FakeUC03(reply="Dạ bó hồng đỏ giá 450.000đ ạ.", outputs=[ITEMS])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Chào shop, bó hồng giá bao nhiêu?", "c9")
    assert res.handler == "uc03" and res.reply.startswith("Dạ em chào") and uc03.reply in res.reply
    assert KB_REPLY not in res.reply and "multi_intent" in nodes(orch)
    # Không có trong danh mục: câu của kho tri thức thay câu của UC-03.
    uc03 = FakeUC03(reply="Dạ em chưa tìm thấy ạ.", outputs=[NO_MATCH])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Chào shop, bó hồng giá bao nhiêu?", "c10")
    assert res.reply.startswith("Dạ em chào") and KB_REPLY in res.reply and uc03.reply not in res.reply
    assert last_ai(orch, "c10") == res.reply


def test_faq_next_to_another_request_keeps_the_knowledge_base():
    asked = intent(["order_status", "faq"], {**ORDER, "product": "tulip"})
    uc03 = FakeUC03(reply="Dạ đơn MM10131 đang giao ạ.", outputs=[ORDER_OUT])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Đơn MM10131 sđt 0393826437 sao rồi, bó tulip cần đặt trước mấy giờ?", "c11")
    assert uc03.reply in res.reply and KB_REPLY in res.reply
    assert "KHÔNG trả lời phần hỏi FAQ/giá" in uc03.calls[0]["intent_hint"]


def test_product_catalog_intent_routes_to_uc03_even_without_product_entity():
    # Câu hỏi duyệt danh mục / lọc ngân sách ("dưới 500k") không có entities.product cụ thể -> vẫn đi UC-03.
    asked = intent(["product_catalog"], {})
    uc03 = FakeUC03(reply="Dạ tiệm có Bó Nắng Sớm 350.000đ ạ.", outputs=[ITEMS])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Có mẫu hoa nào dưới 500k không?", "c12")
    assert res.handler == "uc03" and res.reply == uc03.reply and len(uc03.calls) == 1


def test_product_catalog_intent_falls_back_to_uc02_when_tenant_has_no_catalog_api():
    asked = intent(["product_catalog"], {})
    uc03 = FakeUC03(reply="không nên chạy", outputs=[])
    orch, _, _ = build(asked, profile=PROFILE, uc03=uc03, faq=kb())
    res = orch.handle("Tiệm có bán những loại hoa nào?", "c13")
    assert res.handler == "uc02" and KB_REPLY in res.reply and uc03.calls == []


def test_faq_and_product_catalog_miss_does_not_duplicate_kb_reply():
    asked = intent(["faq", "product_catalog"], {})
    uc03 = FakeUC03(reply="Dạ em chưa tìm thấy sản phẩm này ạ.", outputs=[NO_MATCH])
    orch, _, _ = build(asked, profile=CATALOG, uc03=uc03, faq=kb())
    res = orch.handle("Boxing và Pilates tập trong bao lâu?", "c14")
    assert res.reply.count(KB_REPLY) == 1
    assert uc03.reply not in res.reply
    assert skills(orch).count("policy-answer") == 1
