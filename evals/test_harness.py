"""Tests for the eval framework: reproducible resets, percentiles, freezing, dataset coverage (no LLM needed)."""

from __future__ import annotations

from evals.harness import config
from evals.harness.freeze import manifest
from evals.harness.loader import dataset_report
from evals.harness.metrics import percentile
from evals.harness.world import build_world


def test_percentile_nearest_rank():
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([5], 95) == 5
    assert percentile([], 95) in (None, 0)


def test_world_reset_is_reproducible(tmp_path):
    a = build_world("moc-mien-florist", tmp_root=tmp_path)
    b = build_world("moc-mien-florist", tmp_root=tmp_path)
    try:
        assert a.fingerprint() == b.fingerprint()
    finally:
        a.close()
        b.close()


def test_dataset_meets_minimums():
    checks, problems = dataset_report()
    assert not problems
    assert [c.name for c in checks if c.passed is False] == []


def test_manifest_covers_all_datasets():
    files = manifest()["files"]
    for path in config.DATASETS.values():
        assert path.relative_to(config.ROOT).as_posix() in files
