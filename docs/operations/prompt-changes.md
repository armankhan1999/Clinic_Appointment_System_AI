# Changing a prompt or the model routing (P6-S05)

Prompts and the model routing table are versioned files in `apps/backend/src/clinic/assistant/prompts/`:
`<key>/v<NNN>.md` for a prompt (front matter between `+++` lines, then the text), `routing.models/v<NNN>.toml`
for the routing table. A released version is never edited; a change is a new file with the next number.

## Steps

1. Copy the current version to the next number and change the copy. A prompt's front matter lists the tools it
   was evaluated with; it must match the tools the code gives the model, or the process refuses it.
2. Run the evaluation suites on the new file (`uv run python -m pytest -m eval tests/integration/test_agent_eval.py`;
   every suite of `tests/integration/eval_suites.py` runs and the report gives each category its pass rate).
3. Log it: `uv run python scripts/log_prompt_change.py <key> <version> --author NAME --eval-run RUN_ID --summary TEXT`.
   `tests/unit/test_prompt_versions.py` fails the build when a file or a tool changed without an entry.
4. Ship it in the image. Shipping does not switch anyone to it: the code's default (`CHAT_PROMPT`,
   `KNOWLEDGE_PROMPT` in `assistant/wiring.py`, `ACTIVE_ROUTING_VERSION` in `assistant/prompts/routing.py`) stays
   the version every tenant without a rollout runs.
5. Register the version in `platform.prompt_versions` with the content hash the evaluation ran on, as `evaluated`
   with its report, and have an operator approve it (`approve_prompt_version`, p005). Only an approved version can
   have a rollout.
6. Roll it out in stages in `platform.prompt_rollouts`: one canary tenant (a row with `tenant_id`), then 10% of
   tenants, then all (rows with no tenant and a `percent`). A tenant's own rollout wins; otherwise the tenant is in
   a percentage when the stable hash of the key and its id, 0 to 99, is below it; otherwise the last completed
   rollout applies.
7. Roll back by ending the rollout as `rolled_back`: the last completed version applies again. Every process reads
   rollouts again within 30 seconds, so every tenant is back within 60 seconds; earlier versions stay in the image.

## What a process checks before it runs a version

- The file is in the image and its content hash (`registry.hashes`) is the registered one; otherwise the default
  runs and `prompt_version_hash_mismatch` or `prompt_version_unusable` is logged.
- A routing version still lets one model call fit the turn budget (`AGENT_TURN_BUDGET_SECONDS`).
- Every changed version or rollout row is audited by the database (`audit_row_change`), and each chat run records
  its prompt version (`agent_runs.prompt_version_id`) and model; usage rows reach both through `agent_run_id`.

Not built yet: the operator endpoints `POST /api/ops/v1/ai/rollouts` and `.../{rollout_id}/rollback`, the
`prompt.rollout_changed` event that drops the 30-second cache at once, and registration by the deploy job. They
wait for the operator sign-in of the operations API (P3-S08-T03) and the deploy pipeline. Until then the steps
above are carried out by an operator on the platform database.
