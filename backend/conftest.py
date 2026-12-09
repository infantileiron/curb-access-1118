"""Ensure the backend package root is importable when pytest collects tests.

The application lives under ``backend/src`` (namespace package, no
``__init__.py``); ``pytest.ini`` already sets ``pythonpath = .``, and this
conftest additionally makes ``import src...`` work for any invocation style
that collects files from this directory.
"""

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
