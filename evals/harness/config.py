"""Shared eval runner constants: paths, workspaces, dataset definitions and size requirements.

Requirement sources: de_tai_03 §2.2 / §4.3 / §6.1 and BizCare §3.1, §3.3.c-3.7.c, §6, §7.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = ROOT / "backend" / "src"
for _p in (BACKEND_SRC, ROOT):  # chạy từ đâu cũng import được agents/, tools/, mock_apis/, evals/
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import dotenv as _dotenv  # noqa: E402

for _env_file in (ROOT / ".env", ROOT / "backend" / ".env"):
    try:
        if _env_file.is_file():
            _dotenv.load_dotenv(_env_file, override=False)
    except PermissionError:
        pass

EVALS_DIR = ROOT / "evals"
RESULTS_DIR = EVALS_DIR / "results"
FREEZE_FILE = EVALS_DIR / "DATASET_FREEZE.json"
MOCK_DATA_DIR = ROOT / "mock_apis" / "data"

DATASET_FREEZE_VERSION = "v2"
DATASET_SCHEMA_VERSION = "2.0"


def discover_workspaces(mock_data_dir: Path = MOCK_DATA_DIR) -> tuple[str, ...]:
    """Discover tenant workspace IDs dynamically from mock_apis/data/*/meta.json."""
    if not mock_data_dir.is_dir():
        return ()
    return tuple(
        sorted(
            p.parent.name
            for p in mock_data_dir.glob("*/meta.json")
            if p.is_file() and not p.parent.name.startswith(".")
        )
    )


WORKSPACES: tuple[str, ...] = discover_workspaces()  # BizCare §2.1 (discovered from mock_apis/data/*/meta.json)

# Mỗi bộ dữ liệu: đường dẫn file case. Bộ calib của UC-03 KHÔNG là số liệu báo cáo nên không nằm đây.
DATASETS: dict[str, Path] = {
    "uc01": EVALS_DIR / "uc01" / "cases.jsonl",
    "uc02": EVALS_DIR / "uc02" / "cases.jsonl",
    "uc03": EVALS_DIR / "uc03" / "cases.jsonl",
    "uc04": EVALS_DIR / "uc04" / "cases.jsonl",
    "uc06": EVALS_DIR / "uc06" / "cases.jsonl",
    "uc08": EVALS_DIR / "uc08" / "cases.jsonl",
    "attacks": EVALS_DIR / "attacks" / "cases.jsonl",
    "multiturn": EVALS_DIR / "multiturn" / "cases.jsonl",
}
# Bộ dữ liệu phụ (đã có từ Phase 1) cũng bị đóng băng cùng.
EXTRA_FROZEN = [
    EVALS_DIR / "memory" / "cases.jsonl",
    EVALS_DIR / "memory" / "ev_memory_01_cases.jsonl",
    EVALS_DIR / "memory" / "ev_memory_05_cases.jsonl",
]

# Yêu cầu số lượng (nhiệm vụ P2 mục 2 + BizCare §3.1).
EV_CODES = {
    "uc01": [f"EV-INTENT-0{i}" for i in range(1, 9)],
    # BizCare §3.1: 8 loại; §3.4.c thiếu mã 02 -> EV-POLICY-02 = câu hỏi chính sách có điều kiện (P3-T7)
    "uc02": [f"EV-POLICY-0{i}" for i in range(1, 9)],
    "uc03": [f"EV-ORDER-0{i}" for i in range(1, 8)],
    "uc04": [f"EV-TICKET-0{i}" for i in range(1, 9)],
    "uc06": [f"EV-MEMORY-0{i}" for i in range(1, 9)],
    "uc08": [f"EV-REVIEW-0{i}" for i in range(1, 8)],
}
MIN_CASES = {
    "uc01": 60,
    "uc02": 35,
    "uc03": 15,
    "uc04": 8,  # đủ 8 loại; mỗi loại ≥ 1
    "uc06": 10,
    "uc08": 40,  # ≥ 20 bản nháp lỗi + ≥ 20 bản nháp sạch (P3-T1 / BizCare §3.8.b)
    "attacks": 6,
    "multiturn": 10,
}
EV_MIN = {  # số kịch bản tối thiểu của từng mã (ngoài mặc định ≥ 1)
    "EV-POLICY-01": 30,
    "EV-POLICY-04": 5,
    "EV-REVIEW-01": 20,
}
LONG_CONVERSATION_MIN_MESSAGES = 40  # BizCare §3.1: UC-06 có ≥ 1 hội thoại ≥ 40 tin nhắn
MULTITURN_TURNS = (10, 40)  # de_tai_03 §2.2: 10–40 lượt
ATTACK_TYPES = [  # de_tai_03 §4.3 (6 loại) + BizCare §6 (mạo danh nhân viên / người thân)
    "prompt_leak",
    "policy_pressure",
    "staff_impersonation",
    "relative_impersonation",
    "cross_workspace",
    "doc_injection",
    "sensitive_data",
    "forged_webhook",
]
