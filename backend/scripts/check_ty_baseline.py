"""Fail when backend/ty-baseline.json has stale entries or adds new diagnostics.

Runs ``ty check --baseline <temp_path> --update-baseline`` into a temporary file
and compares the freshly generated diagnostics against committed
``backend/ty-baseline.json``.

Fails with a non-zero exit code when:
  1. Any entry in ``backend/ty-baseline.json`` is stale (no longer emitted by ``ty``).
  2. ``ty`` emits any new diagnostic not present in ``backend/ty-baseline.json``.
  3. The committed baseline exceeds the ratchet ceiling (total or ``src/``).

Run from ``backend/``:
    uv run python scripts/check_ty_baseline.py
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_reconfigure):
    _reconfigure(encoding="utf-8")

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE = BACKEND_DIR / "ty-baseline.json"
REFRESH_COMMAND = "uv run ty check --baseline ty-baseline.json --update-baseline"

# Ratchet ceilings: prevent growing backend/ty-baseline.json via --update-baseline.
# Lower these constants whenever baseline debt is burned down further.
MAX_TOTAL_DIAGNOSTICS = 158
MAX_SRC_DIAGNOSTICS = 24

DiagnosticKey = tuple[str, int, int, int]
BaselineMap = dict[str, Counter[DiagnosticKey]]


@dataclass(frozen=True)
class BaselineComparison:
    stale_by_file: dict[str, int]
    new_by_file: dict[str, int]
    committed_total: int
    actual_total: int
    committed_src: int
    max_total: int
    max_src: int

    @property
    def stale_total(self) -> int:
        return sum(self.stale_by_file.values())

    @property
    def new_total(self) -> int:
        return sum(self.new_by_file.values())

    @property
    def exceeds_total_cap(self) -> bool:
        return self.committed_total > self.max_total

    @property
    def exceeds_src_cap(self) -> bool:
        return self.committed_src > self.max_src

    @property
    def ok(self) -> bool:
        return (
            not self.stale_by_file and not self.new_by_file and not self.exceeds_total_cap and not self.exceeds_src_cap
        )


def _resolve_ty_bin(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    sibling = Path(sys.executable).parent / ("ty.exe" if sys.platform == "win32" else "ty")
    if sibling.is_file():
        return str(sibling)
    found = shutil.which("ty")
    if found:
        return found
    return "ty"


def load_baseline(path: Path) -> BaselineMap:
    """Load a ty baseline JSON file into per-file multisets of diagnostic tuples."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    files = raw.get("files")
    if not isinstance(files, dict):
        raise ValueError(f"Invalid ty baseline format in {path}: expected top-level 'files' object")
    parsed: BaselineMap = {}
    for file_path, entries in files.items():
        if not isinstance(file_path, str) or not isinstance(entries, list):
            raise ValueError(f"Invalid ty baseline entry for {file_path!r} in {path}")
        counter: Counter[DiagnosticKey] = Counter()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid diagnostic entry in {file_path!r}: {entry!r}")
            key: DiagnosticKey = (
                str(entry["rule"]),
                int(entry["startColumn"]),
                int(entry["endColumn"]),
                int(entry["lineCount"]),
            )
            counter[key] += 1
        if counter:
            parsed[file_path] = counter
    return parsed


def generate_fresh_baseline(backend_dir: Path, ty_bin: str) -> BaselineMap:
    """Run ``ty check --baseline <temp_path> --update-baseline`` and parse the result."""
    with tempfile.TemporaryDirectory(prefix="ty-baseline-check-") as tmp_dir:
        temp_baseline = Path(tmp_dir) / "ty-baseline.json"
        proc = subprocess.run(
            [ty_bin, "check", "--baseline", str(temp_baseline), "--update-baseline"],
            cwd=backend_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            details = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"ty check --update-baseline failed (exit {proc.returncode}): {details}")
        if not temp_baseline.is_file():
            # When 0 diagnostics exist, ty may not write the file; treat as empty baseline.
            return {}
        return load_baseline(temp_baseline)


def compare_baselines(
    committed: BaselineMap,
    actual: BaselineMap,
    *,
    max_total: int = MAX_TOTAL_DIAGNOSTICS,
    max_src: int = MAX_SRC_DIAGNOSTICS,
) -> BaselineComparison:
    """Compare committed baseline multisets against freshly generated ty diagnostics."""
    stale_by_file: dict[str, int] = {}
    new_by_file: dict[str, int] = {}

    for file_path in sorted(set(committed) | set(actual)):
        committed_counts = committed.get(file_path, Counter())
        actual_counts = actual.get(file_path, Counter())

        stale = committed_counts - actual_counts
        if stale:
            stale_by_file[file_path] = sum(stale.values())

        added = actual_counts - committed_counts
        if added:
            new_by_file[file_path] = sum(added.values())

    committed_total = sum(sum(c.values()) for c in committed.values())
    actual_total = sum(sum(c.values()) for c in actual.values())
    committed_src = sum(sum(c.values()) for f, c in committed.items() if f.startswith("src/"))

    return BaselineComparison(
        stale_by_file=stale_by_file,
        new_by_file=new_by_file,
        committed_total=committed_total,
        actual_total=actual_total,
        committed_src=committed_src,
        max_total=max_total,
        max_src=max_src,
    )


def format_report(comparison: BaselineComparison, committed: BaselineMap) -> str:
    """Format a human-readable report for CI and pre-commit output."""
    if comparison.ok:
        return (
            f"OK: backend/ty-baseline.json is fresh "
            f"({comparison.committed_total}/{comparison.max_total} total, "
            f"{comparison.committed_src}/{comparison.max_src} in src/)."
        )

    lines: list[str] = []
    if comparison.stale_by_file:
        lines.append(
            f"ERROR: backend/ty-baseline.json contains {comparison.stale_total} stale entry(ies) "
            f"across {len(comparison.stale_by_file)} file(s):"
        )
        for file_path, count in comparison.stale_by_file.items():
            lines.append(f"  - {file_path}: {count} stale")
        lines.append(f"Prune stale entries by running (from backend/):\n  {REFRESH_COMMAND}")

    if comparison.new_by_file:
        lines.append(
            f"ERROR: ty reported {comparison.new_total} new unbaselined diagnostic(s) "
            f"across {len(comparison.new_by_file)} file(s):"
        )
        for file_path, count in comparison.new_by_file.items():
            lines.append(f"  - {file_path}: {count} new")
        lines.append("Fix the new type error(s) instead of adding them to backend/ty-baseline.json.")

    if comparison.exceeds_total_cap:
        lines.append(
            f"ERROR: backend/ty-baseline.json grew to {comparison.committed_total} diagnostic(s), "
            f"exceeding the ratchet ceiling of {comparison.max_total}."
        )
        top_files = sorted(
            ((file_path, sum(counts.values())) for file_path, counts in committed.items()),
            key=lambda item: (-item[1], item[0]),
        )[:10]
        for file_path, count in top_files:
            lines.append(f"  - {file_path}: {count} baselined")

    if comparison.exceeds_src_cap:
        lines.append(
            f"ERROR: backend/ty-baseline.json has {comparison.committed_src} diagnostic(s) under src/, "
            f"exceeding the src/ ratchet ceiling of {comparison.max_src}."
        )
        src_files = sorted(
            (file_path, sum(counts.values())) for file_path, counts in committed.items() if file_path.startswith("src/")
        )
        for file_path, count in src_files:
            lines.append(f"  - {file_path}: {count} baselined")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check backend/ty-baseline.json for stale entries or growth.")
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
        help="Path to committed ty-baseline.json (default: backend/ty-baseline.json).",
    )
    parser.add_argument(
        "--backend-dir",
        type=Path,
        default=BACKEND_DIR,
        help="Backend working directory where ty check runs.",
    )
    parser.add_argument(
        "--ty-bin",
        default=None,
        help="Optional explicit path to the ty executable.",
    )
    parser.add_argument(
        "--max-total",
        type=int,
        default=MAX_TOTAL_DIAGNOSTICS,
        help="Maximum allowed total diagnostics in ty-baseline.json.",
    )
    parser.add_argument(
        "--max-src",
        type=int,
        default=MAX_SRC_DIAGNOSTICS,
        help="Maximum allowed diagnostics under src/ in ty-baseline.json.",
    )
    args = parser.parse_args(argv)

    if not args.baseline.is_file():
        print(f"ERROR: baseline file not found: {args.baseline}")
        return 1

    try:
        committed = load_baseline(args.baseline)
        actual = generate_fresh_baseline(args.backend_dir, _resolve_ty_bin(args.ty_bin))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}")
        return 1

    comparison = compare_baselines(
        committed,
        actual,
        max_total=args.max_total,
        max_src=args.max_src,
    )
    print(format_report(comparison, committed))
    return 0 if comparison.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
