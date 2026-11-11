"""Centralized SQLite database schemas and table definitions for BizCare.

Houses table definitions, constraints, and index statements in a central location (BizCare §3.7.a).
"""

from __future__ import annotations

# -----------------------------------------------------------------------------
# Customer Profiles Table Schema (BizCare §3.7.a, de_tai_03 §UC-06)
# -----------------------------------------------------------------------------

CUSTOMER_PROFILES_TABLE = "customer_profiles"

CUSTOMER_PROFILES_SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_profiles (
    workspace_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    data_json TEXT NOT NULL,
    last_interaction_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, customer_id)
);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_expires ON customer_profiles(expires_at);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_lookup ON customer_profiles(workspace_id, customer_id);
"""

# Alias for backward compatibility with callers expecting SCHEMA
SCHEMA = CUSTOMER_PROFILES_SCHEMA
