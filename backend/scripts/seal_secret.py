"""Seal (Fernet-encrypt) a secret before putting it in a workspace's agent.yaml (de_tai_03 §1.5, BizCare §6).

    python backend/scripts/seal_secret.py <secret>      ->  sealed:gAAAAA...

The key is PENDING_ACTION_KEY from .env (the same key that seals pending writes, security/sealed.py); the
backend unseals the value with that key when it loads the workspace config. Never commit the plain secret.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.config import SEALED_PREFIX  # noqa: E402
from security.sealed import seal  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1]:
        print(__doc__)
        return 2
    print(SEALED_PREFIX + seal(sys.argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
