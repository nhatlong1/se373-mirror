"""Interactive local runner for UC-01. Run: python run_uc01.py"""

import json

from dotenv import load_dotenv

from agents.uc01_intent_extraction.workflow import UC01Workflow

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
