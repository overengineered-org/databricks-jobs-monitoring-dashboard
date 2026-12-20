"""Put the repository root, src/, and the collector folder on sys.path for every test module."""

from __future__ import annotations

import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BUNDLE_ROOT = REPOSITORY_ROOT / "src/workflow_monitoring/bundle"
# The collector runs on Databricks as a plain file, so tests import it the same way.
COLLECTOR_ROOT = BUNDLE_ROOT / "collector"

for import_root in (REPOSITORY_ROOT, REPOSITORY_ROOT / "src", COLLECTOR_ROOT):
    import_root_text = str(import_root)
    if import_root_text not in sys.path:
        sys.path.insert(0, import_root_text)
