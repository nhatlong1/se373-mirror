"""Freeze the dataset: record the SHA-256 of every scored data file in evals/DATASET_FREEZE.json.

Once frozen, the runner checks the hashes before running; if the dataset was edited it reports "drift" and the
baseline/after runs are no longer comparable. To change the dataset: edit →
`python -m evals.run --freeze --reason "..."` (the reason is recorded in `history`).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.harness import config
from evals.harness.loader import dataset_report


def _sha(path: Path) -> str:
    # Chuẩn hoá xuống dòng: Git trên Windows (core.autocrlf) checkout LF thành CRLF, nội dung không đổi
    # nhưng byte đổi -> trước đây mọi file đều bị báo "đã sửa sau khi đóng băng". File LF cho cùng mã băm như cũ.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def frozen_files() -> list[Path]:
    files = [p for p in config.DATASETS.values()] + list(config.EXTRA_FROZEN)
    for ws in config.WORKSPACES:  # trạng thái API ban đầu cũng là một phần của dataset
        files += [config.MOCK_DATA_DIR / ws / name for name in ("data.json", "meta.json", "policy.json")]
    return sorted(p for p in files if p.exists())


def manifest() -> dict[str, Any]:
    entries = {}
    for p in frozen_files():
        rel = p.relative_to(config.ROOT).as_posix()
        entries[rel] = {"sha256": _sha(p), "lines": len(p.read_text(encoding="utf-8").splitlines())}
    combined = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    return {"files": entries, "combined_sha256": combined}


def load_freeze() -> dict[str, Any] | None:
    if not config.FREEZE_FILE.exists():
        return None
    return json.loads(config.FREEZE_FILE.read_text(encoding="utf-8"))


def verify() -> list[str]:
    """List of differences from the frozen version (empty = OK). Not frozen yet -> a single line saying so."""
    frozen = load_freeze()
    if frozen is None:
        return ["dataset CHƯA được đóng băng (python -m evals.run --freeze)"]
    now = manifest()["files"]
    problems = []
    if frozen.get("freeze_version") != config.DATASET_FREEZE_VERSION:
        problems.append(
            f"phiên bản đóng băng không khớp: {frozen.get('freeze_version')!r} != {config.DATASET_FREEZE_VERSION!r}"
        )
    if frozen.get("schema_version") != config.DATASET_SCHEMA_VERSION:
        problems.append(
            f"phiên bản schema không khớp: {frozen.get('schema_version')!r} != {config.DATASET_SCHEMA_VERSION!r}"
        )
    for rel, meta in frozen["files"].items():
        if rel not in now:
            problems.append(f"mất file: {rel}")
        elif now[rel]["sha256"] != meta["sha256"]:
            problems.append(f"file đã bị sửa sau khi đóng băng: {rel}")
    problems += [f"file mới chưa nằm trong bản đóng băng: {rel}" for rel in now if rel not in frozen["files"]]
    return problems


def freeze(reason: str, *, force: bool = False) -> dict[str, Any]:
    checks, problems = dataset_report()
    failing = [c.name for c in checks if c.passed is False]
    if (failing or problems) and not force:
        raise SystemExit("Không đóng băng: dataset chưa đạt:\n  " + "\n  ".join(failing + problems))
    previous = load_freeze()
    prev_history_entry: list[dict[str, Any]] = []
    if previous:
        prev_history_entry.append(
            {
                "freeze_version": previous.get("freeze_version", "v1"),
                "frozen_at": previous["frozen_at"],
                "reason": previous["reason"],
                "combined_sha256": previous["combined_sha256"],
            }
        )
    data = {
        "freeze_version": config.DATASET_FREEZE_VERSION,
        "schema_version": config.DATASET_SCHEMA_VERSION,
        "workspaces": list(config.WORKSPACES),
        **manifest(),
        "frozen_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "reason": reason,
        "history": (previous or {}).get("history", []) + prev_history_entry,
        "counts": {
            uc: sum(1 for _ in config.DATASETS[uc].read_text(encoding="utf-8").splitlines() if _.strip())
            for uc in config.DATASETS
        },
    }
    config.FREEZE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data
