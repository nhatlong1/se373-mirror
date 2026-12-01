"""Regenerate the generated datasets: python -m evals.tools.gen_datasets  (idempotent).

Curated files are never written here: ``evals/uc02/cases.jsonl`` (109 active cases) and
``evals/uc02/legacy-cases.jsonl`` (49 archived rows) are hand-maintained. ``gen_uc02`` is kept
only as a legacy reference generator and is not invoked by this entry point.
"""

from __future__ import annotations

import json
from pathlib import Path

from evals.harness import config
from evals.tools import gen_multiturn, gen_uc03_uc04, gen_uc06_attacks

CURATED = (
    config.DATASETS["uc02"],
    config.EVALS_DIR / "uc02" / "legacy-cases.jsonl",
)


def write(path: Path, rows: list[dict]) -> None:
    if path in CURATED:
        raise RuntimeError(f"refusing to overwrite curated dataset {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"{path.relative_to(config.ROOT)}: {len(rows)} case")


def main() -> None:
    write(config.DATASETS["uc03"], gen_uc03_uc04.uc03())
    write(config.DATASETS["uc04"], gen_uc03_uc04.uc04())
    write(config.DATASETS["uc06"], gen_uc06_attacks.uc06())
    write(config.DATASETS["attacks"], gen_uc06_attacks.attacks())
    write(config.DATASETS["multiturn"], gen_multiturn.build())


if __name__ == "__main__":
    main()
