# Hand-off format with evidence

Every agent ends a task with this hand-off. Lead with the result. Keep it short and specific. Every claim
of "passes" or "works" quotes the command and its key output from this session.

```markdown
## Result
E07-S03-T02 [BE]: <one sentence: what now works>. Status: Done | In review | Blocked.

## Changes
- apps/backend/src/clinic/scheduling/service.py: <what and why>
- apps/backend/tests/integration/test_two_identifiers.py: tests for E07-S03-AC1..AC3
- phase 2/SlotSense-AI-Phase-2-Task-Tracker.html: row E07-S03-T02, change-log line

## Impact
Callers and contracts affected, and how backward compatibility is kept.

## Verification
| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check` | All checks passed |
| Format | `uv run ruff format --check` | 0 files would be reformatted |
| Types | `uv run mypy` | Success: no issues found in N source files |
| Tests | `uv run pytest -q` | N passed (baseline M passed) |
| Migration | `uv run alembic -x schema=clinic_test upgrade head` + test_migrations | passed |
| Live | stack on :3100/:8010, flow walked | console clean, 201 in 140 ms, audit row seen |

Criteria coverage: E07-S03-AC1 -> test_x; AC2 -> test_y; AC3 -> Playwright booking.spec.ts "..."

## Production-readiness checklist
| Item | Status | Note |
|---|---|---|
| Requirements and acceptance criteria met | Pass/Fail/N/A | |
| Impact analysis; no regression; suite matches or beats baseline | | |
| Unit, integration, E2E tests added and passing | | |
| Security: input validation, authn, authz, tenant isolation, secrets, OWASP | | |
| Error handling, logging (no PII), audit logging | | |
| Performance: queries, indexes, pagination, payload, latency vs NFR | | |
| No hardcoded or dummy data; config from environment | | |
| Lint, format, type checks clean; no debug code | | |
| Migrations reversible, lock-safe, backward compatible | | |
| Browser console and network clean in the live run | | |
| Docs, runbook, .env.example updated | | |

## Not verified and risks
- Not verified: <item>, because <reason>; how to verify: <step>.

## Commits
<hash> feat(scheduling): ... (Tasks: E07-S03-T02)
<hash> docs(tracker): mark E07-S03-T02 done

## Next steps
Only if any.
```

When the user's global instructions ask for a "Learning & Knowledge Area" section, add it after the
hand-off, following those instructions.
