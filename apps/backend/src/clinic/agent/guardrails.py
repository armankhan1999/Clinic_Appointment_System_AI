"""Deterministic guardrails that run before any LLM call (D-10, E5-S3).

The code moved to `clinic.assistant.guards.emergency` (E10-S02-T01), which both the Phase 1 chat and the
Phase 2 assistant use; this module keeps the Phase 1 import path.
"""

from clinic.assistant.guards.emergency import is_emergency, normalise

__all__ = ["is_emergency", "normalise"]
