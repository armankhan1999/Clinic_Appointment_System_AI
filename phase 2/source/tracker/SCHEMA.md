# Task hand-off format (JSON, UTF-8)

One file per agent: `tracker/tasks-<part>.json`. The coordinator renders all parts into the task tracker HTML.

```json
{
  "part": "t1",
  "tasks": [
    {
      "id": "E07-S01-T01",
      "story": "E07-S01",
      "layer": "DB",
      "title": "Short imperative title, for example: Add `date_of_birth` and `sex` to `persons` with a reversible migration",
      "detail": "What to build and where: modules/files (from the LLD), tables (`tbl-` names from the LLD), endpoints, and the done check (which acceptance criteria and which test proves it).",
      "agent": "slotsense-database-engineer",
      "estimate_h": 4,
      "depends_on": ["P2-S03-T02"],
      "acs": ["E07-S01-AC1", "E07-S01-AC2"]
    }
  ]
}
```

Rules:
- `layer`: one of `BE FE DB AI INT OPS SEC QA DOC`. Every story gets: the build tasks for each layer the story lists; one `QA` task that automates its acceptance criteria (unit, integration against Postgres with RLS on, Playwright where there is UI); a `SEC` review task when the story touches identity, money, personal data, files, webhooks or AI; a `DOC` task when it changes an API, a runbook or `.env.example`.
- Task ids are `<story>-T<nn>` numbered in build order (T01, T02, ...). `depends_on` lists task ids (any story) that must be done first; keep chains short and real.
- `estimate_h`: ideal engineering hours including tests for that task: 1, 2, 3, 4, 6, 8, 12 or 16. Split anything larger.
- `agent`: exactly one of:
  `slotsense-solution-architect`, `slotsense-product-owner`, `slotsense-backend-engineer`, `slotsense-database-engineer`, `slotsense-ai-engineer`, `slotsense-integration-engineer`, `slotsense-frontend-engineer` (frontend plumbing: BFF/auth, API client, data layer, real-time, performance, frontend tests), `slotsense-ui-designer` (screens, components, styling, motion, UX), `slotsense-security-engineer`, `slotsense-healthcare-compliance-analyst`, `slotsense-devops-engineer`, `slotsense-qa-engineer`.
- `detail` names concrete files or modules from the LLD (for example `apps/backend/src/clinic/patients/service.py`, `apps/web/app/(staff)/patients/merge-review/page.tsx`) and ends with "Done when: ..." naming the acceptance criteria and the test.
- Do not invent scope beyond the story and its acceptance criteria.
