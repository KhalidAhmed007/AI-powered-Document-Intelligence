"""
app/services/parser/__init__.py
---------------------------------
Public API of the parser sub-package.

External code should import from here, not from sub-modules directly::

    from app.services.parser import parse_to_nodes, parse_and_persist, ExtractedNode
"""

from app.services.parser.extracted_node import ExtractedNode
from app.services.parser.pdf_parser import parse_and_persist, parse_to_nodes

__all__ = [
    "ExtractedNode",
    "parse_to_nodes",
    "parse_and_persist",
]
