# Brief for task-breakdown agents (binding)

You turn backlog stories into engineering tasks for SlotSense AI Phase 2. Engineers and Claude agents will build the product from your tasks, one at a time, and will mark each one done in the tracker. Tasks must be concrete, buildable, testable and traceable.

## Current state (12 Dec 2026, read first; this overrides anything older below)
- Working folder: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source (no Temp or scratchpad folders).
- Backlog is final: 30 epics, 307 stories, 1,554 criteria. Part A gained P3-S09 (step-up re-authentication), P7-S10 (input validation and output encoding) and P7-S11 (personnel security); some criteria were aligned (P3-S02 MFA = passkey or password plus email OTP; P8-S03 OTP = 3 attempts; E11-S02 voice p50 about 1.5 s; E13-S02 and E19-S05 out-of-branch = 404). Use the JSON as it is now.
- HLD (hld\part-*.html, ADR-201 to ADR-232) and the security architecture (security\part-*.html; threats TH-01..TH-106, controls CTL-01..CTL-75 in security\controls.json) are complete. Name the controls a SEC task verifies (for example "verifies CTL-10").
- LLD: backend sections 6-11 (lld\backend\, meta.json lists tables, events, queues, jobs, decisions BE-01..BE-33) and frontend sections 12-13 are complete. The data LLD (lld\data\, sections 1-5, about 225 `tbl-` tables) is being finalised: take table names from its `id="tbl-..."` anchors.
- Problem codes: acceptance criteria write them in lower case (`step_up_required`); on the wire they are UPPER_SNAKE (`STEP_UP_REQUIRED`), as Phase 1 does (apps/backend/src/clinic/domain/results.py) and LLD 11.1 maps (BE-32).
- Agents and skills now exist in .claude\agents\ and .claude\skills\ (12 agents, 14 skills). Use exactly the agent names in SCHEMA.md.
- The Context7 tool is unavailable; do not cite it.
- An earlier, interrupted agent may have left generator files in your tracker\src_<part>\ folder. They are unreviewed: reuse them only after checking them against this brief and the current backlog; otherwise replace them.

## Read first (all paths under SP = C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source)
1. SP\DESIGN-BRIEF.md: architecture, ID scheme, rules. Section 11 holds the verified research corrections.
2. SP\tracker\SCHEMA.md: the exact JSON format and task rules. Follow it exactly.
3. The backlog JSON part that holds your epics: SP\backlog\part-a.json (P1-P8, E01, E02, E05), part-b.json (E03, E04, E06-E12) or part-c.json (E13-E22). Read every story and every acceptance criterion in your scope.
4. The LLD fragments, which give module paths, tables, endpoints, events and routes:
   - SP\lld\frontend\part-*.html (complete: app routes, frontend architecture, sequences)
   - SP\lld\backend\part-*.html (in progress: modules, API catalogue, events, agent graph, adapters)
   - SP\lld\data\part-*.html (in progress: conventions, tables, migrations, lifecycle)
   - SP\hld\part-*.html (architecture, ADRs)
   The backend and data fragments are still being written. Re-list those folders when you start each epic, and use the names that exist. Where a table or endpoint is not in the LLD yet, use the name the story itself uses, in backticks. A consistency review will align names afterwards.
5. SP\KNOWN-CONFLICTS.md: known differences between documents. The backlog acceptance criteria win on behaviour; build tasks to the criteria.
6. The Phase 1 repo for real paths: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent (apps\backend\src\clinic\..., apps\web\..., apps\site\..., .github\workflows\ci.yml). New Phase 2 code goes in the bounded-context packages under apps\backend\src\clinic\<context>\ (platform, identity, org, patients, scheduling, channels, assistant, knowledge, care, engagement, payments, estimates, integration, compliance, analytics, shared) and the apps apps\web, apps\patient (new), apps\ops (new), apps\site, plus infrastructure\terraform (new).

## Rules
- Cover every story in your scope. For each story, create the build tasks for each layer it lists, then exactly one QA task that automates all its acceptance criteria. Add a SEC review task when the story touches identity, sessions, money, personal or health data, files, webhooks, tenant isolation or AI. Add a DOC task when it changes a public API, a runbook, a tenant setting, or `.env.example`.
- Split work so each task is 1-16 h (allowed: 1, 2, 3, 4, 6, 8, 12, 16), one owner agent, one layer, and one reviewable change. A typical story has 3-8 tasks.
- Route by expertise. Screens, components, styling and UX go to `slotsense-ui-designer`. BFF, session, API client, data layer, real-time and frontend tests go to `slotsense-frontend-engineer`. Schema, migrations, RLS and queries go to `slotsense-database-engineer`. Services, APIs, jobs and metering go to `slotsense-backend-engineer`. Agent graph, prompts, RAG, evals and voice go to `slotsense-ai-engineer`. External providers and webhooks go to `slotsense-integration-engineer`. AWS, Terraform, CI/CD and observability go to `slotsense-devops-engineer`. Reviews and security tests go to `slotsense-security-engineer`. Regulatory checks go to `slotsense-healthcare-compliance-analyst`. Test suites go to `slotsense-qa-engineer`.
- `acs`: list the acceptance-criteria ids each task satisfies. Every criterion of a story must appear in at least one build task and in the story's QA task.
- `detail`: say what to build and where (real or LLD file paths, tables, endpoints, events), and end with "Done when: ..." naming the criteria and the test that proves them. Tenant-scoped work names its RLS and cross-tenant test. Audit-logged writes name the audit action.
- `depends_on`: inside your scope, use task ids. For a story outside your scope (for example tenant context in P2, staff identity in P3, the outbox in P4), use that story's id, for example `P2-S03`, which means all of that story's tasks. Never depend on a story in a later release. Keep chains short and real, with no cycles.
- Do not invent scope beyond the stories and criteria. Do not add "nice to have" work.
- No marketing words. Plain, specific English. Backticks around code names.

## How to write the file
Build the JSON with a small Python generator (one module per epic) in SP\tracker\src_<part>\, and write SP\tracker\tasks-<part>.json. Write many small files; never one giant tool call.
Add a validator that checks:
- the JSON parses and every field follows SCHEMA.md;
- ids are unique and sequential per story (T01, T02, ...);
- every story in scope has tasks, including exactly one QA task, with a SEC task where required;
- every acceptance criterion is covered;
- layers, agents and estimates use allowed values;
- every `depends_on` resolves (a task id in your file, or a story id that exists in SP\backlog\part-*.json), with no cycles and no later-release dependency.
Run it until it prints a clean result.

Return: task count and hours by layer, by agent and by release; the stories where you made a judgement call; any acceptance criterion you found untestable or contradictory, with its id; table or endpoint names you used that were not yet in the LLD.
