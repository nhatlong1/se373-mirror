"""Interactive local runner for UC-01. Run from backend/: python scripts/run_uc01.py"""

import json  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR / "src"))

from dotenv import load_dotenv  # noqa: E402

from agents.uc01_intent_extraction.workflow import UC01Workflow  # noqa: E402

if __name__ == "__main__":
    load_dotenv()
    message = input("Tin nhắn khách hàng: ").strip()
    if not message:
        raise SystemExit("Vui lòng nhập tin nhắn.")
    result = UC01Workflow().invoke(message)
    print("\n=== RESPONSE ===")
    print(result.get("response", ""))
    print("\n=== INTENT RESULT ===")
    print(json.dumps(result.get("result", {}), ensure_ascii=False, indent=2))
    print("\n=== TRACE ===")
    print(json.dumps(result.get("trace", []), ensure_ascii=False, indent=2))
