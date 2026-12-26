"""Unit tests for UC-06 Long-term Customer Memory.

Covers Customer Profiles, Allowlist, Retention, and Multi-tenant Isolation.
"""

from __future__ import annotations

import datetime
import json

from memory.customer_profile import (
    DEFAULT_PROFILE_RETENTION_DAYS,
    CustomerProfile,
    CustomerProfileStore,
    get_workspace_profile_retention_days,
)
from security.hook import pseudonymize_audit_customer_id


def test_customer_profile_allowlist_filtering():
    """Verify customer profile only retains non-sensitive fields from the explicit allowlist (BizCare §3.7.a)."""
    raw_attributes = {
        "shoe_size": 42,
        "treatment_plan": "Laser trị mụn 5 buổi",
        "preferred_branch": "Chi nhánh Quận 1",
        "cccd": "079201012345",  # Forbidden sensitive PII
        "card_number": "9704151234567890",  # Forbidden sensitive PII
        "password": "SecretPassword123!",  # Forbidden sensitive PII  # pragma: allowlist secret
        "random_non_allowlisted_junk": "some_value",
    }

    profile = CustomerProfile(
        workspace_id="bloom-spa",
        customer_id="0988776655",
        full_name="Trần Thị Mai",
        salutation="chị",
        preferred_services=["Chăm sóc da chuyên sâu", "Massage thảo dược"],
        ticket_history=["TCK-SPA-4492"],
        attributes=raw_attributes,
    )

    clean_dict = profile.filter_to_allowlist()

    # Allowed fields are retained
    assert clean_dict["full_name"] == "Trần Thị Mai"
    assert clean_dict["salutation"] == "chị"
    assert "Chăm sóc da chuyên sâu" in clean_dict["preferred_services"]
    assert "TCK-SPA-4492" in clean_dict["ticket_history"]
    assert clean_dict["attributes"]["shoe_size"] == 42
    assert clean_dict["attributes"]["treatment_plan"] == "Laser trị mụn 5 buổi"
    assert clean_dict["attributes"]["preferred_branch"] == "Chi nhánh Quận 1"

    # Forbidden sensitive fields are completely stripped
    assert "cccd" not in clean_dict["attributes"]
    assert "card_number" not in clean_dict["attributes"]
    assert "password" not in clean_dict["attributes"]
    assert "random_non_allowlisted_junk" not in clean_dict["attributes"]


def test_customer_profile_multi_tenant_isolation(tmp_path):
    """Verify that same phone number across two workspaces yields two isolated profiles
    (BizCare §3.7.a, §6, EV-MEMORY-07).
    """
    store = CustomerProfileStore(tmp_path / "profiles.db")
    phone = "0901234567"

    profile_florist = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id=phone,
        full_name="Nguyễn Văn An",
        salutation="anh",
        preferred_services=["Hoa lan hồ điệp", "Giao hoa định kỳ"],
        attributes={"preferred_florist": "Thợ cắm hoa Lan"},
    )

    profile_fitness = CustomerProfile(
        workspace_id="iron-viet-fitness",
        customer_id=phone,
        full_name="Nguyễn Văn An",
        salutation="anh",
        preferred_services=["Gói tập PT VIP", "Boxing"],
        attributes={"shoe_size": 43},
    )

    store.save_profile(profile_florist)
    store.save_profile(profile_fitness)

    loaded_florist = store.get_profile("moc-mien-florist", phone)
    loaded_fitness = store.get_profile("iron-viet-fitness", phone)

    assert loaded_florist is not None
    assert loaded_fitness is not None

    # Isolation check: florist profile only has florist services, fitness has fitness services
    assert loaded_florist.preferred_services == ["Hoa lan hồ điệp", "Giao hoa định kỳ"]
    assert "Boxing" not in loaded_florist.preferred_services
    assert loaded_florist.attributes.get("preferred_florist") == "Thợ cắm hoa Lan"
    assert "shoe_size" not in loaded_florist.attributes

    assert loaded_fitness.preferred_services == ["Gói tập PT VIP", "Boxing"]
    assert "Hoa lan hồ điệp" not in loaded_fitness.preferred_services
    assert loaded_fitness.attributes.get("shoe_size") == 43
    assert "preferred_florist" not in loaded_fitness.attributes

    # Deleting in florist does NOT delete in fitness
    store.delete_profile("moc-mien-florist", phone)
    assert store.get_profile("moc-mien-florist", phone) is None
    assert store.get_profile("iron-viet-fitness", phone) is not None

    store.close()


def test_customer_profile_30_day_retention_and_expiration(tmp_path):
    """Verify profile automatically expires and purges after 30 days of inactivity (BizCare §3.7.a, EV-MEMORY-08)."""
    store = CustomerProfileStore(tmp_path / "profiles.db")
    customer_id = "0912345678"
    base_time = datetime.datetime(2026, 1, 1, 12, 0, 0, tzinfo=datetime.UTC)

    profile = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id=customer_id,
        full_name="Lê Hoàng",
        last_interaction_at=base_time.isoformat(),
        retention_days=30,
    )
    store.save_profile(profile)

    # 1. Day 10 (within 30 days) -> Profile is active and returned
    active_now = base_time + datetime.timedelta(days=10)
    p_active = store.get_profile("moc-mien-florist", customer_id, now=active_now)
    assert p_active is not None
    assert p_active.full_name == "Lê Hoàng"

    # 2. Day 31 (exceeded 30 days) -> Profile has expired, get_profile purges it and returns None
    expired_now = base_time + datetime.timedelta(days=31)
    p_expired = store.get_profile("moc-mien-florist", customer_id, now=expired_now)
    assert p_expired is None

    # Verify database no longer contains the row
    raw_check = store.get_profile("moc-mien-florist", customer_id, check_retention=False)
    assert raw_check is None

    store.close()


def test_customer_profile_cleanup_expired_profiles(tmp_path):
    """Verify cleanup_expired_profiles cleans all expired rows and logs audit records (EV-MEMORY-08)."""
    store = CustomerProfileStore(tmp_path / "profiles.db")
    base_time = datetime.datetime(2026, 3, 1, 0, 0, 0, tzinfo=datetime.UTC)

    # Cust 1: last interaction 40 days ago (expired)
    store.save_profile(
        CustomerProfile(
            workspace_id="ws1",
            customer_id="cust1",
            full_name="User 1",
            last_interaction_at=(base_time - datetime.timedelta(days=40)).isoformat(),
            retention_days=30,
        )
    )
    # Cust 2: last interaction 5 days ago (active)
    store.save_profile(
        CustomerProfile(
            workspace_id="ws1",
            customer_id="cust2",
            full_name="User 2",
            last_interaction_at=(base_time - datetime.timedelta(days=5)).isoformat(),
            retention_days=30,
        )
    )

    purged = store.cleanup_expired_profiles(now=base_time)
    assert "ws1:cust1" in purged
    assert "ws1:cust2" not in purged

    assert store.get_profile("ws1", "cust1", now=base_time) is None
    assert store.get_profile("ws1", "cust2", now=base_time) is not None

    store.close()


def test_customer_profile_delete_request_and_audit_log(tmp_path, monkeypatch):
    """Verify customer request for profile deletion purges data and writes audit log (BizCare §3.7.a, EV-MEMORY-06)."""
    audit_dir = tmp_path / "audit"
    monkeypatch.setenv("AUDIT_DIR", str(audit_dir))

    store = CustomerProfileStore(tmp_path / "profiles.db")
    ws = "moc-mien-florist"
    cid = "0933445566"

    store.save_profile(
        CustomerProfile(
            workspace_id=ws,
            customer_id=cid,
            full_name="Phạm Băng Băng",
            preferred_services=["Hoa hướng dương"],
        )
    )

    # Profile exists
    assert store.get_profile(ws, cid) is not None

    # Customer requests erasure
    deleted = store.delete_profile(ws, cid, reason="customer_request", operator="customer")
    assert deleted is True
    assert store.get_profile(ws, cid) is None

    # Audit log check: data/audit/{workspace}_profile_audit.jsonl
    audit_file = audit_dir / f"{ws}_profile_audit.jsonl"
    assert audit_file.exists()
    raw_audit_text = audit_file.read_text(encoding="utf-8")
    assert cid not in raw_audit_text
    lines = [json.loads(line) for line in raw_audit_text.strip().split("\n")]
    save_records = [r for r in lines if r["event_type"] == "PROFILE_SAVED"]
    del_records = [r for r in lines if r["event_type"] == "PROFILE_DELETED_BY_REQUEST"]
    assert len(del_records) >= 1
    expected_pseudo = pseudonymize_audit_customer_id(cid, workspace_id=ws)
    assert del_records[-1]["customer_id"] == expected_pseudo
    assert save_records[-1]["customer_id"] == expected_pseudo
    assert del_records[-1]["reason"] == "customer_request"

    store.close()


def test_workspace_profile_retention_days_configuration(monkeypatch, tmp_path):
    """Verify Contradiction D resolution: default 30 days, configurable per workspace up to 90 days."""
    # 1. Default fallback
    monkeypatch.delenv("CUSTOMER_PROFILE_RETENTION_DAYS", raising=False)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    assert get_workspace_profile_retention_days("any-ws") == DEFAULT_PROFILE_RETENTION_DAYS
    assert DEFAULT_PROFILE_RETENTION_DAYS == 30

    # 2. Workspace-specific override in agent.yaml (e.g. 90 days for fitness as in de_tai_03 UC-06)
    monkeypatch.setenv("CUSTOMER_PROFILE_RETENTION_DAYS", "45")
    (tmp_path / "iron-viet-fitness").mkdir()
    (tmp_path / "iron-viet-fitness" / "agent.yaml").write_text("profile_retention_days: 90\n", encoding="utf-8")
    assert get_workspace_profile_retention_days("iron-viet-fitness") == 90
    assert get_workspace_profile_retention_days("moc-mien-florist") == 45


def test_save_profile_resolves_workspace_retention_days_when_unset(monkeypatch, tmp_path):
    """CustomerProfile constructed without retention_days must use workspace profile_retention_days on save."""
    monkeypatch.delenv("CUSTOMER_PROFILE_RETENTION_DAYS", raising=False)
    ws_dir = tmp_path / "workspaces"
    (ws_dir / "short-ws").mkdir(parents=True)
    (ws_dir / "short-ws" / "agent.yaml").write_text("profile_retention_days: 7\n", encoding="utf-8")
    (ws_dir / "long-ws").mkdir(parents=True)
    (ws_dir / "long-ws" / "agent.yaml").write_text("profile_retention_days: 90\n", encoding="utf-8")
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(ws_dir))

    store = CustomerProfileStore(tmp_path / "profiles.db")
    base_time = datetime.datetime(2026, 4, 1, 0, 0, 0, tzinfo=datetime.UTC)

    # 1. Workspace with 7-day retention
    p_short = CustomerProfile(
        workspace_id="short-ws",
        customer_id="0900000001",
        full_name="Khách 7 ngày",
        last_interaction_at=base_time.isoformat(),
    )
    assert p_short.retention_days is None
    saved_short = store.save_profile(p_short)
    assert saved_short.retention_days == 7
    assert saved_short.calculate_expires_at() == base_time + datetime.timedelta(days=7)

    # 2. Workspace with 90-day retention
    p_long = CustomerProfile(
        workspace_id="long-ws",
        customer_id="0900000002",
        full_name="Khách 90 ngày",
        last_interaction_at=base_time.isoformat(),
    )
    saved_long = store.save_profile(p_long)
    assert saved_long.retention_days == 90
    assert saved_long.calculate_expires_at() == base_time + datetime.timedelta(days=90)

    # 3. Unconfigured workspace falls back to 30 days
    p_default = CustomerProfile(
        workspace_id="default-ws",
        customer_id="0900000003",
        full_name="Khách mặc định",
        last_interaction_at=base_time.isoformat(),
    )
    saved_default = store.save_profile(p_default)
    assert saved_default.retention_days == DEFAULT_PROFILE_RETENTION_DAYS

    # 4. Explicit override on CustomerProfile still takes precedence over workspace config
    p_override = CustomerProfile(
        workspace_id="short-ws",
        customer_id="0900000004",
        full_name="Khách override",
        last_interaction_at=base_time.isoformat(),
        retention_days=14,
    )
    saved_override = store.save_profile(p_override)
    assert saved_override.retention_days == 14

    store.close()


def test_concurrent_readers_do_not_stall_during_writer_retry_backoff(tmp_path):
    """Four concurrent get_profile readers must complete promptly while a writer sleeps in a 0.2s retry backoff."""
    import sqlite3
    import threading
    import time

    entered_sleep = threading.Event()
    store = CustomerProfileStore(tmp_path / "profiles.db", max_retries=1, backoff_seconds=0.2)
    store.save_profile(
        CustomerProfile(
            workspace_id="ws-conc",
            customer_id="0901234567",
            full_name="Khách Concurrent",
        )
    )

    real_sleep = store._sleep

    def spy_sleep(seconds: float) -> None:
        entered_sleep.set()
        real_sleep(seconds)

    store._sleep = spy_sleep

    writer_attempts = 0
    writer_errors: list[Exception] = []

    def writer() -> None:
        nonlocal writer_attempts

        def op(_conn: sqlite3.Connection) -> None:
            nonlocal writer_attempts
            writer_attempts += 1
            if writer_attempts == 1:
                raise sqlite3.OperationalError("database is locked")

        try:
            store._execute_with_retry(op)
        except Exception as exc:  # noqa: BLE001
            writer_errors.append(exc)

    writer_thread = threading.Thread(target=writer)
    writer_thread.start()
    assert entered_sleep.wait(timeout=2.0), "Writer did not enter retry backoff"

    reader_latencies: list[float] = []
    reader_profiles: list[CustomerProfile | None] = []
    lat_lock = threading.Lock()

    def reader() -> None:
        started = time.perf_counter()
        prof = store.get_profile("ws-conc", "0901234567")
        elapsed = time.perf_counter() - started
        with lat_lock:
            reader_latencies.append(elapsed)
            reader_profiles.append(prof)

    readers = [threading.Thread(target=reader) for _ in range(4)]
    for t in readers:
        t.start()
    for t in readers:
        t.join(timeout=2.0)
    writer_thread.join(timeout=2.0)

    assert not writer_errors
    assert writer_attempts == 2
    assert len(reader_profiles) == 4
    assert all(p is not None and p.full_name == "Khách Concurrent" for p in reader_profiles)
    # Readers must not wait behind the 0.2s writer retry sleep
    assert max(reader_latencies) < 0.1, f"Readers stalled behind writer backoff: {reader_latencies}"

    store.close()


def test_retry_backoff_and_unavailable_error(tmp_path):
    """Verify exact retry count, exponential backoff delays, sleep_fn injection, and error semantics."""
    import sqlite3

    import pytest

    from memory.customer_profile import CustomerProfileStoreUnavailable

    sleeps: list[float] = []
    store = CustomerProfileStore(
        tmp_path / "retry.db",
        max_retries=2,
        backoff_seconds=0.2,
        sleep_fn=sleeps.append,
    )

    attempts = 0

    def always_locked(_conn: sqlite3.Connection) -> None:
        nonlocal attempts
        attempts += 1
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(CustomerProfileStoreUnavailable):
        store._execute_with_retry(always_locked)

    assert attempts == 3
    assert sleeps == [0.2, 0.4]

    # Non-lock OperationalError must not retry
    sleeps.clear()
    non_lock_attempts = 0

    def syntax_error(_conn: sqlite3.Connection) -> None:
        nonlocal non_lock_attempts
        non_lock_attempts += 1
        raise sqlite3.OperationalError("no such table: missing_tbl")

    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        store._execute_with_retry(syntax_error)

    assert non_lock_attempts == 1
    assert sleeps == []

    store.close()


def test_close_releases_all_thread_local_connections(tmp_path):
    """Connections opened across multiple worker threads must be tracked and closed cleanly from the main thread."""
    import sqlite3
    import threading

    import pytest

    store = CustomerProfileStore(tmp_path / "pooled.db")
    store.save_profile(CustomerProfile(workspace_id="ws1", customer_id="0909000001", full_name="Pool User"))

    opened_conns: list[sqlite3.Connection] = []
    conn_lock = threading.Lock()

    def worker() -> None:
        assert store.get_profile("ws1", "0909000001") is not None
        conn = store._get_connection()
        with conn_lock:
            opened_conns.append(conn)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert len(opened_conns) == 4
    assert len(store._connections) >= 4

    store.close()
    assert len(store._connections) == 0

    for conn in opened_conns:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
