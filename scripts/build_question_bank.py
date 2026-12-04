#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/build_question_bank.py
Thin compatibility wrapper invoking the authoritative 3-stage deterministic
pipeline in scripts/build_pipeline.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_pipeline import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
