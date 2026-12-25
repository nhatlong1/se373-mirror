"""Unit tests for backend/scripts/check_ty_baseline.py."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import check_ty_baseline as ctb  # noqa: E402


def _entry(rule: str = "missing-attribute", start: int = 1, end: int = 10, lines: int = 1) -> dict[str, object]:
    return {"rule": rule, "startColumn": start, "endColumn": end, "lineCount": lines}


def test_matching_baseline_passes() -> None:
    baseline = {
        "src/foo.py": Counter({("missing-attribute", 1, 10, 1): 1}),
        "tests/test_foo.py": Counter({("invalid-argument-type", 2, 8, 1): 2}),
    }
    cmp = ctb.compare_baselines(baseline, baseline, max_total=3, max_src=1)
    assert cmp.ok is True
    assert cmp.stale_by_file == {}
    assert cmp.new_by_file == {}
    assert "OK:" in ctb.format_report(cmp, baseline)


def test_stale_entry_fails_and_reports_file_and_count() -> None:
    committed = {
        "src/foo.py": Counter({("missing-attribute", 1, 10, 1): 2}),
    }
    actual = {
        "src/foo.py": Counter({("missing-attribute", 1, 10, 1): 1}),
    }
    cmp = ctb.compare_baselines(committed, actual, max_total=5, max_src=5)
    assert cmp.ok is False
    assert cmp.stale_by_file == {"src/foo.py": 1}
    report = ctb.format_report(cmp, committed)
    assert "src/foo.py: 1 stale" in report
    assert ctb.REFRESH_COMMAND in report


def test_new_unbaselined_diagnostic_fails_and_reports_file_and_count() -> None:
    committed: ctb.BaselineMap = {}
    actual = {
        "src/bar.py": Counter({("invalid-argument-type", 4, 12, 1): 3}),
    }
    cmp = ctb.compare_baselines(committed, actual, max_total=10, max_src=10)
    assert cmp.ok is False
    assert cmp.new_by_file == {"src/bar.py": 3}
    report = ctb.format_report(cmp, committed)
    assert "src/bar.py: 3 new" in report


def test_baseline_growth_exceeding_ceiling_fails() -> None:
    grown = {
        "src/foo.py": Counter({("missing-attribute", 1, 10, 1): 2}),
        "tests/test_foo.py": Counter({("invalid-argument-type", 2, 8, 1): 2}),
    }
    cmp = ctb.compare_baselines(grown, grown, max_total=3, max_src=1)
    assert cmp.ok is False
    assert cmp.exceeds_total_cap is True
    assert cmp.exceeds_src_cap is True
    report = ctb.format_report(cmp, grown)
    assert "exceeding the ratchet ceiling of 3" in report
    assert "src/foo.py: 2 baselined" in report


def test_shrinking_baseline_passes() -> None:
    shrunk = {
        "src/foo.py": Counter({("missing-attribute", 1, 10, 1): 1}),
    }
    cmp = ctb.compare_baselines(shrunk, shrunk, max_total=10, max_src=5)
    assert cmp.ok is True


def test_load_baseline_handles_duplicate_entries(tmp_path: Path) -> None:
    baseline_file = tmp_path / "ty-baseline.json"
    baseline_file.write_text(
        json.dumps(
            {
                "version": 0,
                "files": {
                    "scripts/demo.py": [_entry("not-callable", 4, 44, 1), _entry("not-callable", 4, 44, 1)],
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = ctb.load_baseline(baseline_file)
    assert loaded["scripts/demo.py"][("not-callable", 4, 44, 1)] == 2
