"""API nghiệp vụ giả lập của các doanh nghiệp mẫu, cài đúng chuẩn trong docs/business-api/.

Một chương trình, mỗi doanh nghiệp chạy một tiến trình riêng với dữ liệu riêng (data/<workspace>/):

    python -m mock_apis moc-mien-florist --port 8010
    python -m mock_apis iron-viet-fitness --port 8001

Dữ liệu gốc là file JSON; lần đầu chạy được nạp vào file SQLite (mock_apis/.state/), sau đó mọi
lệnh đọc / ghi đi vào SQLite. Các endpoint /_admin/* dùng để reset, nạp kịch bản, xem dữ liệu, duyệt
yêu cầu và giả lập lỗi (xem mock_apis/README.md).
"""

import sys
from pathlib import Path

# Mock dùng chung model của chuẩn API (backend/src/business_api) để chắc chắn trả đúng định dạng.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))
