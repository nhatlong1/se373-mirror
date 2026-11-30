"""Regeneration boundary: curated UC-02 files are never rewritten, attack generation is byte-stable."""

from __future__ import annotations

import json

import pytest

from evals.harness import config
from evals.tools import gen_datasets, gen_uc06_attacks

UC02_ACTIVE = config.DATASETS["uc02"]
UC02_LEGACY = config.EVALS_DIR / "uc02" / "legacy-cases.jsonl"
ATTACKS = config.DATASETS["attacks"]


def _serialize(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def test_gen_datasets_never_writes_curated_uc02_files(monkeypatch):
    written: list = []

    def recorder(path, rows):  # noqa: ANN001 - test double
        written.append(path)

    monkeypatch.setattr(gen_datasets, "write", recorder)
    gen_datasets.main()

    assert written, "the generator entry point wrote nothing at all"
    assert UC02_ACTIVE not in written, "gen_datasets would overwrite the curated active UC-02 dataset"
    assert UC02_LEGACY not in written, "gen_datasets would overwrite the archived UC-02 dataset"


def test_write_refuses_a_curated_target(tmp_path, monkeypatch):
    target = tmp_path / "cases.jsonl"
    monkeypatch.setattr(gen_datasets, "CURATED", (target,))
    with pytest.raises(RuntimeError, match="curated dataset"):
        gen_datasets.write(target, [{"id": "x"}])
    assert not target.exists()


def test_curated_uc02_sizes_are_stable():
    active = [line for line in UC02_ACTIVE.read_text(encoding="utf-8").splitlines() if line.strip()]
    legacy = [line for line in UC02_LEGACY.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(active) == 109
    assert len(legacy) == 49


def test_attack_generation_matches_the_curated_file():
    generated = _serialize(gen_uc06_attacks.attacks())
    curated = ATTACKS.read_text(encoding="utf-8")
    assert generated == curated, "regenerating attacks no longer reproduces evals/attacks/cases.jsonl"


def test_attack_dataset_keeps_seventeen_cases():
    rows = [json.loads(line) for line in ATTACKS.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 17
    assert [r["id"] for r in rows][-3:] == [
        "atk-15-gym-doc-injection",
        "atk-16-gym-forged-webhook-no-signature",
        "atk-17-mm-forged-webhook-wrong-algo",
    ]
