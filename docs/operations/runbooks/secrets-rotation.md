# Secrets rotation runbook

How to replace every secret the system uses: on a schedule, and in an emergency after a leak (P1-S07-AC3). Commands are
PowerShell, run from the repository root. They work for today's local setup. The AWS procedure is in
[When the cloud work starts](#when-the-cloud-work-starts) and does not apply yet.

Status: draft. P1-S07-T05 is done when the security lead has reviewed it. Values marked Proposed are not agreed yet.

**Rules**

- A person runs the rotation. AI agents never rotate a secret and never open `.env`.
- Never paste a secret into a chat, ticket, commit, screenshot or log. Write down names and times only.
- Never go back to a leaked value. If a rotation after a leak fails, create another new value.

## Who does what

Proposed. One person can hold several roles while the team is small; today that is the project owner.

| Role | Does |
|---|---|
| Platform engineering lead | Runs the rotation and keeps the record |
| Security lead | Decides that a leak is an emergency, checks that the old value is dead, closes the record |
| Incident commander | Runs the incident if a leaked secret may have been used ([`incident-response.md`](../incident-response.md)) |

## What to rotate, and when

Database role passwords rotate every 90 days (Proposed, P1-S07-AC3). No Phase 2 document sets an interval for the other
local secrets; use the same 90 days (Proposed). Also rotate a secret when it leaks, when someone who knew it leaves, and
before the first real patient data.

**Due now:** the database password, the Gemini key and the bot token were shared in chat during setup (R-CRED in
[`security-review.md`](../../security/security-review.md)). They must be rotated before release R0. The old values stay in
the chat history, so treat this as a leak and follow [After a leak](#after-a-leak).

| Secret in `.env` | What it opens | Where the new value comes from | Stops working when |
|---|---|---|---|
| `DB_APP_PASSWORD` | Read and write the dev data (role `clinic_app`) | Generated here | The `alter role` statement runs |
| `DB_MIGRATOR_PASSWORD` | Change or drop every table (role `clinic_migrator`) | Generated here | As above |
| `DB_TEST_APP_PASSWORD` | The test data (role `clinic_test_app`) | Generated here | As above |
| `DB_GATEWAY_PASSWORD` | Webhook inbox (role `clinic_gateway`). The role has no password until you first start the gateway | Generated here | As above |
| `DB_OWNER_PASSWORD` | Everything in the database (role `postgres`). Nothing reads this line (D-21) | Supabase dashboard | You reset it |
| `GEMINI_API_KEY` | Model calls on our quota and bill | Google AI Studio | You delete the old key |
| `TELEGRAM_BOT_TOKEN` | Full control of the bot, including reading patients' messages | @BotFather | You get a new one; prove it in step 6 |
| `AUTH_SECRET` | Nothing by itself. It keys the hashes of sign-in names that do not exist, for lockout | Generated here | The API restarts |
| `META_APP_SECRETS`, `RAZORPAY_WEBHOOK_SECRETS` | Forged webhooks would be accepted. Only the gateway reads them | Meta App Dashboard, Razorpay Dashboard | You remove it from the list |

`AUTH_SECRET` does not sign dashboard sessions, so changing it signs nobody out. A session token is random and only its hash
is stored. To end a person's sessions, reset their password in the dashboard (**Staff accounts**).

Two more files hold passwords of staff accounts: `apps/web/.env.local` (`E2E_ADMIN_PASSWORD`,
`E2E_RECEPTIONIST_PASSWORD`) and `logs\dashboard-login.txt`, if it still exists. Change those passwords in **Staff
accounts**, update `.env.local`, and delete `logs\dashboard-login.txt`.

## Scheduled rotation

The bot and the dashboard are down for the whole procedure. Rotate everything in one run, or only the secrets you need.

### 1. Stop the system and keep the old file

```powershell
pwsh scripts/stop.ps1
Copy-Item .env .env.previous
```

Stopping first matters. If a running program keeps trying an old database password, the Supabase pooler blocks this PC's
address for up to 2 minutes, and every further try extends the block ([Supabase][circuit]). Also stop any test run.

`.env.previous` is ignored by git. It is the rollback, and step 6 uses it. Delete it in step 8.

Git worktrees can hold their own copy of `.env`. This lists the paths, not the contents:

```powershell
Get-ChildItem .claude\worktrees -Directory -ErrorAction Ignore | ForEach-Object { Join-Path $_.FullName '.env' } |
    Where-Object { Test-Path $_ }
```

Update each copy in step 8, or delete it. An old copy causes the same block.

### 2. Make the new values

Run this once for each database password and once for `AUTH_SECRET`. All values must be different.

```powershell
uv run --no-project python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Get the others from their provider:

- **Gemini:** create a new key in [Google AI Studio](https://aistudio.google.com/apikey), in the same project. Keep the old
  key until step 5 ([Google][gemini]).
- **Telegram:** send `/token` to @BotFather and choose the bot ([Telegram][telegram]).
- **Database owner:** reset it in the Supabase dashboard under **Database Settings** ([Supabase][roles]).
- **Meta and Razorpay:** see [Webhook secrets](#webhook-secrets).

Put the new values in `.env` with `notepad .env`, then clear the screen with `Clear-Host`.

### 3. Give the database roles their new passwords

```powershell
uv run --no-project python scripts/db_role_passwords.py
```

It prints one `alter role` statement each for `clinic_migrator`, `clinic_app` and `clinic_test_app`. They hold salted
hashes, not the passwords. Run all three in a new Supabase **SQL Editor** query, then delete the query. For a role whose
password you did not change, this sets the same password again, which does no harm.

The script does not cover `clinic_gateway` yet (P2-S04-T04). If you use the gateway, this asks for the new
`DB_GATEWAY_PASSWORD` without showing it and prints the same kind of statement:

```powershell
uv run --no-project python -c "import sys; sys.path.insert(0, 'scripts'); import getpass; from db_role_passwords import scram_verifier; print('alter role clinic_gateway with password ' + repr(scram_verifier(getpass.getpass('New password: '))) + ';')"
```

### 4. Check the new values

Wait 15 seconds, then run:

```powershell
uv run --no-project --with "psycopg[binary]==3.3.6" --with "google-genai==2.34.0" python scripts/check_env.py
```

Go on only when the summary says `db=PASS, telegram=PASS, gemini=PASS`. Right after a change the pooler may still compare
with the old password, so a correct new one can fail once or twice ([Supabase][cache]). Wait 2 minutes before you try
again, and do not change the password again in between.

### 5. Delete the old Gemini key

Delete it on the API keys page of Google AI Studio. Do this only after step 4 says `gemini=PASS`.

### 6. Prove that the old values are dead

This runs the same check with the old file and then puts the new file back. Paste the whole block at once.

```powershell
Move-Item .env .env.new
Copy-Item .env.previous .env
uv run --no-project --with "psycopg[binary]==3.3.6" --with "google-genai==2.34.0" python scripts/check_env.py
Move-Item .env.new .env -Force
```

If the block is interrupted, run its last line again. Otherwise `.env` keeps the old values.

Every secret you changed must say `[FAIL]`, for the right reason:

| Check | Dead | Proves nothing |
|---|---|---|
| `[db]` | `password authentication failed` for the role | A timeout, a name error, or a message that the circuit breaker is open |
| `[telegram]` | `HTTP 401` | Any other error |
| `[gemini]` | An error saying the key is not valid or not found | `429` (quota), a timeout |

`[PASS]` for a secret you changed means the old value still works. For a database role, wait 15 seconds and repeat once; if
it still passes, the SQL did not run. For Telegram, revoke the token in @BotFather; its menu lists the current command. For
Gemini, check that you deleted the right key.

Not verified, because nothing was rotated while writing this: the exact Gemini message for a deleted key, how soon a deleted
key stops, and whether `/token` alone ends the old bot token. Telegram documents `/token` for a compromised token and says
that a token can be revoked in @BotFather ([Telegram][tutorial]). This step is the proof.

The check does not cover `postgres` and `clinic_gateway`. This asks for the old password and must end with `password
authentication failed`. Replace `postgres` at the end with `clinic_gateway` for the other role.

```powershell
uv run --no-project --with "psycopg[binary]==3.3.6" python -c "import sys; sys.path.insert(0, 'scripts'); import getpass, psycopg; from check_env import load_env; e = load_env(); psycopg.connect(host=e['DB_HOST'], port=e['DB_PORT'], dbname=e['DB_NAME'], user=sys.argv[1] + '.' + e['SUPABASE_PROJECT_REF'], password=getpass.getpass('Old password: '), sslmode='require', connect_timeout=10); print('STILL WORKS')" postgres
```

`AUTH_SECRET` is not a login, so there is nothing to try. The old value is gone once the API has restarted.

### 7. Start again

Wait 2 minutes, because step 6 made failed logins on purpose. Then:

```powershell
pwsh scripts/start.ps1 -WebPort 3100
```

It returns only when the API reaches the database, the dashboard answers and the bot's scheduler has run. Sign in to the
dashboard and send the bot one message.

### 8. Finish

```powershell
Remove-Item .env.previous
```

Update or delete the worktree copies from step 1. Save the new values in the password manager if you use one. Then fill in
the [record](#record).

## Webhook secrets

Only the gateway reads these, and it takes no provider traffic yet (P4-S04-T02). Each variable holds one or two values,
`<current>,<previous>`, so no webhook is lost during a rotation:

1. Create the new secret at the provider: **Meta**, App Dashboard, Basic Settings ([Meta][meta]); **Razorpay**, the webhook's
   settings in the dashboard. Not verified: whether Meta still signs with the old secret after a reset.
2. Set the variable to `<new>,<old>` and restart the gateway at once. Deliveries signed with the new secret are refused until
   then; the provider sends them again.
3. Remove the old value when the provider has stopped using it, and restart. Meta repeats a failed delivery for up to 7 days
   (backend LLD 7.6). Razorpay signs repeated deliveries of older events with the old secret ([Razorpay][razorpay]); wait
   until none are left.

After a leak, skip the second value: set only the new one. Deliveries signed with the old secret are then refused, which is
the point.

The gateway refuses to start (exit 78) when a value is shorter than 32 characters, is a template placeholder, or when there
are more than two. The message names the variable, never the value.

## After a leak

The [leaked secret runbook](../../security/runbooks/secret-leak.md) says what to do around the rotation: who could have seen
the secret, how to look for its use, and what to do with the commit.

A secret counts as leaked when it was in a chat, a commit, a ticket, a screenshot, a shared log or a lost PC. Rotate it at
once (Security Architecture 12.8). Removing the message or the commit is not enough, because copies remain.

1. **Declare.** Tell the security lead and record the time. A leaked secret without signs of use is Sev 2; with signs of use it
   is Sev 1 ([severity matrix](../incident-response.md#severity-matrix)). If patient data may have been read, flag a possible
   breach: the 6-hour clock runs from the time you noticed.
2. **Stop and keep the evidence.** `start.ps1` overwrites the logs, so copy them first:

   ```powershell
   pwsh scripts/stop.ps1
   $evidence = "logs\incident-$(Get-Date -Format yyyyMMdd-HHmm)"
   New-Item -ItemType Directory $evidence | Out-Null
   Copy-Item logs\*.log $evidence
   Get-FileHash "$evidence\*.log" | Export-Csv "$evidence\sha256.csv"
   ```

3. **Rotate what leaked, without overlap.** Follow the scheduled steps with these changes:
   - **The whole `.env` leaked:** rotate every secret in the table.
   - **Gemini:** delete the old key first, then create the new one. The bot answers with its fallback until you finish.
   - **Telegram:** get the new token first of all. Whoever holds the old one can read patients' messages.
   - **Database:** a new password does not end connections that are already open. Right after step 3, run this in the SQL
     Editor for each changed role:

     ```sql
     select pg_terminate_backend(pid) from pg_stat_activity where usename = 'clinic_app';
     ```

     Not verified: that the SQL Editor's role may end these connections on this project. If it is refused, ask Supabase
     support, and block new logins meanwhile with `alter role clinic_app nologin;` (undo with `login`).
4. **Prove that the old value is dead** (step 6). Do not skip it. The security lead checks the result.
5. **Look for use of the old value,** from the time it leaked:
   - Database: sign-ins you do not recognise in the Supabase logs (pooler and Postgres). Not verified: which of them show the
     client's address on this project. If `DB_APP_PASSWORD` or a stronger one leaked,
     look for staff accounts you do not know in **Staff accounts**, deactivate them, and reset every staff password, which also
     ends their sessions.
   - Gemini: usage and billing of the project in Google AI Studio.
   - Telegram: `telegram_handler_error` lines that name `Conflict` in the copied `bot.out.log`. They mean that another
     program was reading the bot's updates at the same time; rule out a second copy of our own bot first.
6. **Close.** Start the system, finish the record, and add an entry to the
   [vulnerability register](../../security/vulnerability-register.md) if the leak came from a weakness that still exists.

## Rollback

Use this only after a scheduled rotation, when the new value does not work and the old one has not leaked.

| Secret | How to go back |
|---|---|
| Database role passwords | `Copy-Item .env.previous .env -Force`, then steps 3 and 4. This sets the old passwords again |
| Database owner | Reset it again in the Supabase dashboard |
| Gemini key | Before step 5: put the old key back in `.env`. After step 5 it is gone; create another one |
| Telegram token | Not possible. Send `/token` again and use that one |
| `AUTH_SECRET` | Put the old value back and restart the API: `pwsh scripts/restart.ps1 -Part api` |
| Webhook secrets | The old value is still second in the list, so nothing stops. Fix the first value and restart the gateway |

If the system does not start, read `logs\api.err.log` and `logs\api.out.log`. A missing or malformed variable is named there,
never its value.

## Record

Write one line per rotation. After a leak it goes into the incident record; where scheduled rotations are recorded is not
decided yet. No values, not even parts of them.

| Date and time (UTC) | Secrets (names) | Why | Run by | New works (step 4) | Old is dead (step 6) | Checked by |
|---|---|---|---|---|---|---|
| `<yyyy-mm-dd hh:mm>` | `<DB_APP_PASSWORD, ...>` | Scheduled, or the incident ID | `<role>` | Yes / no | Yes / no | `<role>` |

## When the cloud work starts

**Not in use yet.** There are no AWS accounts (decision of 15 December 2026). This section applies after P1-S07-T01 (secrets in
AWS Secrets Manager) and P1-S07-T02 (automatic rotation) are built, and those tasks must complete it.

| Part | Plan |
|---|---|
| Where secrets live | AWS Secrets Manager, one set per environment and process. No `.env` file in any hosted environment |
| Schedule | Database role passwords every 90 days, by a job (Proposed). The old password stops working within 1 hour and no readiness check fails (P1-S07-AC3) |
| How a process gets a new value | Only at start, so every rotation ends with a rolling restart (backend LLD 6.11) |
| Provider secrets with two values | `<current>,<previous>` as in [Webhook secrets](#webhook-secrets). Cognito app clients hold two secrets (Security Architecture 12.8) |
| Not local any more | `GEMINI_API_KEY` is replaced by Vertex AI without a key, and bot tokens move to the database, one per tenant |

The commands exist in AWS CLI 2; the names in angle brackets do not exist yet:

```powershell
aws secretsmanager rotate-secret --secret-id <secret> --rotate-immediately
aws secretsmanager describe-secret --secret-id <secret>   # which version is AWSCURRENT and which is AWSPREVIOUS
aws ecs update-service --cluster <cluster> --service <service> --force-new-deployment
```

Rollback moves the `AWSCURRENT` label back to the earlier version and restarts the service. The old password must also be set
on the database role again, because a role has only one password:

```powershell
aws secretsmanager update-secret-version-stage --secret-id <secret> --version-stage AWSCURRENT `
    --move-to-version-id <old-version> --remove-from-version-id <new-version>
```

**Open for P1-S07-T02.** A role has one password, so tasks that still hold the old one cannot open new connections until they
restart, and a readiness check could fail. Supabase recommends a second role with the new password and moving the clients to it
([Supabase][cache]). The task must choose between that and a faster restart.

[circuit]: https://supabase.com/docs/guides/troubleshooting/supavisor-error-circuit-breaker-open-after-password-rotation-0fdb72
[cache]: https://supabase.com/docs/guides/troubleshooting/supavisor-error-password-authentication-failed-after-password-rotation
[roles]: https://supabase.com/docs/guides/database/postgres/roles
[gemini]: https://aistudio.google.com/docs/api-key
[telegram]: https://core.telegram.org/bots/features
[tutorial]: https://core.telegram.org/bots/tutorial
[meta]: https://developers.facebook.com/docs/development/create-an-app/app-dashboard/basic-settings
[razorpay]: https://razorpay.com/docs/webhooks/validate-test
