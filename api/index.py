from __future__ import annotations

# Vercel entrypoint: expose FastAPI app as `app`
import sys
from pathlib import Path

# Ensure `src/` is on sys.path so we can import `cc_logger` from the backend runtime.
_repo_root = Path(__file__).resolve().parents[1]
_src = _repo_root / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

from server.app import app  # noqa: E402,F401

