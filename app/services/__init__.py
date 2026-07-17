"""
app/services/__init__.py
-------------------------
Re-exports service classes as they are implemented.

Services contain all business logic.  They are plain Python classes with
no FastAPI imports — this keeps them independently testable and reusable
outside the HTTP layer (e.g. CLI scripts, background workers).

Add each new service class here as its module is created.
"""

# Phase 2 — PDF parsing
# from app.services.pdf_parser import PDFParserService

# Phase 3 — Diffing
# from app.services.diff import DiffService

# Phase 4 — Selections
from app.services.selection_service import SelectionService  # noqa: F401

# Phase 5 — AI generation
from app.services.gemini_service import GeminiService  # noqa: F401
from app.services.staleness_service import StalenessService  # noqa: F401

__all__: list[str] = []
