# Backend baseline before Phase 2 code (15 Dec 2026, commit 53fc7f0, current dev Supabase project)

Commands (from apps/backend): `uv run ruff check` -> All checks passed; `uv run ruff format --check` -> 122 files already formatted;
`uv run python -m mypy` -> Success: no issues found in 122 source files; `uv run python -m pytest -q` -> 3 failed, 446 passed, 40 deselected in 1:06:32.

Failing before any Phase 2 change (not regressions):
- tests/integration/test_booking_flow.py::test_booking_request_shows_a_summary_and_writes_nothing (RuntimeError: coroutine raised StopIteration)
- tests/integration/test_manage_flow.py::test_reschedule_summary_then_confirm_moves_the_booking (RuntimeError: coroutine raised StopIteration)
- tests/integration/test_manage_flow.py::test_reschedule_slot_taken_keeps_the_old_booking_and_offers_slots (KeyError: 'Confirm')
All three log `agent_budget_exhausted budget_s=8.0`: the agent turn budget runs out on the slow remote database. Expected to pass on the Mumbai dev project; re-check after the move.

Any other test that fails after a change is a regression and must be fixed before the task is done.
