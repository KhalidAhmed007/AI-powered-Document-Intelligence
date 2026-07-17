"""
app/api/deps.py
----------------
Shared FastAPI dependencies.

All reusable dependencies (DB session, settings, future auth) live here.
Route handlers import from this module so that dependency changes (e.g.
swapping the database or adding auth) are made in one place.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db

# ---------------------------------------------------------------------------
# Type-annotated dependency aliases
# Make route signatures read like regular typed function args.
# ---------------------------------------------------------------------------

# Database session — injected per request.
DbSession = Annotated[Session, Depends(get_db)]

# Application settings — singleton, cached.
AppSettings = Annotated[Settings, Depends(get_settings)]

# ---------------------------------------------------------------------------
# Placeholder for future authentication dependency.
# Example::
#
#     CurrentUser = Annotated[User, Depends(get_current_user)]
#
# ---------------------------------------------------------------------------
