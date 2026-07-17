"""
app/repositories/__init__.py
-----------------------------
Re-exports repositories.
"""

from __future__ import annotations

from app.repositories.testcase_repository import TestCaseRepository

__all__ = ["TestCaseRepository"]
