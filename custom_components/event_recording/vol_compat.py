"""Centralized voluptuous/probatio import compatibility.

Probatio is the preferred validation library; voluptuous is the fallback.
All modules should import from here instead of repeating the try/except pattern.
"""

from __future__ import annotations

try:
    import probatio as vol
except ImportError:
    try:
        import voluptuous as vol
    except ImportError:
        vol = None  # type: ignore[assignment]

__all__ = ["vol"]
