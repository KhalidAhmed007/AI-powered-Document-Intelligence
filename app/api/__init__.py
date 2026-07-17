"""
app/api/__init__.py
--------------------
API package root.

Assembles the top-level APIRouter from all versioned sub-routers.
Adding a new API version is as simple as creating `app/api/v2/` and
including its router here.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import router as v1_router

router = APIRouter()

# v1 routes are mounted at /api/v1 (the prefix is applied in main.py)
router.include_router(v1_router)
