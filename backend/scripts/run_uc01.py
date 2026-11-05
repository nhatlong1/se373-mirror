"""Chạy UC-01 tương tác. Từ backend/: python scripts/run_uc01.py [workspace_id]

workspace_id lấy từ tham số hoặc biến UC01_WORKSPACE (không có mặc định theo một tiệm nào);
địa chỉ API của tiệm đọc từ WORKSPACE_API_URLS như UC-03.
"""

import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR / "src"))

from dotenv import load_dotenv  # noqa: E402

from agents.uc01_intent_extraction.workflow import UC01Workflow  # noqa: E402

if __name__ == "__main__":
    load_dotenv()
    workspace = (
        sys.argv[1] if len(sys.argv) > 1 else os.getenv("UC01_WORKSPACE", "")
    ).strip()
    if not workspace:
        raise SystemExit("Thiếu workspace: python scripts/run_uc01.py <workspace_id>")
    message = input("Tin nhắn khách hàng: ").strip()
    if not message:
        raise SystemExit("Vui lòng nhập tin nhắn.")
    result = UC01Workflow().invoke(message, workspace)
    print("\n=== RESPONSE ===")
    print(result.get("response", ""))
    print("\n=== INTENT RESULT ===")
    print(json.dumps(result.get("result"), ensure_ascii=False, indent=2))
    print("\n=== TRACE ===")
    print(json.dumps(result.get("trace", []), ensure_ascii=False, indent=2))
