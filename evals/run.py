"""Run the whole eval suite with one command:  python -m evals.run --all [--offline] [--tag baseline]

No Messenger needed. Output: evals/results/<tag>/<timestamp>/{results.json,summary.md,<uc>_cases.jsonl}.
Exit code 0 only when every measured criterion passes and no suite is blocked (except with --offline).
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import sys
import tempfile
import traceback
import uuid
import warnings
from datetime import datetime
from pathlib import Path

from evals.harness import config  # noqa: F401  (đặt sys.path)
from evals.harness.freeze import freeze, verify
from evals.harness.loader import dataset_report
from evals.harness.report import run_metadata, write_report
from evals.harness.results import Check, SuiteResult

SUITES = ["uc01", "uc02", "uc03", "uc04", "uc06", "uc08", "attacks", "multiturn"]
_LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}
_NOISY_THIRD_PARTY_LOGGERS = ("httpx", "httpcore", "openai", "botocore", "urllib3", "qdrant_client")


def _configure_logging(out_dir: Path, console_level: str = "WARNING", debug: bool = False) -> None:
    """Configure eval.log (INFO+) and stderr (WARNING+ by default), clamping third-party noise."""
    warnings.filterwarnings("ignore", message=r".*PydanticSerializationUnexpectedValue.*")
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s")

    file_handler = logging.FileHandler(out_dir / "eval.log", encoding="utf-8")
    file_handler.setLevel(logging.DEBUG if debug else logging.INFO)
    file_handler.setFormatter(fmt)

    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setLevel(logging.DEBUG if debug else _LOG_LEVELS[console_level.upper()])
    stream_handler.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)

    third_party_level = logging.DEBUG if debug else logging.WARNING
    for logger_name in _NOISY_THIRD_PARTY_LOGGERS:
        logging.getLogger(logger_name).setLevel(third_party_level)

    for ns_logger in ("services.knowledge", "bizcare.uc02", "evals"):
        logging.getLogger(ns_logger).setLevel(logging.DEBUG if debug else logging.INFO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.run")
    ap.add_argument("--all", action="store_true", help="chạy mọi suite")
    ap.add_argument("--uc", action="append", choices=SUITES, help="chạy riêng suite (lặp được)")
    ap.add_argument("--offline", action="store_true", help="bỏ qua phần cần LLM; chặn/chưa đo không làm lệnh thất bại")
    ap.add_argument("--tag", default="run", help="nhãn kết quả, vd baseline")
    ap.add_argument("--only", help="chỉ chạy case có id chứa chuỗi này")
    ap.add_argument("--out", type=Path, help="thư mục ghi kết quả")
    ap.add_argument(
        "--log-level", default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="mức log ra stderr"
    )
    ap.add_argument("--debug", action="store_true", help="bật log DEBUG cho cả file và stderr")
    ap.add_argument("--check", action="store_true", help="chỉ kiểm tra dataset (số lượng, schema, sự thật) rồi thoát")
    ap.add_argument("--freeze", action="store_true", help="đóng băng dataset (cần --reason)")
    ap.add_argument("--reason", default="")
    ap.add_argument("--force", action="store_true", help="đóng băng dù chưa đạt (không khuyến khích)")
    ap.add_argument(
        "--coalesce",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="bật/tắt gộp chunk cùng tài liệu ở UC-02 (mặc định: theo EVAL_UC02_COALESCE hoặc bật)",
    )
    ap.add_argument(
        "--max-chunks-per-doc",
        type=int,
        default=None,
        help=(
            "số chunk tối đa mỗi tài liệu khi gộp ở UC-02 (C >= 1, mặc định: theo EVAL_UC02_MAX_CHUNKS_PER_DOC hoặc 3)"
        ),
    )
    a = ap.parse_args(argv)

    if a.freeze:
        if not a.reason:
            ap.error("--freeze cần --reason")
        data = freeze(a.reason, force=a.force)
        print(f"Đã đóng băng: sha256 {data['combined_sha256'][:16]} — {data['counts']}")
        return 0

    dataset_checks, problems = dataset_report()
    for p in problems:
        print("DATASET:", p, file=sys.stderr)
    drift = verify()
    for line in drift:
        print("DRIFT:", line, file=sys.stderr)
    if a.check:
        for c in dataset_checks:
            print(f"[{c.mark()}] {c.name}: {c.value} (ngưỡng {c.target})")
        ok = not problems and not drift and all(c.passed is not False for c in dataset_checks)
        return 0 if ok else 1

    if not (a.all or a.uc):
        ap.error("chọn --all hoặc --uc")
    names = SUITES if a.all else a.uc
    drift = verify()
    if drift:
        print("CẢNH BÁO dataset khác bản đóng băng:", *drift, sep="\n  ", file=sys.stderr)

    if a.max_chunks_per_doc is not None and a.max_chunks_per_doc < 1:
        raise ValueError(f"max_chunks_per_doc must be >= 1, got {a.max_chunks_per_doc!r}")

    from evals.harness.suites.base import Ctx

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = a.out or config.RESULTS_DIR / a.tag / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    _configure_logging(out_dir, console_level=a.log_level, debug=a.debug)

    session_id = (os.getenv("EVAL_SESSION_ID") or "").strip() or f"eval-{stamp}-{uuid.uuid4().hex[:6]}"
    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    logging.getLogger("evals.run").info(
        "Starting eval run tag=%s suites=%s session_id=%s out_dir=%s",
        a.tag,
        ",".join(names),
        session_id,
        out_dir,
    )

    with tempfile.TemporaryDirectory(prefix="evalrun_") as tmp:
        ctx = Ctx(
            offline=a.offline,
            only=a.only,
            tmp_root=Path(tmp),
            coalesce=a.coalesce,
            max_chunks_per_doc=a.max_chunks_per_doc,
            session_id=session_id,
        )
        results: list[SuiteResult] = []
        for name in names:
            ctx.meter.reset()
            print(f"== {name} ...", flush=True)
            try:
                results.append(importlib.import_module(f"evals.harness.suites.{name}").run(ctx))
            except Exception as exc:  # noqa: BLE001  một suite lỗi không làm mất kết quả các suite khác
                r = SuiteResult(name, name, notes=[traceback.format_exc()[-1500:]])
                r.checks.append(Check("Suite chạy không lỗi", "không ngoại lệ", f"{type(exc).__name__}: {exc}", False))
                results.append(r.finalize())
            print(f"   -> {results[-1].status}", flush=True)

    mode = "offline" if a.offline else ("llm" if ctx.model else "no-llm")
    meta = run_metadata(a.tag, mode, ctx.model_name, names, started_at=started_at, session_id=session_id)
    out = write_report(meta, results, dataset_checks, out_dir)
    print(f"\nKết quả: {out}/summary.md")
    bad = [r for r in results if r.status == "failed" or any(c.passed is False for c in r.checks)]
    if not a.offline:
        bad += [r for r in results if r.status in ("blocked", "partial") and r not in bad]
    if any(c.passed is False for c in dataset_checks):
        print("Dataset chưa đạt số lượng tối thiểu.", file=sys.stderr)
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
