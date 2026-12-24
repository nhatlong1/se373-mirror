"""Export structured results (de_tai_03 §6.1) + the per-UC metrics table (BizCare §7)."""

from __future__ import annotations

import json
import platform
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.harness import config
from evals.harness.freeze import load_freeze, verify
from evals.harness.results import Check, SuiteResult


def run_metadata(
    tag: str,
    mode: str,
    model: str | None,
    suites: list[str],
    *,
    started_at: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    freeze = load_freeze()
    finished_dt = datetime.now().astimezone()
    finished_at = finished_dt.isoformat(timespec="seconds")
    if started_at:
        try:
            started_dt = datetime.fromisoformat(started_at)
            duration_s = max(0.0, round((finished_dt - started_dt).total_seconds(), 2))
        except ValueError:
            duration_s = 0.0
    else:
        started_at = finished_at
        duration_s = 0.0
    return {
        "tag": tag,
        "mode": mode,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_s": duration_s,
        "session_id": session_id,
        "model": model,
        "suites": suites,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "dataset_freeze_version": (freeze or {}).get("freeze_version", "v1"),
        "dataset_schema_version": (freeze or {}).get("schema_version", "1.0"),
        "dataset_combined_sha256": (freeze or {}).get("combined_sha256"),
        "dataset_frozen_at": (freeze or {}).get("frozen_at"),
        "dataset_drift": verify(),
    }


def _cell(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, dict | list):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def render_markdown(meta: dict[str, Any], results: list[SuiteResult], dataset_checks: list[Check]) -> str:
    out = [f"# Kết quả eval — {meta['tag']}", ""]
    model_name = meta["model"] or "không dùng LLM"
    dataset_sha = (meta["dataset_combined_sha256"] or "chưa đóng băng")[:16]
    frozen_at = meta["dataset_frozen_at"] or "—"
    freeze_version = meta.get("dataset_freeze_version") or config.DATASET_FREEZE_VERSION
    schema_version = meta.get("dataset_schema_version") or config.DATASET_SCHEMA_VERSION
    out += [
        f"- Chạy lúc: {meta['started_at']}  |  chế độ: `{meta['mode']}`  |  model: `{model_name}`",
        f"- Dataset: `{freeze_version}` (schema `{schema_version}`), sha256 `{dataset_sha}`, đóng băng lúc {frozen_at}",
    ]
    if freeze_version != "v1":
        out += [
            f"- ℹ Mốc đóng băng `{freeze_version}` (v1 → {freeze_version}): bộ dữ liệu đã bổ sung workspace "
            "`an-nhien-clinic` và các kịch bản hồi quy PR #124–#131 — không so sánh trực tiếp điểm "
            f"`{freeze_version}` với số liệu baseline `v1`."
        ]
    if meta["dataset_drift"]:
        out += ["- ⚠ Dataset sai khác bản đóng băng: " + "; ".join(meta["dataset_drift"])]
    out += [
        "",
        "## Tóm tắt theo suite",
        "",
        "| Suite | Trạng thái | Đạt | Không đạt | Chưa đo |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        passed_n = sum(c.passed is True for c in r.checks)
        failed_n = sum(c.passed is False for c in r.checks)
        skipped_n = sum(c.passed is None for c in r.checks)
        out.append(f"| {r.uc} — {r.title} | **{r.status}** | {passed_n} | {failed_n} | {skipped_n} |")
    out += ["", "## Chỉ số theo từng use case", ""]
    for r in results:
        out += [f"### {r.uc} — {r.title}  (`{r.status}`)", ""]
        if r.metrics:
            inline_keys = ("coalesce", "max_chunks_per_doc")
            inline_items = [(k, r.metrics[k]) for k in inline_keys if k in r.metrics]
            if inline_items:
                metrics_str = ", ".join(f"`{k}={_cell(v)}`" for k, v in inline_items)
                out += [f"- Cấu hình / chỉ số: {metrics_str}", ""]
        if r.blocked_reason:
            out += [f"> **Chưa đo đầy đủ:** {r.blocked_reason}", ""]
        out += ["| Tiêu chí | Ngưỡng | Giá trị | Kết quả | Ghi chú |", "|---|---|---|---|---|"]
        for c in r.checks:
            out.append(f"| {c.name} | {c.target} | {_cell(c.value)} | {c.mark()} | {c.detail} |")
        if r.metrics and r.metrics.get("cases_total"):
            m = r.metrics
            out += [
                "",
                f"Tổng hợp theo ca: {m['cases_passed']}/{m['cases_total']} đạt "
                f"(tỷ lệ {_cell(m.get('case_pass_rate'))}), "
                f"cần rà soát (`needs_review`): {m.get('needs_review_count', 0)}.",
            ]
            if m.get("ev_breakdown"):
                out += ["", "| Nhóm EV | Đạt | Không đạt | Chưa đo |", "|---|---|---|---|"]
                for ev, counts in m["ev_breakdown"].items():
                    p = counts.get("passed", 0)
                    f = counts.get("failed", 0)
                    nm = counts.get("not_measured", 0)
                    out.append(f"| {ev} | {p} | {f} | {nm} |")
            if m.get("failure_reasons"):
                out += ["", "| Nguyên nhân lỗi | Số ca |", "|---|---|"]
                for reason_key, count in m["failure_reasons"].items():
                    out.append(f"| {reason_key} | {count} |")
        if r.usage and r.usage.get("turns"):
            u = r.usage
            max_part = f", tối đa {_cell(u.get('latency_s_max'))}s" if u.get("latency_s_max") is not None else ""
            out += [
                "",
                f"Token/chi phí/độ trễ ({u['turns']} lượt, {u['llm_calls']} lần gọi LLM): "
                f"token TB {_cell(u['tokens_avg'])} (p95 {_cell(u['tokens_p95'])}), "
                f"chi phí TB ${_cell(u['cost_usd_avg'])} (p95 ${_cell(u['cost_usd_p95'])}), "
                f"độ trễ TB {_cell(u['latency_s_avg'])}s (p95 {_cell(u['latency_s_p95'])}s{max_part}).",
            ]
            slowest = u.get("slowest_turns") or []
            if slowest:
                top_str = ", ".join(f"{s['case_id']} ({s['latency_s']}s)" for s in slowest[:3])
                out.append(f"Lượt chậm nhất: {top_str}.")
        for note in r.notes:
            out.append(f"\n- {note}")
        out.append("")
    out += ["## Kiểm tra dataset", "", "| Tiêu chí | Ngưỡng | Giá trị | Kết quả |", "|---|---|---|---|"]
    for c in dataset_checks:
        out.append(f"| {c.name} | {c.target} | {_cell(c.value)} | {c.mark()} |")
    return "\n".join(out) + "\n"


def write_report(
    meta: dict[str, Any], results: list[SuiteResult], dataset_checks: list[Check], out_dir: Path | None = None
) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = out_dir or config.RESULTS_DIR / meta["tag"] / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": meta,
        "suites": [r.to_dict() for r in results],
        "dataset_checks": [c.__dict__ | {"result": c.mark()} for c in dataset_checks],
    }
    (out_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out_dir / "summary.md").write_text(render_markdown(meta, results, dataset_checks), encoding="utf-8")
    for r in results:  # từng case ra JSONL riêng để diff giữa baseline và after
        with (out_dir / f"{r.uc}_cases.jsonl").open("w", encoding="utf-8") as fh:
            for case in r.cases:
                fh.write(json.dumps(case, ensure_ascii=False, default=str) + "\n")
    return out_dir
