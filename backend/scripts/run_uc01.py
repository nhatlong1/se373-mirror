"""
Run UC-01 interactively. From backend/, execute:

python scripts/run_uc01.py [workspace_id]

The workspace_id is obtained from the command-line argument or the UC01_WORKSPACE environment variable (there is no default workspace tied to any specific business).

The business API endpoint is read from WORKSPACE_API_URLS, following the same configuration approach as UC-03.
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
