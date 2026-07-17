"""
app/utils/path_utils.py
------------------------
Materialized path helpers for the document node tree.

The document tree is stored using the Materialized Path pattern:
each node carries a `path` string like "1.3.2" that encodes its full
ancestry.  This allows subtree queries with a simple LIKE predicate
instead of recursive CTEs, which SQLite handles poorly.

Conventions
-----------
- Path components are 1-indexed integers separated by dots.
- The root level nodes have paths like "1", "2", "3".
- A child of node "1" has paths like "1.1", "1.2", "1.3".
- A grandchild of "1.2" has paths like "1.2.1", "1.2.2".
- Path components are NOT zero-padded by default; callers that need
  lexicographic ordering should use `padded_path()`.
"""

from __future__ import annotations

from typing import List


def build_path(parent_path: str | None, sibling_index: int) -> str:
    """
    Construct a child path from a parent path and the child's 1-based index
    among its siblings.

    Parameters
    ----------
    parent_path:
        The parent node's materialized path, or None for root-level nodes.
    sibling_index:
        1-based position of this node among its siblings.

    Returns
    -------
    str
        Materialized path string.

    Examples
    --------
    >>> build_path(None, 1)
    '1'
    >>> build_path("1", 3)
    '1.3'
    >>> build_path("1.3", 2)
    '1.3.2'
    """
    if sibling_index < 1:
        raise ValueError(f"sibling_index must be >= 1, got {sibling_index}")
    if parent_path:
        return f"{parent_path}.{sibling_index}"
    return str(sibling_index)


def get_depth(path: str) -> int:
    """
    Return the depth of a node in the tree (root = depth 1).

    Examples
    --------
    >>> get_depth("1")
    1
    >>> get_depth("1.3.2")
    3
    """
    return len(path.split("."))


def get_parent_path(path: str) -> str | None:
    """
    Return the parent's path, or None if the node is at the root level.

    Examples
    --------
    >>> get_parent_path("1.3.2")
    '1.3'
    >>> get_parent_path("1")
    None
    """
    parts = path.split(".")
    if len(parts) == 1:
        return None
    return ".".join(parts[:-1])


def get_ancestors(path: str) -> List[str]:
    """
    Return paths of all ancestors from root down to the immediate parent.

    Examples
    --------
    >>> get_ancestors("1.3.2")
    ['1', '1.3']
    >>> get_ancestors("1")
    []
    """
    parts = path.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts))]


def is_descendant(path: str, ancestor_path: str) -> bool:
    """
    Return True if `path` is a descendant of `ancestor_path`.

    Examples
    --------
    >>> is_descendant("1.3.2", "1.3")
    True
    >>> is_descendant("1.3.2", "1.4")
    False
    >>> is_descendant("1.3", "1.3")  # A node is NOT its own descendant
    False
    """
    return path.startswith(ancestor_path + ".") and path != ancestor_path


def subtree_like_prefix(path: str) -> str:
    """
    Return the LIKE pattern to match all descendants of a node.

    Use directly in a SQLAlchemy filter::

        db.query(DocumentNode).filter(
            DocumentNode.path.like(subtree_like_prefix(node.path))
        )

    Examples
    --------
    >>> subtree_like_prefix("1.3")
    '1.3.%'
    """
    return f"{path}.%"


def padded_path(path: str, width: int = 5) -> str:
    """
    Return a zero-padded path string suitable for lexicographic ordering.

    Plain materialized paths sort incorrectly for large sibling counts
    ("1.10" < "1.2" lexicographically).  Zero-padding each component
    to a fixed width fixes this.

    Parameters
    ----------
    path:
        Raw path string, e.g. "1.10.3".
    width:
        Each component is zero-padded to this width (default 5 digits).

    Examples
    --------
    >>> padded_path("1.10.3")
    '00001.00010.00003'
    """
    return ".".join(part.zfill(width) for part in path.split("."))
