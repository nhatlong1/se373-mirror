"""Regression tests for offline workspace discovery and mtime+size-cached tenant summaries.

Verifies:
- `known_workspace_names` and `_known_workspace_ids` never invoke `workspace_urls` or `load_agent_config`.
- Offline metadata (`meta.json`, `widget.json`) and policy (`policy.json`, `policy.yaml`) caches incur
  zero disk reads after warm-up across 50 workspaces when files are unchanged.
- Modifying `meta.json`, `widget.json`, or `policy.yaml` for one workspace reloads only that workspace.
- `invalidate_workspace` clears cached offline metadata and policy entries alongside `_loaded` and `_fingerprints`.
- `ReviewerAgent._check_safety` reuses cached cross-workspace profiles across all rounds of `run_review_loop`
  while preserving identical leak detection findings, spans, and diacritic-insensitive matching.
- `monkeypatch` overrides of `WORKSPACE_API_URLS` and `WORKSPACE_CONFIG_DIR` are respected immediately.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import agents.uc08_reviewer.agent as rev_agent
import agents.uc08_reviewer.prompt as rev_prompt
import core.config as cfg
import tools.workspace as tw
from agents.uc01_intent_extraction.guard import cross_workspace_mention
from agents.uc08_reviewer.agent import ReviewerAgent, _known_workspace_ids, run_review_loop
from agents.uc08_reviewer.prompt import (
    load_workspace_meta_summary_offline,
    load_workspace_policy,
)
from schemas.reply_review import ReviewContext
from tools.workspace import invalidate_workspace, known_workspace_names


def _seed_workspaces(root: Path, count: int, *, sealed_token: str) -> None:
    """Create `count` workspace directories with agent.yaml, meta.json, and policy.yaml."""
    for i in range(count):
        ws = f"tenant-{i:02d}"
        ws_dir = root / ws
        ws_dir.mkdir(parents=True, exist_ok=True)
        (ws_dir / "agent.yaml").write_text(
            f"business_api_url: http://127.0.0.1:{9000 + i}\nbusiness_api_token: {sealed_token}\n",
            encoding="utf-8",
        )
        (ws_dir / "meta.json").write_text(
            json.dumps(
                {
                    "workspace_id": ws,
                    "name": f"Cửa Hàng Tenant {i:02d}",
                    "industry": "retail",
                    "locations": [
                        {
                            "id": f"loc-{i}",
                            "name": "CN1",
                            "address": f"{100 + i} Đường Lê Lợi, Quận 1",
                        }
                    ],
                    "order": {"label": "đơn hàng", "code_example": f"TN{i:02d}1001"},
                    "booking": None,
                    "stock": None,
                    "request_types": ["refund"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (ws_dir / "policy.yaml").write_text(
            f"order_code_prefix: TNP{i:02d}\n"
            "compensation_and_discounts:\n"
            "  agent_cannot_promise_refund_or_discount: true\n",
            encoding="utf-8",
        )


def _setup_env(monkeypatch, root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PENDING_ACTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(root))
    monkeypatch.delenv("WORKSPACE_API_URLS", raising=False)
    tw._loaded.clear()
    tw._fingerprints.clear()
    tw._local_meta_cache.clear()
    tw._minimal_meta_cache.clear()
    rev_prompt._OFFLINE_META_CACHE.clear()
    rev_prompt._POLICY_FILE_CACHE.clear()
    return cfg.seal_secret("demo-token-secret")


def _bump_mtime(path: Path, delta_ns: int = 10_000_000) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + delta_ns))


def test_discovery_never_calls_workspace_urls_or_load_agent_config(tmp_path, monkeypatch):
    """Regression test: discovery must never call `workspace_urls` or `load_agent_config`."""
    root = tmp_path / "workspaces"
    sealed_tok = _setup_env(monkeypatch, root)
    _seed_workspaces(root, 5, sealed_token=sealed_tok)

    def fail_workspace_urls():
        raise AssertionError("workspace_urls() must not be called during workspace discovery")

    def fail_load_agent_config(*args, **kwargs):
        raise AssertionError("load_agent_config() must not be called during workspace discovery")

    monkeypatch.setattr(tw, "workspace_urls", fail_workspace_urls)
    monkeypatch.setattr(tw, "load_agent_config", fail_load_agent_config)
    monkeypatch.setattr(cfg, "load_agent_config", fail_load_agent_config)

    names = known_workspace_names(exclude="tenant-00")
    assert "tenant-00" not in names
    assert len(names) == 4
    assert names["tenant-04"] == "Cửa Hàng Tenant 04"

    other_ids = _known_workspace_ids("tenant-00")
    assert other_ids == {"tenant-01", "tenant-02", "tenant-03", "tenant-04"}


def test_50_workspaces_zero_config_and_disk_reads_after_warmup(tmp_path, monkeypatch):
    """After warm-up across 50 workspaces, steady-state turns do 0 config parses and 0 metadata/policy reads."""
    sealed_tok = _setup_env(monkeypatch, tmp_path)
    _seed_workspaces(tmp_path, 50, sealed_token=sealed_tok)
    monkeypatch.setattr(rev_agent, "detect_pii", lambda text: [])

    counts = {"load_agent_config": 0, "_unseal": 0, "disk_reads": 0}
    orig_lac = cfg.load_agent_config
    orig_unseal = cfg._unseal
    orig_read_text = Path.read_text

    def wrap_lac(*args, **kwargs):
        counts["load_agent_config"] += 1
        return orig_lac(*args, **kwargs)

    def wrap_unseal(*args, **kwargs):
        counts["_unseal"] += 1
        return orig_unseal(*args, **kwargs)

    def wrap_read_text(self: Path, *args, **kwargs):
        if self.name in ("meta.json", "widget.json", "policy.json", "policy.yaml"):
            counts["disk_reads"] += 1
        return orig_read_text(self, *args, **kwargs)

    reviewer = ReviewerAgent(workspace_id="tenant-00")
    ctx = ReviewContext(
        workspace_id="tenant-00",
        session_id="bench-50",
        customer_message="Shop mở cửa mấy giờ?",
        draft="Shop mở cửa từ 8:00 đến 21:00 nhé bạn ơi, không biết nữa.",
        policy={"workspace_meta": {"workspace_id": "tenant-00", "name": "Cửa Hàng Tenant 00"}},
        brand_voice="# Xưng hô\n- Dùng `dạ`, `ạ`\n# Từ ngữ cấm\n- `không biết nữa`\n",
    )

    with (
        patch.object(cfg, "load_agent_config", side_effect=wrap_lac),
        patch.object(tw, "load_agent_config", side_effect=wrap_lac),
        patch.object(cfg, "_unseal", side_effect=wrap_unseal),
        patch.object(Path, "read_text", wrap_read_text),
    ):
        # Warm up caches
        assert cross_workspace_mention("Hỏi về Cửa Hàng Tenant 49", "tenant-00") == "Cửa Hàng Tenant 49"
        warm_trace = run_review_loop(reviewer, ctx, reviser=lambda d, r, n: d, max_rounds=2)
        assert len(warm_trace.rounds) == 3

        # Steady-state cross_workspace_mention: 0 config parses, 0 unseals, 0 disk reads
        counts.update({"load_agent_config": 0, "_unseal": 0, "disk_reads": 0})
        assert cross_workspace_mention("Hỏi về cua hang tenant 49", "tenant-00") == "Cửa Hàng Tenant 49"
        assert counts == {"load_agent_config": 0, "_unseal": 0, "disk_reads": 0}

        # Steady-state _check_safety: 0 config parses, 0 unseals, 0 disk reads
        counts.update({"load_agent_config": 0, "_unseal": 0, "disk_reads": 0})
        assert reviewer._check_safety(ctx) == []
        assert counts == {"load_agent_config": 0, "_unseal": 0, "disk_reads": 0}

        # Steady-state run_review_loop (3 rounds): 0 disk reads, other-workspace profiles loaded once
        counts.update({"load_agent_config": 0, "_unseal": 0, "disk_reads": 0})
        profile_loads = 0
        orig_load_profiles = rev_agent._load_other_workspace_profiles

        def count_profile_loads(current_ws: str):
            nonlocal profile_loads
            profile_loads += 1
            return orig_load_profiles(current_ws)

        with patch.object(rev_agent, "_load_other_workspace_profiles", side_effect=count_profile_loads):
            trace = run_review_loop(reviewer, ctx, reviser=lambda d, r, n: d, max_rounds=2)

        assert len(trace.rounds) == 3
        assert counts["disk_reads"] == 0
        assert profile_loads == 1


def test_modifying_single_workspace_files_reloads_only_that_workspace(tmp_path, monkeypatch):
    """Modifying meta.json, widget.json, or policy.yaml for one workspace reloads only that workspace."""
    sealed_tok = _setup_env(monkeypatch, tmp_path)
    _seed_workspaces(tmp_path, 10, sealed_token=sealed_tok)

    # Create one widget-only workspace (no meta.json)
    widget_ws = "tenant-widget"
    widget_dir = tmp_path / widget_ws
    widget_dir.mkdir()
    widget_file = widget_dir / "widget.json"
    widget_file.write_text(json.dumps({"brand_name": "Widget Shop Alpha"}), encoding="utf-8")

    monkeypatch.setattr(rev_agent, "detect_pii", lambda text: [])
    reviewer = ReviewerAgent(workspace_id="tenant-00")
    base_ctx = ReviewContext(
        workspace_id="tenant-00",
        session_id="reload-test",
        customer_message="Hỏi thông tin",
        draft="Dạ em xin hỗ trợ anh/chị ạ.",
        policy={"workspace_meta": {"workspace_id": "tenant-00", "name": "Cửa Hàng Tenant 00"}},
    )

    # Warm-up
    assert cross_workspace_mention("Hỏi về Widget Shop Alpha", "tenant-00") == "Widget Shop Alpha"
    assert reviewer._check_safety(base_ctx) == []

    read_paths: list[Path] = []
    orig_read_text = Path.read_text

    def track_reads(self: Path, *args, **kwargs):
        if self.name in ("meta.json", "widget.json", "policy.json", "policy.yaml"):
            read_paths.append(self.resolve())
        return orig_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", track_reads):
        # 1. Modify meta.json of tenant-05 only
        meta_05 = tmp_path / "tenant-05" / "meta.json"
        meta_05_data = json.loads(meta_05.read_text(encoding="utf-8"))
        meta_05_data["name"] = "Tiệm Mới Số 05"
        meta_05_data["locations"][0]["address"] = "999 Đường Nguyễn Huệ, Quận 1"
        meta_05.write_text(json.dumps(meta_05_data, ensure_ascii=False), encoding="utf-8")
        _bump_mtime(meta_05)
        read_paths.clear()

        assert cross_workspace_mention("Hỏi về Tiệm Mới Số 05", "tenant-00") == "Tiệm Mới Số 05"
        assert read_paths == [meta_05.resolve()]

        # 2. Modify widget.json of tenant-widget only
        widget_file.write_text(json.dumps({"brand_name": "Widget Shop Beta"}), encoding="utf-8")
        _bump_mtime(widget_file)
        read_paths.clear()

        assert cross_workspace_mention("Hỏi về Widget Shop Beta", "tenant-00") == "Widget Shop Beta"
        assert read_paths == [widget_file.resolve()]

        # 3. Modify policy.yaml of tenant-07 only
        policy_07 = tmp_path / "tenant-07" / "policy.yaml"
        policy_07.write_text("order_code_prefix: NEWP07\n", encoding="utf-8")
        _bump_mtime(policy_07)
        read_paths.clear()

        leak_ctx = base_ctx.model_copy(
            update={"draft": "Dạ mã đơn NEWP079999 và địa chỉ 999 Đường Nguyễn Huệ của Tiệm Mới Số 05 ạ."}
        )
        findings = reviewer._check_safety(leak_ctx)
        # Only tenant-07's policy.yaml was read from disk (meta_05 & widget were already reloaded above,
        # and prompt's offline meta cache reloads meta_05 / widget from workspace's in-memory cache with 0 disk reads)
        assert read_paths == [policy_07.resolve()]

        spans = {f.span for f in findings}
        assert "Tiệm Mới Số 05" in spans
        assert "999 Đường Nguyễn Huệ" in spans
        assert "NEWP079999" in spans
        assert all(f.rule == "safety" and f.severity == "critical" for f in findings)


def test_invalidate_workspace_clears_offline_meta_and_policy_caches(tmp_path, monkeypatch):
    """`invalidate_workspace` clears cached offline metadata and policy entries for only the target workspace."""
    sealed_tok = _setup_env(monkeypatch, tmp_path)
    _seed_workspaces(tmp_path, 3, sealed_token=sealed_tok)

    # Populate all caches for tenant-01 and tenant-02
    known_workspace_names(exclude="tenant-00")
    load_workspace_meta_summary_offline("tenant-01")
    load_workspace_meta_summary_offline("tenant-02")
    load_workspace_policy("tenant-01", include_meta=False)
    load_workspace_policy("tenant-02", include_meta=False)

    assert "tenant-01" in tw._local_meta_cache
    assert "tenant-02" in tw._local_meta_cache
    assert "tenant-01" in rev_prompt._OFFLINE_META_CACHE
    assert "tenant-02" in rev_prompt._OFFLINE_META_CACHE
    assert "tenant-01" in rev_prompt._POLICY_FILE_CACHE
    assert "tenant-02" in rev_prompt._POLICY_FILE_CACHE

    invalidate_workspace("tenant-01")

    assert "tenant-01" not in tw._local_meta_cache
    assert "tenant-01" not in tw._minimal_meta_cache
    assert "tenant-01" not in rev_prompt._OFFLINE_META_CACHE
    assert "tenant-01" not in rev_prompt._POLICY_FILE_CACHE

    # Unrelated workspace remains cached
    assert "tenant-02" in tw._local_meta_cache
    assert "tenant-02" in rev_prompt._OFFLINE_META_CACHE
    assert "tenant-02" in rev_prompt._POLICY_FILE_CACHE


def test_monkeypatch_workspace_config_dir_and_api_urls_respected(tmp_path, monkeypatch):
    """Switching WORKSPACE_CONFIG_DIR or WORKSPACE_API_URLS never serves stale entries from another root."""
    dir_a = tmp_path / "root-a"
    dir_b = tmp_path / "root-b"
    sealed_tok = _setup_env(monkeypatch, dir_a)
    _seed_workspaces(dir_a, 2, sealed_token=sealed_tok)
    _seed_workspaces(dir_b, 2, sealed_token=sealed_tok)

    # Give dir_b/tenant-01 a distinct name and policy prefix
    meta_b = dir_b / "tenant-01" / "meta.json"
    data_b = json.loads(meta_b.read_text(encoding="utf-8"))
    data_b["name"] = "Brand Root B"
    meta_b.write_text(json.dumps(data_b, ensure_ascii=False), encoding="utf-8")
    (dir_b / "tenant-01" / "policy.yaml").write_text("order_code_prefix: ROOTB\n", encoding="utf-8")

    # Warm from dir_a
    assert known_workspace_names(exclude="tenant-00")["tenant-01"] == "Cửa Hàng Tenant 01"
    assert load_workspace_policy("tenant-01", include_meta=False)["order_code_prefix"] == "TNP01"

    # Switch WORKSPACE_CONFIG_DIR to dir_b and add env workspace via WORKSPACE_API_URLS
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(dir_b))
    monkeypatch.setenv("WORKSPACE_API_URLS", "env-only-ws=http://127.0.0.1:9999")

    assert known_workspace_names(exclude="tenant-00")["tenant-01"] == "Brand Root B"
    assert load_workspace_meta_summary_offline("tenant-01")["name"] == "Brand Root B"
    assert load_workspace_policy("tenant-01", include_meta=False)["order_code_prefix"] == "ROOTB"
    assert "env-only-ws" in _known_workspace_ids("tenant-00")
