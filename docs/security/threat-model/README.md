# Keeping the threat model up to date

Draft, needs review by the security lead (P7-S04-T04). Written and checked on 16 December 2026.

This guide says when and how to update the threat model, which lists a threat is mapped to, and how a risk
acceptance works and expires. The threats themselves, the files and their owners are in [index.md](index.md).

## When to update

| When | Who starts it |
|---|---|
| An epic reaches design review (P7-S04-AC1) | The epic's tech lead, with the security lead |
| Before each release | Security lead |
| After a security incident or a VAPT finding | Security lead |
| A provider changes something we rely on for security | Whoever learns of it tells the security lead |
| At least once a quarter | Security lead |
| A pull request adds a test that proves a control, or changes or removes one | The author of the pull request |

The first five come from Security Architecture 1.5. The last one keeps the register true between reviews.

## How to update

For a design review, follow the [eight steps in the index](index.md#update-at-every-epic-design-review).

For a finished task, change the register in the same pull request:

1. Open [`security/threats.toml`](../../../security/threats.toml) and find the threats that list the task under `planned`.
2. Remove the task id from `planned`. Add the tests that prove the control under `evidence`, as `path::test name`.
3. If the change adds or removes a control, change the control list in the Security Architecture (section 4) too. The
   check fails while the two lists differ.
4. Run the check from `apps/backend`:

   ```powershell
   uv run python scripts/threat_register.py check
   uv run python -m pytest -q tests/unit/test_threat_register.py
   ```

The check proves that a cited file or test exists. It does not prove that the test passes or that it is the right test.
The reviewer decides that. Be strict with evidence that is only a document: a document does not prove a control.

## Mapping lists

Each threat is mapped to these lists in the "Standards mapping" part of its context file. Take the ids from the section
named here, so that every file uses the same edition.

| List | Edition | Security Architecture | Used for |
|---|---|---|---|
| STRIDE, LINDDUN | n/a | 1.2 | Finding threats: security, and privacy |
| OWASP Top 10 | 2025 | 6 | Web risks |
| OWASP API Security Top 10 | 2023 | 7 | API risks |
| OWASP Top 10 for LLM Applications | 2025 | 8.2 | Model, prompt and retrieval risks |
| OWASP Top 10 for Agentic Applications | 2026 | 8.3 | Tools, memory and agent hand-offs |
| OWASP ASVS | 5.0.0 | 9.1 (level per module), 9.2 (chapters) | What to verify, reached through the controls |
| Our controls, `CTL-nn` | CTL-01 to CTL-75 | 5 | The same list is in `phase 2/source/security/controls.json` |

New threats start at TH-107 and new controls at CTL-76. An id is never reused. When a list gets a new edition, the
security lead decides when we move, and every context file moves together.

## Release gate

P7-S04-AC3: a release is blocked while a threat has no control, unless the security lead has accepted the risk with an
expiry date. The [release checklist](../../operations/release-checklist.md) runs this from `apps/backend`:

```powershell
uv run python scripts/threat_register.py gate
```

Exit code 0 means the gate passes. 1 means it is blocked, with one line for each reason. 2 means a file could not be
read, which is also not a pass. Add `--today 2026-12-31` to see which acceptances will still count on a later date.

What "has no control" means here:

| State of the threat | Release |
|---|---|
| `evidence` is empty: its controls are only named or planned | Blocked, unless accepted |
| As above, with an inherent score of 20 or more (Critical) | Blocked; it cannot be accepted |
| Some evidence, and tasks still planned (partly verified) | Not blocked |
| Evidence, and nothing planned (verified) | Not blocked |
| The register breaks any rule of `check` | Blocked until it is fixed |

Where the rule comes from:

- Security Architecture, section 5: "A control counts only when its test runs in CI or on a schedule and its evidence is
  kept (section 13). A control that exists only in a document is a gap."
- Security Architecture 1.3: for the Critical band, "No acceptance possible". We use the score before controls, because
  the score after controls assumes that they are built.
- P7-S04-AC3 speaks of a threat without a control. It does not ask for every control, so partly verified passes.

What a pass does not tell you:

- A partly verified threat still has open work. Read the planned tasks before you sign the release.
- The gate looks at all 106 threats. No document says that a threat may wait for the release that brings its feature,
  so the gate does not skip any.
- TH-52 (an emergency phrased in words the list does not know) stays High even with its controls in place. Security
  Architecture 14.1 (RR-10) asks for a written acceptance before R1. TH-52 has evidence, so the gate does not ask for
  it. The security sign-off row of the release checklist does.

On 16 December 2026 the gate is blocked: 65 threats have no evidence, 41 are partly verified, none is verified and none
is accepted.

## Accepting a risk, and how it expires

Build the control if you can. If the release cannot wait, the security lead may accept the risk for a short time. Only
the security lead may do this (Security Architecture 1.5). Add this after the threat's other fields, with real values:

```toml
[threats.TH-nn.acceptance]
reason = "<why the risk is tolerable until then and what limits it>"
approver = "Security lead (@<github-handle>)"
accepted_on = 2026-01-01
expires_on = 2026-03-31
```

- All four fields are required. The check refuses an acceptance without one of them.
- It lasts at most 90 days from `accepted_on` (Security Architecture 11.12, the limit we also use for vulnerabilities).
- `expires_on` is the last day that counts. The gate blocks again on the next day. Dates are in UTC.
- The reason holds no personal data, secrets or hospital names. The check looks for phone numbers and email addresses.
- The security lead approves the pull request, and that approval is the signature. Nothing enforces it yet: the
  repository has no CODEOWNERS file, so the reviewer must check who approved.
- To renew, the security lead looks at the risk again and writes new dates and a new reason. Do not only move the date.
  The Git history keeps the old one.
- When the control has evidence, delete the acceptance.

An expired acceptance does not fail `check`, so a normal pull request does not break overnight. Only the gate looks at
the date.
