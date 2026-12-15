"""Check Markdown docs for link rot GitHub won't warn you about."""

from .cli import Finding, Result, collect_anchors, scan, slugify

__version__ = "0.1.0"
__all__ = ["scan", "slugify", "collect_anchors", "Finding", "Result",
           "__version__"]
