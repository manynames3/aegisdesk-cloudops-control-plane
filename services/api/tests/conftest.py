import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_runtime import configure_test_runtime

configure_test_runtime()
