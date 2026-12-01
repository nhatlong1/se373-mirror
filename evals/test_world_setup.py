"""Ticket 03: a case that declares initial API state gets a clean, reproducible world per run."""

from __future__ import annotations

from pathlib import Path

from evals.harness.world import build_world
from evals.schemas import CaseSetup

SETUP = CaseSetup.model_validate({"api": {"now": "2026-10-16T15:00:00+07:00"}})


def test_two_worlds_from_the_same_api_setup_share_a_fingerprint(tmp_path: Path) -> None:
    first = build_world("iron-viet-fitness", SETUP, tmp_root=tmp_path)
    second = build_world("iron-viet-fitness", SETUP, tmp_root=tmp_path)
    try:
        assert first.api_state()["now"] == "2026-10-16T15:00:00+07:00"
        assert first.fingerprint() == second.fingerprint()
    finally:
        first.close()
        second.close()


def test_pre_case_mutation_is_reset_by_the_next_world(tmp_path: Path) -> None:
    first = build_world("iron-viet-fitness", SETUP, tmp_root=tmp_path)
    try:
        clean = first.fingerprint()
        first.http.post("/_admin/load", json={"now": "2026-10-18T09:00:00+07:00"}).raise_for_status()
        assert first.fingerprint() != clean
    finally:
        first.close()

    second = build_world("iron-viet-fitness", SETUP, tmp_root=tmp_path)
    try:
        assert second.fingerprint() == clean
        assert second.api_state()["now"] == "2026-10-16T15:00:00+07:00"
    finally:
        second.close()


def test_world_close_removes_its_temporary_state(tmp_path: Path) -> None:
    world = build_world("moc-mien-florist", SETUP, tmp_root=tmp_path)
    case_dir = world.tmp
    assert case_dir.exists()
    world.close()
    assert not case_dir.exists()


def test_unknown_setup_keys_are_rejected() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        CaseSetup.model_validate({"api": {"now": "2026-10-16T15:00:00+07:00", "not_a_field": 1}})
