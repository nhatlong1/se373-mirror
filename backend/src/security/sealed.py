"""Niêm phong (mã hoá) dữ liệu thô phải còn nguyên sau restart nhưng không được nằm trần trên đĩa.

Thao tác ghi đang chờ xác nhận cần đúng tham số khách đã đồng ý (SĐT, tên...) để chạy sau khi
server khởi động lại, nên không thể chỉ lưu bản đã che. Checkpoint chỉ giữ bản mã; quét PII trên
file SQLite vẫn sạch (BizCare §3.7).

Khoá lấy từ biến môi trường PENDING_ACTION_KEY (Fernet key). Không đặt thì tự sinh một file khoá
trong thư mục checkpoint để demo chạy được ngay; môi trường thật nên đặt biến môi trường để khoá
không nằm cùng chỗ với dữ liệu.
"""

from __future__ import annotations

import json
import os
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from memory.config import get_checkpoint_base_dir

KEY_ENV = "PENDING_ACTION_KEY"
KEY_FILE = ".pending_action.key"


class SealBroken(Exception):
    """Không mở được bản mã (đổi khoá, dữ liệu hỏng). Bên gọi phải coi như đã mất dữ liệu."""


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
    except FileExistsError:
        pass
    return Fernet(path.read_bytes())


def seal(value: Any) -> str:
    return _fernet().encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()


def unseal(token: str) -> Any:
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        raise SealBroken(str(exc)) from exc
