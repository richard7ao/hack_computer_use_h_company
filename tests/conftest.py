import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("PORTAL_PASSWORD", "test-pass")
os.environ.setdefault("REVIEWER_KEY", "test-key")
os.environ.setdefault("PORTAL_URL", "https://portal.test")
