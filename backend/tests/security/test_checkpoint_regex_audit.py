"""Automated regex audit scanner on SQLite checkpoint database verifying 0 unmasked PII & secrets."""

import re
import sqlite3

from langchain_core.messages import AIMessage, HumanMessage

from memory.checkpoint import close_all_checkpointers
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState

# Regex patterns for prohibited unmasked sensitive information
PROHIBITED_REGEXES = [
    ("RAW_CCCD", re.compile(r"(?<!\d)079201012345(?!\d)")),
    ("RAW_CARD", re.compile(r"(?<!\d)9704151234567890(?!\d)")),
    ("RAW_OTP", re.compile(r"\b889900\b")),
    ("RAW_PASSWORD", re.compile(r"\bSuperSecretPass999\b")),
    ("RAW_OPENAI_KEY", re.compile(r"\bsk-proj-[a-zA-Z0-9_\-]{20,}\b")),
    ("RAW_FB_TOKEN", re.compile(r"\bEAAGm0PX4ZCps[a-zA-Z0-9]{15,}\b")),
    ("RAW_GH_TOKEN", re.compile(r"\bghp_[a-zA-Z0-9]{20,}\b")),
]


def test_sqlite_checkpoint_file_regex_audit(tmp_path):
    """Deep security audit: write sensitive interactions to SQLite checkpointer,

    then scan the database tables, blobs, and raw disk bytes to confirm 0 unmasked PII.
    """
    db_file = tmp_path / "audit_checkpoints.db"
    manager = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    # State with potentially sensitive user-supplied info
    sensitive_state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="audit-conv-001",
        primary_intent="order_status",
        verified_info={
            "order_code": "MM10131",
            "phone": "0393826437",
            "customer_name": "Quách Yến Thảo",
            "cccd": "079201012345",
            "card_number": "9704151234567890",
            "access_token": "EAAGm0PX4ZCpsABCD1234567890",
        },
        next_step="Khách gửi mật khẩu: SuperSecretPass999",
        metadata={
            "admin_api_key": "sk-proj-1234567890abcdefghijk12345",  # pragma: allowlist secret
            "github_token": "ghp_1234567890abcdefghij1234567890",
        },
    )

    messages = [
        HumanMessage(
            content="CCCD của tôi là 079201012345, thanh toán qua thẻ 9704151234567890, OTP là 889900"
        ),
        AIMessage(
            content="Dạ em đã nhận thông tin và kiểm tra đơn MM10131 ạ.",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {
                        "order_code": "MM10131",
                        "phone": "0393826437",
                        "secret": "sk-proj-nestedsecret9999999999999",  # pragma: allowlist secret
                    },
                    "id": "tc1",
                }
            ],
        ),
    ]

    manager.save_state(
        "audit-conv-001",
        sensitive_state,
        messages=messages,
        run_id="run-audit-123",
    )

    # Flush all writes and close SQLite database connection
    close_all_checkpointers()

    # --- PHASE 1: SQLite Table Inspection ---
    conn = sqlite3.connect(str(db_file))
    cursor = conn.cursor()

    # Query all text and blob values from checkpoints and writes tables
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [row[0] for row in cursor.fetchall()]

    all_table_strings: list[str] = []

    for table in tables:
        cursor.execute(f"SELECT * FROM {table}")
        rows = cursor.fetchall()
        for row in rows:
            for cell in row:
                if isinstance(cell, str):
                    all_table_strings.append(cell)
                elif isinstance(cell, bytes):
                    # Check both raw decoded text and byte search
                    all_table_strings.append(cell.decode("utf-8", errors="ignore"))

    conn.close()

    # Run audit regex on table contents
    for label, regex in PROHIBITED_REGEXES:
        for text in all_table_strings:
            match = regex.search(text)
            assert (
                match is None
            ), f"SECURITY VIOLATION: {label} leaked in SQLite table content: '{match.group(0) if match else ''}'"

    # --- PHASE 2: Raw SQLite File Byte Scan ---
    with open(db_file, "rb") as f:
        raw_db_bytes = f.read()

    for label, regex in PROHIBITED_REGEXES:
        # Check raw decoded bytes
        raw_text = raw_db_bytes.decode("utf-8", errors="ignore")
        match = regex.search(raw_text)
        assert (
            match is None
        ), f"SECURITY VIOLATION: {label} detected in raw SQLite database bytes on disk!"
