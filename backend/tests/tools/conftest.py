import sys
from pathlib import Path

# Cho phép `import tools...` khi chạy pytest từ gốc repo hoặc từ backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
