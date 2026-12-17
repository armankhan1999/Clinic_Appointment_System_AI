# Leaked secret runbook

What to do when a secret is in a commit, a log, a chat or any other place it should not be (P7-S01-AC3). Commands are
PowerShell, run from the repository root.

Status: draft, needs review by the security lead (P7-S01-T05). Points marked Proposed are not agreed yet.

**Rotate the secret first. Do it even if the commit was removed, was never pushed or was there for a minute.** Copies stay
in clones, forks, CI logs and GitHub's cached pages, and nobody can prove that none was read.

## Is it a real secret?

Yes, if it has ever opened something: a database, an API, a bot, a webhook, an account. When unsure, treat it as real.

A made-up test value is not a leak. Suppress it as described in [scanners.md](../scanners.md#register-and-suppressions):
with a reason, an approval by a security reviewer and an expiry of at most 90 days (P7-S01-AC4).

## Steps

Do them in this order. Never copy the value into the incident, a ticket or a chat. Write its name, for example
`DB_APP_PASSWORD`, and where it was found.

1. **Declare.** Tell the security lead and record the time you noticed. It is Sev 2, or Sev 1 with signs of use
   ([severity matrix](../../operations/incident-response.md#severity-matrix)). If patient data may have been read, flag a
   possible breach at once: the 6-hour CERT-In clock runs from the time you noticed.
2. **Save the evidence, then rotate.** Follow [After a leak](../../operations/runbooks/secrets-rotation.md#after-a-leak) in
   the rotation runbook. It has the commands for each secret, and ends with the proof that the old value is dead. Start with
   the secret that opens the most: `DB_OWNER_PASSWORD`, `DB_MIGRATOR_PASSWORD` and `TELEGRAM_BOT_TOKEN` before the rest.
3. **End what the secret already opened.** A new secret does not close an open door:

   | Leaked | Also do this |
   |---|---|
   | A database password | End the role's open connections. Look for staff accounts you do not know, and reset every staff password if the role could write |
   | `TELEGRAM_BOT_TOKEN` | Check that no other program reads the bot's updates (`Conflict` in the bot's log) |
   | `GEMINI_API_KEY` | Delete the old key and check usage and billing |
   | A staff password | Reset it in **Staff accounts**. This ends that person's sessions |
   | `META_APP_SECRETS`, `RAZORPAY_WEBHOOK_SECRETS` | Set only the new value. With the old one in the list, forged webhooks are still accepted |
   | From later releases: Razorpay OAuth tokens, Meta business tokens, ABDM client secret | Revoke or rotate them at the provider (Security Architecture 12.8) |

4. **Find out who could have seen it** ([below](#who-could-have-seen-it)).
5. **Look for use of the old value,** from the time it leaked until it was dead. The rotation runbook lists the logs for each
   secret. "We found nothing" is not "it was not used": write down which logs you checked and which you could not.
6. **Remove it from the place it leaked to** ([below](#remove-it-from-git)). This comes last, because it protects nothing
   until the secret is dead.
7. **Record.** Fill in the incident record. Add an entry to the [vulnerability register](../vulnerability-register.md): a live
   secret in the repository or an image is critical there. Note how it got out and what will stop the next one.

## Who could have seen it

Replace `<commit>` with the first commit that has the secret. An empty answer to the first command means that the commit is in
no branch your PC knows on GitHub. It may still have been pushed and removed later.

```powershell
git fetch --all --prune
git branch -r --contains <commit>
gh repo view --json visibility,forkCount
gh api "repos/{owner}/{repo}/collaborators" --jq '.[].login'
gh api "repos/{owner}/{repo}/keys" --jq '.[].title'
gh api "repos/{owner}/{repo}/traffic/clones" --jq '.clones[] | [.timestamp, .count, .uniques] | @tsv'
```

- The clone list covers about two weeks and does not say who cloned. Save it on the first day.
- Apps that you connected to GitHub can read the repository too. They are in GitHub under **Settings > Applications**.
- If the secret was in a CI log, delete that run's logs: `gh run delete <run-id>`. Save what you need as evidence first.
- A container image that holds the secret leaks it to everyone who can pull it. Delete the image and build a new one.

## Remove it from git

**Pushed:** usually leave the history alone. GitHub recommends rewriting it only for data that cannot be revoked, such as
personal data ([GitHub][history]). A rewrite changes the commit ids, needs a force-push, and does not reach clones, forks or
cached pages. If personal data leaked too, the owner decides about a rewrite.

Delete the secret from the current files in a normal commit, and read it from the environment instead.

**Not pushed:** take the secret out of the commit before you push. The secret still has to be rotated if anybody else, any
tool or any backup could read the folder.

## A secret in test output or a log

On 16 December 2026 a failed database test printed the start of a development database password. pytest's long traces show the
arguments of every function, and the driver's hold the password. Short traces are the default since then
(`tests/unit/test_failure_output.py` checks it). Our own logs mask secrets (`clinic.shared.observability`), but the output of
tools does not pass through them.

Treat such output like any other leak. Part of a password also counts (Proposed).

## Not possible yet

| Step | Waits for |
|---|---|
| The failed scan names this runbook and alerts the owner | The secret scan in CI (P7-S01-T02 and T03, deferred with the GitHub setup) |
| A check before each commit | The local TruffleHog hook in [scanners.md](../scanners.md), not installed yet |
| Rotation in AWS Secrets Manager | P1-S07-T01 and T02 |

## Sources

| Source | Read on |
|---|---|
| GitHub, Removing sensitive data from a repository: [docs.github.com][history] | 16 December 2026 |
| Security Architecture 11.12, 12.2 and 12.8; product backlog P7-S01 | 16 December 2026 |

The `gh` and `git` commands above were run on this repository on 16 December 2026, except `gh run delete`.

[history]: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository
