#!/usr/bin/env python
"""Single source of truth for the data root.

`JOB_AGENT_DATA_DIR` overrides the default `<repo>/data`, so tests and dry runs can point at a
throwaway directory. Every script derives its data paths from here instead of hardcoding "data".
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("JOB_AGENT_DATA_DIR") or (ROOT / "data")).expanduser().resolve()
