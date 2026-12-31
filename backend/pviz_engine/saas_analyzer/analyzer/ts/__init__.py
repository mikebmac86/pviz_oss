# SPDX-License-Identifier: AGPL-3.0-only
#analyzer/ts/__init__.py
from __future__ import annotations

from .config import TSAnalyzerCfg
from .run import analyze_repo

__all__ = ["TSAnalyzerCfg", "analyze_repo"]
