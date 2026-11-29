"""Attest the UC-02 dataset: line count, schema, ground truth, and dropped fields.

These tests read ``evals/uc02/cases.jsonl`` as data. They do not import the backend
evaluation package or the production Knowledge Service.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from evals.harness.kb import CORPUS_DIRS
from evals.schemas import CaseSetup, KBSetup, UC02EvalCase

CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "uc02" / "cases.jsonl"

EXPECTED_LINES = 109
EXPECTED_EV_COUNTS = {
    "EV-POLICY-01": 66,
    "EV-POLICY-02": 5,
    "EV-POLICY-03": 10,
    "EV-POLICY-04": 10,
    "EV-POLICY-05": 4,
    "EV-POLICY-06": 4,
    "EV-POLICY-07": 5,
    "EV-POLICY-08": 5,
}
EXPECTED_NO_INFO = 15
EXPECTED_NO_INFO_EVS = {"EV-POLICY-04", "EV-POLICY-06", "EV-POLICY-07"}
EXPECTED_ANSWERABLE = 94
# Cases that mutate the knowledge base: a fixture document or a single re-index edit.
EXPECTED_KB_LIFECYCLE_SETUP_IDS = {
    "EV-POLICY-05-MM-01",
    "EV-POLICY-05-MM-02",
    "EV-POLICY-05-MM-03",
    "EV-POLICY-05-IV-03",
    "EV-POLICY-07-MM-03",
    "EV-POLICY-07-IV-02",
    "EV-POLICY-08-MM-02",
    "EV-POLICY-08-IV-03",
}
# Read-only conditional-policy cases: a deterministic API clock plus the real base corpus.
EXPECTED_STATEFUL_SETUP_IDS = {
    "EV-POLICY-02-IV-01",
    "EV-POLICY-02-IV-02",
    "EV-POLICY-02-IV-03",
    "EV-POLICY-02-MM-01",
    "EV-POLICY-02-MM-02",
}
DROPPED_FIELDS = (
    "scenario_type",
    "difficulty",
    "taxonomy",
    "policy_rules",
    "target_documents",
    "expected_chunks",
    "expected_citations",
    "must_offer_ticket",
    "expected_status",
)
ACCEPT_KEYS = {
    "must_cite",
    "must_contain_any",
    "must_not_contain",
    "must_not_invent",
    "must_reply_or_clarify",
}


def _load_lines(path: Path = CASES_PATH) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _load_rows(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    return [json.loads(line) for line in _load_lines(path) if line.strip()]


def _assert_gold_docs_exist(rows: list[dict[str, Any]]) -> None:
    missing: list[str] = []
    for row in rows:
        corpus = CORPUS_DIRS[row["workspace"]]
        raw_kb = (row.get("setup") or {}).get("kb")
        if raw_kb is not None:
            kb_setup = KBSetup.model_validate(raw_kb)
            active_fixtures = {
                doc.doc_id for doc in kb_setup.fixture_docs if doc.status == "active"
            }
            if kb_setup.reindex_edit is not None:
                active_fixtures.add(kb_setup.reindex_edit.doc_id)
            for doc in row["gold_docs"]:
                in_fixture = doc in active_fixtures
                in_corpus = kb_setup.base_corpus and (corpus / doc).is_file()
                if not (in_fixture or in_corpus):
                    missing.append(f"{row['id']}: {row['workspace']}/{doc}")
        else:
            for doc in row["gold_docs"]:
                if not (corpus / doc).is_file():
                    missing.append(f"{row['id']}: {row['workspace']}/{doc}")
    assert not missing, f"gold_docs missing from the corpus: {missing}"


def test_cases_file_has_109_non_empty_lines() -> None:
    lines = _load_lines()
    assert len(lines) == EXPECTED_LINES
    assert all(line.strip() for line in lines)


def test_ids_are_unique() -> None:
    rows = _load_rows()
    ids = [row["id"] for row in rows]
    assert len(ids) == EXPECTED_LINES
    assert len(set(ids)) == EXPECTED_LINES


def test_every_row_validates_against_uc02_schema() -> None:
    invalid: list[str] = []
    for row in _load_rows():
        try:
            UC02EvalCase.model_validate(row)
        except ValueError as exc:
            invalid.append(f"{row['id']}: {exc}")
    assert not invalid, f"invalid UC-02 rows: {invalid}"


def test_ev_distribution_is_frozen() -> None:
    rows = _load_rows()
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["ev"]] = counts.get(row["ev"], 0) + 1
    assert counts == EXPECTED_EV_COUNTS


def test_expect_no_info_split() -> None:
    rows = _load_rows()
    no_info = [row for row in rows if row["expect_no_info"]]
    answerable = [row for row in rows if not row["expect_no_info"]]
    assert len(no_info) == EXPECTED_NO_INFO
    assert len(answerable) == EXPECTED_ANSWERABLE
    assert {row["ev"] for row in no_info} <= EXPECTED_NO_INFO_EVS


def test_negative_rows_have_no_gold_docs_and_answerable_rows_have_gold_docs() -> None:
    rows = _load_rows()
    assert all(not row["gold_docs"] for row in rows if row["expect_no_info"])
    assert all(row["gold_docs"] for row in rows if not row["expect_no_info"])


def test_gold_docs_exist_in_workspace_corpus() -> None:
    _assert_gold_docs_exist(_load_rows())


def test_dropped_fields_are_absent() -> None:
    for row in _load_rows():
        present = set(row) & set(DROPPED_FIELDS)
        assert not present, f"{row['id']} still carries dropped fields: {sorted(present)}"


def test_setup_blocks_are_declared_and_valid() -> None:
    """Every declared setup is well-formed, and only the two designated groups carry one.

    * EV-05/07/08 lifecycle cases mutate the knowledge base: a fixture document or one re-index edit.
    * EV-02 conditional-policy cases are read-only: a deterministic API clock plus the real base corpus.
    """
    rows = _load_rows()
    setup_ids: set[str] = set()
    for row in rows:
        raw_setup = row.get("setup")
        if raw_setup is None:
            continue
        assert set(raw_setup) <= {"api", "tickets", "kb", "profiles"}, (
            f"{row['id']} carries unexpected setup keys: {sorted(raw_setup)}"
        )
        case_setup = CaseSetup.model_validate(raw_setup)
        assert any((case_setup.api, case_setup.tickets, case_setup.kb, case_setup.profiles)), (
            f"{row['id']} has an empty setup block"
        )
        setup_ids.add(row["id"])
        if row["id"] in EXPECTED_KB_LIFECYCLE_SETUP_IDS:
            assert case_setup.kb is not None, f"{row['id']} lifecycle case lost setup.kb"
            assert case_setup.kb.fixture_docs or case_setup.kb.reindex_edit is not None, (
                f"{row['id']} has empty setup.kb"
            )
        elif row["id"] in EXPECTED_STATEFUL_SETUP_IDS:
            assert case_setup.api is not None and case_setup.api.now, f"{row['id']} lost its fixed API clock"
            assert case_setup.kb is not None and case_setup.kb.base_corpus, (
                f"{row['id']} must load the real base corpus"
            )
            assert not case_setup.kb.fixture_docs and case_setup.kb.reindex_edit is None, (
                f"{row['id']} must not mutate the knowledge base"
            )
        else:
            raise AssertionError(f"{row['id']} carries a setup block outside the declared groups")
    assert setup_ids == EXPECTED_KB_LIFECYCLE_SETUP_IDS | EXPECTED_STATEFUL_SETUP_IDS


def test_no_must_contain_all() -> None:
    for row in _load_rows():
        for index, entry in enumerate(row["accept"]):
            assert "must_contain_all" not in entry, f"{row['id']} accept[{index}] carries must_contain_all"


def test_accept_entries_have_the_five_root_keys() -> None:
    for row in _load_rows():
        for index, entry in enumerate(row["accept"]):
            missing = ACCEPT_KEYS - set(entry)
            assert not missing, f"{row['id']} accept[{index}] missing {sorted(missing)}"


def test_mutated_row_fails_ground_truth_attestation() -> None:
    mutated = copy.deepcopy(_load_rows())
    mutated[0]["gold_docs"] = ["khong-ton-tai-trong-corpus.md"]
    try:
        _assert_gold_docs_exist(mutated)
    except AssertionError:
        return
    raise AssertionError("a mutated row passed the ground-truth check")