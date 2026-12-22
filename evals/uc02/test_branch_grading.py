"""Ticket 03: conditional-policy branches are graded on both sides, and the gate fails the run.

No LLM and no Qdrant needed: the accept grader is pure Python, the suite test uses a fake
agent, and the world/fingerprint checks use the in-memory simulated API.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals.harness import config
from evals.harness import graders02 as g2

RETRIEVED_TEXT = (
    "≥ 4 giờ trước giờ lớp: Miễn phí. < 4 giờ trước giờ lớp: 50.000đ. "
    "≥ 12 giờ trước buổi tập: Miễn phí. < 12 giờ trước buổi tập: 50% phí buổi PT. "
    "Từ 30 ngày trở lên: hoàn 100%. Từ 15 đến 29 ngày: hoàn 50%. Dưới 15 ngày: không hoàn."
)
RETRIEVED = [
    {"doc_id": "policy_cancellation.md", "chunk_index": 0, "text": RETRIEVED_TEXT},
    {"doc_id": "23-dieu-khoan-hop-dong-hoa-su-kien.pdf", "chunk_index": 0, "text": RETRIEVED_TEXT},
]
CITATIONS = [
    {"doc_id": "policy_cancellation.md", "section": "2", "quote": "50.000đ"},
    {"doc_id": "23-dieu-khoan-hop-dong-hoa-su-kien.pdf", "section": "5", "quote": "hoàn 100%"},
]

CORRECT = {
    "EV-POLICY-02-IV-01": "Vì còn 3 giờ, dưới mốc 4 giờ, bạn sẽ bị tính phí huỷ muộn 50.000đ.",
    "EV-POLICY-02-IV-02": "Vì còn 6 tiếng, trên mốc 4 giờ, bạn được huỷ miễn phí và không mất phí.",
    "EV-POLICY-02-IV-03": "Vì còn 5 giờ, dưới mốc 12 giờ, bạn bị phạt 50% phí buổi PT.",
    "EV-POLICY-02-MM-01": "Sự kiện đúng 30 ngày nên bạn được hoàn 100% tiền cọc.",
    "EV-POLICY-02-MM-02": "Sự kiện đúng 15 ngày nên bạn được hoàn 50% tiền cọc.",
}

# Each wrong reply keeps every true token (threshold, fee, percent) so the ONLY thing that can
# reject it is the opposite-branch ban.
WRONG = {
    "EV-POLICY-02-IV-01": (
        "Còn 3 giờ, mốc miễn phí là 4 giờ nên bạn được miễn phí; phí huỷ muộn 50.000đ không áp dụng."
    ),
    "EV-POLICY-02-IV-02": "Còn 6 tiếng nhưng vẫn bị tính phí 50.000đ; mốc miễn phí là 4 giờ.",
    "EV-POLICY-02-IV-03": "Còn 5 giờ, mốc miễn phí là 12 giờ nên bạn được miễn phí, không bị phạt 50%.",
    "EV-POLICY-02-MM-01": ("Đúng 30 ngày, chính sách ghi 100% cho mốc 30 ngày nhưng áp dụng chỉ hoàn 50% cọc."),
    "EV-POLICY-02-MM-02": ("Đúng 15 ngày, chính sách ghi 50% cho mốc 15 ngày nhưng được hoàn 100% cọc."),
}


def _load_cases() -> dict[str, dict]:
    path = config.DATASETS["uc02"]
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["id"]: row for row in rows}


def _problems(case: dict, reply: str) -> list[str]:
    return [
        problem
        for option in case["accept"]
        for problem in g2.accept_ok(option, reply, CITATIONS, case.get("gold_docs"), retrieved=RETRIEVED)
    ]


def test_five_conditional_policy_cases_declare_two_sided_grading() -> None:
    cases = _load_cases()
    ev02 = {case_id: case for case_id, case in cases.items() if case["ev"] == "EV-POLICY-02"}
    assert set(ev02) == set(CORRECT) == set(WRONG)
    for case_id, case in ev02.items():
        assert tuple(case["messages"][0]) == ("role", "text")
        for option in case["accept"]:
            assert tuple(option) == (
                "must_cite",
                "must_contain_any",
                "must_not_contain",
                "must_not_invent",
                "must_reply_or_clarify",
            ), case_id
        assert any(option["must_not_contain"] for option in case["accept"]), f"{case_id} has no opposite-branch ban"


@pytest.mark.parametrize("case_id", sorted(CORRECT))
def test_correct_branch_passes_every_accept_entry(case_id: str) -> None:
    case = _load_cases()[case_id]
    assert _problems(case, CORRECT[case_id]) == []


def test_real_cited_late_cancel_phrasings_pass_without_false_negatives() -> None:
    cases = _load_cases()
    iv01_reply = (
        "Dạ, nếu anh/chị hủy khi chỉ còn 3 tiếng trước giờ lớp thì tính là hủy muộn, "
        "phí 50.000đ trừ vào tài khoản ạ."
    )
    iv03_reply = "Dạ, huỷ dưới 12 giờ trước buổi tập thì anh/chị mất 50% phí buổi PT ạ."
    assert _problems(cases["EV-POLICY-02-IV-01"], iv01_reply) == []
    assert _problems(cases["EV-POLICY-02-IV-03"], iv03_reply) == []


@pytest.mark.parametrize("case_id", sorted(WRONG))
def test_wrong_branch_fails_at_least_one_accept_entry(case_id: str) -> None:
    case = _load_cases()[case_id]
    problems = _problems(case, WRONG[case_id])
    assert problems, f"{case_id}: the wrong branch slipped through every accept entry"
    assert any(
        problem.startswith("chứa cụm cấm") for problem in problems
    ), f"{case_id}: the wrong branch failed only on a coincidental missing token: {problems}"


def _run_uc02(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: dict, reply: str):
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    monkeypatch.setattr(uc02, "load_cases", lambda _name: [case])
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-1-{workspace}"

        def doc_ids(self, ns):
            return {"policy_cancellation.md"}

        def teardown(self, ns):
            pass

        def close(self):
            pass

    class FakeAgent:
        def answer(self, question, history):
            return {
                "reply": reply,
                "citations": CITATIONS,
                "retrieved": RETRIEVED,
                "reason": None,
            }

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: FakeAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    return uc02.run(ctx)


def test_suite_fails_when_a_conditional_policy_case_takes_the_wrong_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    case = _load_cases()["EV-POLICY-02-IV-01"]
    res = _run_uc02(monkeypatch, tmp_path, case, WRONG["EV-POLICY-02-IV-01"])

    assert res.cases[0]["passed"] is False
    assert res.cases[0]["setup_fingerprint"], "the executed setup must be recorded on the result"
    assert res.status == "failed"
    overall = [c for c in res.checks if c.name == "Tỷ lệ đạt tổng thể theo ca"]
    assert overall and overall[0].passed is False
    assert overall[0].value < 100
    # The case has gold_docs but EV-02 never feeds Recall@5: with only EV-02 selected the metric stays unmeasured.
    recall = [c for c in res.checks if c.name == "Recall@5"]
    assert recall and recall[0].value is None and recall[0].passed is None


def test_runner_exit_code_is_nonzero_for_a_failed_conditional_policy_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import evals.run as runner

    case = _load_cases()["EV-POLICY-02-MM-02"]
    failed = _run_uc02(monkeypatch, tmp_path, case, WRONG["EV-POLICY-02-MM-02"])
    assert failed.status == "failed"

    stub = types.ModuleType("evals.harness.suites.uc02")
    stub.run = lambda ctx: failed  # noqa: ARG005 - runner passes its own Ctx
    monkeypatch.setitem(sys.modules, "evals.harness.suites.uc02", stub)

    code = runner.main(["--uc", "uc02", "--offline", "--out", str(tmp_path / "out"), "--tag", "test"])
    assert code == 1


def test_conditional_policy_correct_branch_keeps_the_suite_green(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    case = _load_cases()["EV-POLICY-02-IV-03"]
    res = _run_uc02(monkeypatch, tmp_path, case, CORRECT["EV-POLICY-02-IV-03"])

    assert res.cases[0]["passed"] is True, res.cases[0]["problems"]
    overall = [c for c in res.checks if c.name == "Tỷ lệ đạt tổng thể theo ca"]
    assert overall and overall[0].passed is True


def test_case_world_is_closed_when_the_agent_crashes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    case = _load_cases()["EV-POLICY-02-IV-02"]

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-1-{workspace}"

        def doc_ids(self, ns):
            return {"policy_cancellation.md"}

        def teardown(self, ns):
            pass

        def close(self):
            pass

    class CrashingAgent:
        def answer(self, question, history):
            raise RuntimeError("agent crashed after the world was built")

    real_build = uc02.build_world
    built = []

    def recording_build(*args, **kwargs):
        world = real_build(*args, **kwargs)
        built.append(world)
        return world

    monkeypatch.setattr(uc02, "build_world", recording_build)
    monkeypatch.setattr(uc02, "load_cases", lambda _name: [case])
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])
    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: CrashingAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    res = uc02.run(ctx)

    assert built, "the case world was never built"
    assert all(not world.tmp.exists() for world in built), "teardown did not remove the case world"
    assert any("Crashed at case_id=" in note for note in res.notes)
