"""
app/engine/core
===============

Pure functions only (prd/06 E2): no database, no clock, no network. The current date and all
data are passed in as arguments, so the same input always gives the same output and every rule
can be property-tested. `tests/engine/test_purity.py` enforces this.
"""

ENGINE_VERSION = "2026.11.0"
