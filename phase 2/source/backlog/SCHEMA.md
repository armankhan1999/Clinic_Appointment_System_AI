# Backlog hand-off format (JSON, UTF-8)

Write one file per agent: `backlog/<your-part>.json` (for example `backlog/part-a.json`). The coordinator renders all parts into one HTML document, so put content in fields, not HTML. Text fields are plain text; wrap code, table names, env vars and API paths in backticks (rendered as `<code>`). Start a sentence with `Not verified:` to flag an unverified fact (rendered as a warning pill). Validate with `python -c "import json,sys; json.load(open(sys.argv[1],encoding='utf-8'))" <file>` before you finish.

```json
{
  "part": "a",
  "personas": [ {"name": "Front-desk executive", "who": "one line", "needs": "one line", "channels": "dashboard"} ],
  "nfrs": [ {"id": "NFR-PERF-1", "area": "PERF", "requirement": "measurable statement", "target": "p95 < 300 ms", "verify": "how it is tested", "source": "BRD / tender / standard"} ],
  "epics": [
    {
      "id": "E07",
      "feature": "F7",
      "title": "Identity check 1: two identifiers and duplicate-record guard",
      "group": "Patient identity",
      "goal": "One or two sentences: the outcome for users and the business.",
      "pain": "The evidenced pain, short, with the BRD's figure if any.",
      "in_scope": ["..."],
      "out_of_scope": ["..."],
      "plans": "Every plan",
      "metered": "Nothing",
      "tenant_settings": "Match thresholds; identifiers printed on the token",
      "release": "R1",
      "priority": "Must",
      "depends_on": ["P2", "E06"],
      "compliance": ["NABH 6th ed. COP.1.b (two identifiers)", "NABH AAC.2.b (unique ID)"],
      "nfrs": ["NFR-PRIV-2"],
      "success_metrics": ["Duplicate-merge queue reviewed within 2 working days", "..."],
      "risks": ["..."],
      "stories": [
        {
          "id": "E07-S01",
          "title": "Confirm two identifiers before every booking",
          "as_a": "Front-desk executive",
          "i_want": "the system to require full name and full date of birth before a booking is saved",
          "so_that": "the right patient is booked every time (NABH COP.1.b)",
          "priority": "Must",
          "release": "R1",
          "points": 5,
          "layers": ["BE", "FE", "DB", "QA"],
          "depends_on": ["E06-S01"],
          "plan_gate": "All plans",
          "acceptance": [
            {"given": "...", "when": "...", "then": "..."}
          ],
          "notes": "Optional: evidence, edge cases, Not verified: ..."
        }
      ]
    }
  ]
}
```

Rules:
- Epic `priority` and story `priority`: `Must`, `Should`, `Could` (MoSCoW within the release). `release`: `R0`-`R3`. `points`: Fibonacci 1, 2, 3, 5, 8, 13 (split anything larger). `layers`: subset of `BE FE DB AI INT OPS SEC QA DOC`.
- 4 to 12 stories per epic, each a vertical slice a user or operator can see working. Include the operator/admin configuration story (the "each hospital sets" row) and the metering story (the "metered" row) for every epic that has them.
- 3 to 7 acceptance criteria per story, each a testable Given/When/Then with concrete values. Cover: the happy path; validation and negative paths; permission and **tenant isolation** (a user of tenant A can never see or change tenant B's data); audit logging of the change; metering/entitlement where the plan gates it; accessibility (keyboard, screen reader, 4.5:1 contrast) and language where there is UI; failure of an external dependency (timeout, retry, fallback message) where one is called.
- Stay inside the BRD's scope and its "kept out" list. AI never decides money, identity, slots, tax or clinical matters; write criteria that prove a person approves.
- `depends_on` at story level may only name stories in your own part; name other parts' work at epic level (`P2`, `E06`).
