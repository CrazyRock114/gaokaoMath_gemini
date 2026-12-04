#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Vercel Serverless Function Handler for Gaokao Math Question Bank.
Exposes ONLY the API handler (GaokaoAPIHandler) — local static file routes
and image filesystem routes are NOT exposed in serverless mode.
"""

import os
import sys

# Ensure root workspace directory is in Python module path
WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

from server import GaokaoAPIHandler


class handler(GaokaoAPIHandler):
    """
    Vercel Serverless Function entry point (API-only).
    """

    pass
