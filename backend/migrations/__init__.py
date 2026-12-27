"""SQLite setup. Install tables before starting the recovery transaction."""

from .v1 import DDL, initialize

__all__ = ["DDL", "initialize"]
