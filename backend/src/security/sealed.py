"""Seal (encrypt) raw data that must survive a restart but must not sit in plain text on disk.

A write awaiting confirmation needs the exact parameters the customer agreed to (phone, name...) to run after
a server restart, so storing only the masked version is not enough. The checkpoint keeps only the ciphertext;
a PII scan of the SQLite file still comes back clean (BizCare §3.7).

The key comes from the PENDING_ACTION_KEY environment variable (a Fernet key). If unset, a key file is generated
in the checkpoint folder so the demo works out of the box; real deployments should set the environment variable
so the key does not live next to the data.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from memory.config import get_checkpoint_base_dir

KEY_ENV = "PENDING_ACTION_KEY"
KEY_FILE = ".pending_action.key"

logger = logging.getLogger(__name__)


class SealBroken(Exception):
    """The ciphertext cannot be opened (key changed, data corrupted). The caller must treat the data as lost."""


def _fernet() -> Fernet:
    key = os.getenv(KEY_ENV)
    if key:
        return Fernet(key.encode())
    base = get_checkpoint_base_dir()
    base.mkdir(parents=True, exist_ok=True)
    path = base / KEY_FILE
    try:
        # O_EXCL: hai tiến trình cùng tạo thì chỉ một bên thắng. 0o600: chỉ chủ sở hữu đọc được.
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(Fernet.generate_key())
        logger.warning(
            "%s is unset; generated local fallback key file at %s",
            KEY_ENV,
            path,
        )
    except FileExistsError:
        logger.warning(
            "%s is unset; using existing local fallback key file at %s",
            KEY_ENV,
            path,
        )
    return Fernet(path.read_bytes())


def seal(value: Any) -> str:
    return _fernet().encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()


def unseal(token: str) -> Any:
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        logger.warning("Failed to unseal ciphertext payload: %s", type(exc).__name__)
        raise SealBroken(str(exc)) from exc
