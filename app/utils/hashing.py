"""
app/utils/hashing.py
---------------------
Cryptographic and content-hashing utilities.

SHA-256 is used throughout the system as a content fingerprint:
- PDF files are hashed on upload to detect duplicate submissions.
- Document node text content is hashed to detect changes between versions
  without a full string comparison (used by the diff service).
- LLM prompts are hashed to detect whether an identical prompt has been
  sent before (used by the QA service for deduplication).

All functions return lowercase hexadecimal strings (64 characters).
"""

from __future__ import annotations

import hashlib
from pathlib import Path


def hash_bytes(data: bytes) -> str:
    """
    Return the SHA-256 hex digest of arbitrary byte data.

    Parameters
    ----------
    data:
        Raw bytes to hash.

    Returns
    -------
    str
        64-character lowercase hex string.

    Example
    -------
    >>> hash_bytes(b"hello world")
    'b94d27b9934d3e08a52e52d7da7dabfac484efe04294e576...'
    """
    return hashlib.sha256(data).hexdigest()


def hash_text(text: str, encoding: str = "utf-8") -> str:
    """
    Return the SHA-256 hex digest of a Unicode string.

    The text is normalised to NFC form before hashing so that logically
    identical strings with different Unicode representations produce the
    same hash.

    Parameters
    ----------
    text:
        Unicode string to hash.
    encoding:
        Byte encoding to use (default utf-8).

    Returns
    -------
    str
        64-character lowercase hex string.
    """
    import unicodedata
    normalised = unicodedata.normalize("NFC", text)
    return hash_bytes(normalised.encode(encoding))


def hash_file(path: Path, chunk_size: int = 65_536) -> str:
    """
    Return the SHA-256 hex digest of a file on disk.

    Reads the file in chunks to avoid loading large PDFs entirely into memory.

    Parameters
    ----------
    path:
        Absolute path to the file.
    chunk_size:
        Number of bytes to read per chunk (default 64 KB).

    Raises
    ------
    FileNotFoundError
        If `path` does not exist.

    Returns
    -------
    str
        64-character lowercase hex string.
    """
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def short_hash(data: str | bytes, length: int = 12) -> str:
    """
    Return a truncated SHA-256 hex digest.

    Useful for human-readable identifiers in logs or filenames where the
    full 64-character hash would be unwieldy.

    Parameters
    ----------
    data:
        String or bytes to hash.
    length:
        Number of characters to return (max 64).

    Returns
    -------
    str
        `length`-character lowercase hex prefix of the SHA-256 digest.
    """
    raw = data if isinstance(data, bytes) else data.encode()
    return hashlib.sha256(raw).hexdigest()[:length]
