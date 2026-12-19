# Setup Guide: Clinic Appointment Booking Agent

This guide takes you from an empty Windows PC to a fully working system: the Telegram bot that patients chat
with, the staff dashboard in the browser, and the database behind both. You don't need to know anything
about the project. Do the parts in order and don't skip a step. Each step says what you should see when it
worked.

Plan for a few hours the first time. Most of it is waiting for installs and creating free online accounts.

> **Words in `this style`** are things you type or copy exactly. Grey boxes hold commands: copy each line into
> PowerShell and press Enter. Lines starting with `#` inside a box are comments; you don't need to type them.

## Contents

1. [What you are setting up](#1-what-you-are-setting-up)
2. [Accounts you need](#2-accounts-you-need)
3. [Install the software](#3-install-the-software)
4. [Download the code](#4-download-the-code)
5. [Create the Telegram bot](#5-create-the-telegram-bot)
6. [Create the Gemini API key](#6-create-the-gemini-api-key)
7. [Create the Supabase database](#7-create-the-supabase-database)
8. [Create the backend settings file (`.env`)](#8-create-the-backend-settings-file-env)
9. [Create the dashboard settings file (`apps/web/.env.local`)](#9-create-the-dashboard-settings-file-appswebenvlocal)
10. [Prepare the database (one time)](#10-prepare-the-database-one-time)
11. [Install the dashboard](#11-install-the-dashboard)
12. [Start the whole system](#12-start-the-whole-system)
13. [Use it for the first time](#13-use-it-for-the-first-time)
14. [Stop, restart and everyday use](#14-stop-restart-and-everyday-use)
15. [Run the tests (optional, for developers)](#15-run-the-tests-optional-for-developers)
16. [Troubleshooting](#16-troubleshooting)
17. [Keep it safe](#17-keep-it-safe)
18. [Appendix A: command cheat sheet](#appendix-a-command-cheat-sheet)
19. [Appendix B: macOS and Linux](#appendix-b-macos-and-linux-not-verified)
20. [Appendix C: where to read more](#appendix-c-where-to-read-more)

---

## 1. What you are setting up

Three programs run on your PC. Three online services do the rest.

```mermaid
flowchart LR
  P[Patient on Telegram] --> T[Telegram servers]
  T <--> B[Bot program on your PC]
  B --> G[Google Gemini AI]
  B --> D[(Supabase database)]
  S[Staff in a browser] --> W[Dashboard on your PC]
  W --> A[Staff API on your PC]
  A --> D
```

| Part | What it is | Where it runs |
|---|---|---|
| **Telegram bot** | Talks to patients: registration, finding doctors, booking, rescheduling, cancelling, clinic questions, reminders | Your PC (Python). It asks Telegram for new messages every few seconds ("long polling"), so you don't need a public web address |
| **Staff API** | The backend the dashboard uses (sign-in, schedules, bookings, settings) | Your PC (Python, FastAPI), on `http://127.0.0.1:8000` |
| **Dashboard** | The website staff use: today's appointments, booking, doctors, settings, staff accounts | Your PC (Node.js, Next.js), on `http://localhost:3000` |
| **Supabase** | The PostgreSQL database that stores doctors, patients and appointments | Online (free plan) |
| **Telegram** | Delivers messages between patients and your bot | Online (free) |
| **Google Gemini** | The AI model that understands what patients write | Online (free tier) |

Folders in the code:

| Folder | Contents |
|---|---|
| `apps/backend` | Python code: bot, staff API, AI agent, database models, migrations, tests. The list of Python packages is here too: `pyproject.toml` and `uv.lock` (for uv), `requirements.txt` and `requirements-dev.txt` (for pip) |
| `apps/web` | Dashboard code (Next.js) |
| `infrastructure/db` | One-time SQL that prepares the database |
| `scripts` | One-command start, stop and restart scripts, plus setup helpers |
| `docs` | Design documents, API contract, runbook, test reports, this guide |
| `logs` | Created when you start the system: log files of each program |

---

## 2. Accounts you need

All free. Create them before you start, or when the guide asks.

| Account | Why | Where |
|---|---|---|
| **Telegram** | To create the bot and to chat with it as a patient | Telegram app on your phone ([telegram.org](https://telegram.org)) |
| **Google account** | To create a Gemini API key | [aistudio.google.com](https://aistudio.google.com) |
| **Supabase** | The database | [supabase.com](https://supabase.com) (sign up with GitHub or email) |

You do **not** need a GitHub account: the code is public.

> Use your **own** accounts. Don't ask the previous owner for their keys or their `.env` file. Each person
> who runs the project needs their own bot, database and AI key.

---

## 3. Install the software

This guide is for **Windows 10 or 11**. The start and stop scripts only work on Windows. For macOS or Linux see
[Appendix B](#appendix-b-macos-and-linux-not-verified).

### 3.1 Open PowerShell

Press the Windows key, type `PowerShell`, and open **Windows PowerShell** (for the first installs) or
**Terminal**.

### 3.2 Install the tools with winget

`winget` is the Windows package installer; it comes with Windows 11 and recent Windows 10. Run these one at
a time and accept any prompts:

```powershell
winget install --id Git.Git -e
winget install --id Microsoft.PowerShell -e
winget install --id=astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e --version 24.22.1
```

| Tool | What it is for |
|---|---|
| Git | Downloads the code |
| PowerShell 7 (`pwsh`) | Runs the project's scripts (they need PowerShell 7, not the old Windows PowerShell 5) |
| uv | Installs Python and the backend's Python packages (pip also works for the packages, see step 10.4) |
| Node.js 24 (includes npm) | Builds and runs the dashboard |

Why Node.js **24**: the project is tested with Node 24 (the automatic checks on GitHub use 24.22.2). Node 22.22.2
or newer, or Node 26, also meet every version rule in the project, but they were not tested.

If `winget` is missing, install from the websites instead: [git-scm.com](https://git-scm.com/downloads),
[PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-windows),
[uv](https://docs.astral.sh/uv/getting-started/installation/) (PowerShell installer:
`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`) and
[Node.js](https://nodejs.org/en/download) (choose version 24).

### 3.3 Close the window and open PowerShell 7

New programs are only found by **new** windows. Close PowerShell, then open **PowerShell 7** (search for
`pwsh` in the Start menu). Use PowerShell 7 for the rest of this guide.

### 3.4 Install Python 3.14 (through uv)

```powershell
uv python install 3.14
```

### 3.5 Check everything is installed

```powershell
git --version
pwsh --version
uv --version
node --version
npm --version
uv python find 3.14
```

Each line must print a version (or, for the last one, a path to `python.exe`). Versions the project was
tested with:

| Tool | Tested version | Minimum |
|---|---|---|
| Python | 3.14.3 (dev PC), 3.14.4 (GitHub checks) | 3.14 |
| uv | 0.10.7 (dev PC), 0.13.7 (GitHub checks) | 0.10 |
| Node.js | 24.13.0 (dev PC), 24.22.2 (GitHub checks) | 22 (`package.json`) |
| PowerShell | 7.6 | 7 |
| Git | 2.53 | any recent |

Optional but helpful: [Visual Studio Code](https://code.visualstudio.com) to read and edit files.

---

## 4. Download the code

Use a folder **without spaces** in its path, for example `C:\Projects`:

```powershell
New-Item -ItemType Directory -Force C:\Projects
Set-Location C:\Projects
git clone https://github.com/armankhan1999/Clinic_Appointment_System_AI.git
Set-Location Clinic_Appointment_System_AI
```

You are now in the **project root**. Every command in this guide starts from here unless it says otherwise.
If you open a new PowerShell window later, go back with `Set-Location C:\Projects\Clinic_Appointment_System_AI`.

> Use `git clone`, not GitHub's "Download ZIP". Windows marks files from a downloaded ZIP as "from the
> internet", and PowerShell then refuses to run the project's scripts (see
> [Troubleshooting](#16-troubleshooting)).

---

## 5. Create the Telegram bot

1. In Telegram, search for **@BotFather** (the official bot with a blue tick) and open it.
2. Send `/newbot`.
3. BotFather asks for a **name**. This is what patients see, for example `Demo Clinic Assistant`. You can change it later.
4. BotFather asks for a **username**. It must end in `bot` (for example `democlinic_booking_bot`), use only Latin
   letters, numbers and underscores, be 5 to 32 characters, and not be taken already. **It can't be changed
   later.**
5. BotFather replies with a **token** that looks like `110201543:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw`. Copy it into
   a temporary Notepad window. You will put it in `.env` in step 8.

Keep the token secret: anyone who has it controls your bot. If it leaks, send `/token` to BotFather to get a new
one, and put the new one in `.env`.

> **One bot token = one running copy.** Never run the bot on two PCs with the same token. Telegram gives
> messages to only one of them, and the bot log shows a `Conflict` error.

---

## 6. Create the Gemini API key

1. Open [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and sign in with your Google account.
2. Accept the terms if asked. Google creates a default Google Cloud project for new users.
3. Click **Create API key** and copy the key into your temporary Notepad window.

Good to know:

- **Free-tier limits are per Google Cloud project, not per key**, and the daily limit resets at **midnight
  Pacific time** (Google's [rate limits page](https://ai.google.dev/gemini-api/docs/rate-limits)). The project
  uses the model `gemini-3.5-flash-lite`. In this project's testing its free tier allowed 500 requests a day
  (check your current limit in AI Studio). One patient message can need several model calls.
- When the daily limit is used up, the bot still answers, but only with a short "try again later" message and
  the clinic phone number.
- The free tier may let Google use what is sent to improve its products, so **use only test data**, never real
  patient details. The bot never sends the patient's name or phone number to the model.

---

## 7. Create the Supabase database

### 7.1 Create the project

1. Sign in at [supabase.com/dashboard](https://supabase.com/dashboard).
2. Create a new project. Supabase asks for an organization first; create one if you don't have one yet.
3. **Name:** for example `clinic`.
4. **Database password:** type a strong password, or use the generate option if the form offers one, and copy
   it into your Notepad window. This is the database owner (`postgres`) password. The app doesn't need it, but
   keep it safe.
5. **Region:** choose the one **closest to the PC** that will run the bot (for India, Mumbai / `ap-south-1`).
   A far-away database makes every action slower: the original setup used Paris (`eu-west-3`) from India, and
   a booking in the dashboard took about 6 seconds.
6. Leave the other options at their defaults and create the project. Wait until it is ready (a few minutes).

### 7.2 Write down four values

| Value | Where to find it | Example |
|---|---|---|
| **Project ref** | In the browser address bar: `https://supabase.com/dashboard/project/<project-ref>` | `abcdefghijklmnopqrst` (20 letters) |
| **Pooler host** | Click **Connect** at the top of the project page and choose **Session pooler**. You get a string like `postgresql://postgres.abcdefghijklmnopqrst:[YOUR-PASSWORD]@aws-1-ap-south-1.pooler.supabase.com:5432/postgres`. The host is the part between `@` and `:5432` | `aws-1-ap-south-1.pooler.supabase.com` |
| **Port** | Same string, after the host | `5432` |
| **Database name** | Same string, at the end | `postgres` |

Use the **Session pooler** host, not the "Direct connection" host (`db.<ref>.supabase.co`). The direct host
only works on networks with IPv6, so it fails on most home and office connections.

### 7.3 Download the SSL certificate (recommended)

The certificate lets the app check that it is really talking to Supabase.

1. Open the project's **Database Settings** page:
   `https://supabase.com/dashboard/project/<project-ref>/database/settings` (put your project ref in the address).
2. In the **SSL Configuration** section, download the certificate. You get a file called `prod-ca-2021.crt`.
3. Move it to a fixed place, for example `C:\Projects\certs\prod-ca-2021.crt`. You will put this **full path**
   in `.env`.

Without the certificate the connection is still encrypted, but the server's identity is not checked. The logs
then show a `db_tls_unverified` warning. The certificate is **required** if you ever set `ENV=production`.

### 7.4 About the free plan

Supabase **pauses free projects that have little database activity for 7 days**, and emails a warning about a week
before. To restore one, open the dashboard, select the project and click **Resume project**; this works for up
to 90 days after the pause ([Supabase docs](https://supabase.com/docs/guides/platform/free-project-pausing)).
While the project is paused, the bot and dashboard can't reach the database.

---

## 8. Create the backend settings file (`.env`)

All backend settings live in one file, `.env`, in the **project root**. The bot, the API, the scripts and the
tests all read it. It holds passwords, so it is never uploaded to GitHub (`.gitignore` excludes it).

### 8.1 Copy the template

```powershell
Copy-Item .env.example .env
```

### 8.2 Make four random secrets

Run this command **four times**. Each run prints a new 43-character random string:

```powershell
uv run --no-project python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Use one for each of: `DB_MIGRATOR_PASSWORD`, `DB_APP_PASSWORD`, `DB_TEST_APP_PASSWORD` and `AUTH_SECRET`.
**All four must be different.** The three database passwords must be at least 32 characters and use only
letters, digits, `-` and `_`. This command makes exactly that. The setup script in step 10.2 refuses anything
else.

### 8.3 Fill in the file

```powershell
notepad .env
```

Replace every placeholder. When you are done, the file should look like this (with **your** values):

```dotenv
ENV=development

SUPABASE_PROJECT_REF=abcdefghijklmnopqrst
DB_HOST=aws-1-ap-south-1.pooler.supabase.com
DB_PORT=5432
DB_NAME=postgres
DB_OWNER_PASSWORD=the-database-password-from-step-7.1
DB_MIGRATOR_PASSWORD=first-43-character-random-string
DB_APP_PASSWORD=second-43-character-random-string
DB_TEST_APP_PASSWORD=third-43-character-random-string
DB_SCHEMA=clinic
DB_TEST_SCHEMA=clinic_test
DB_SSL_ROOT_CERT=C:\Projects\certs\prod-ca-2021.crt

TELEGRAM_BOT_TOKEN=110201543:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw

GEMINI_API_KEY=your-gemini-key

AUTH_SECRET=fourth-43-character-random-string
API_PORT=8000

CLINIC_TIMEZONE=Asia/Kolkata
```

Rules for this file:

- One `NAME=value` per line, with **no spaces around `=`** and **no quotes**.
- Comments (`# ...`) go on their own line, never after a value.
- Save it as UTF-8. Notepad's default is fine.

### 8.4 Every setting explained

| Setting | Required? | What to put | Default |
|---|---|---|---|
| `ENV` | yes | `development`. (`test` is used by the GitHub checks. `production` refuses to start without the SSL certificate.) | `development` |
| `SUPABASE_PROJECT_REF` | yes | Project ref from step 7.2. The app logs in as `<role>.<project-ref>`, which is how Supabase's pooler knows your project | none |
| `DB_HOST` | yes | Session pooler host from step 7.2 | none |
| `DB_PORT` | yes | `5432` (session pooler) | `5432` |
| `DB_NAME` | yes | `postgres` | `postgres` |
| `DB_OWNER_PASSWORD` | no | The Supabase database password from step 7.1. Nothing reads it; it is only a place to keep it | none |
| `DB_MIGRATOR_PASSWORD` | yes | Random string #1. Password of `clinic_migrator`, the role that creates the tables | none |
| `DB_APP_PASSWORD` | yes | Random string #2. Password of `clinic_app`, the role the bot and API use | none |
| `DB_TEST_APP_PASSWORD` | yes | Random string #3. Password of `clinic_test_app`, the role the tests use | none |
| `DB_SCHEMA` | yes | `clinic`. **Don't change it**: the SQL in step 10.1 creates exactly this schema | `clinic` |
| `DB_TEST_SCHEMA` | yes | `clinic_test`. **Don't change it**, for the same reason. Tests delete everything in this schema, so it must differ from `DB_SCHEMA` | `clinic_test` |
| `DB_SSL_ROOT_CERT` | recommended | **Full** path to `prod-ca-2021.crt` (step 7.3). Use a full path such as `C:\Projects\certs\prod-ca-2021.crt`: a short path like `certs\prod-ca-2021.crt` is looked up from the folder each program runs in, and the bot and API run in `apps\backend`. Remove the line (or start it with `#`) if you have no certificate | not set |
| `DB_SSL` | no | Leave it out. `auto` always encrypts. `disable` is only for the throwaway database in the GitHub checks and is refused in production | `auto` |
| `TELEGRAM_BOT_TOKEN` | yes | Token from step 5 | none |
| `GEMINI_API_KEY` | yes | Key from step 6 | none |
| `LLM_TIMEOUT_SECONDS` | no | Seconds one AI call may take before it is retried once, if the model table's own limit is too short for your connection | not set (the table's `8`) |
| `AGENT_TURN_BUDGET_SECONDS` | no | Seconds a whole reply may take. Must be at least as long as one AI call | `25` |
| `AUTH_SECRET` | yes | Random string #4 (at least 32 characters). Protects staff sign-in lockout data | none |
| `API_PORT` | yes | Port of the staff API. Use `8000`, or another number from 1024 to 65535 if 8000 is taken | `8000` |
| `LOG_LEVEL` | no | `INFO`, or `DEBUG` for more detail | `INFO` |
| `CLINIC_TIMEZONE` | yes | The clinic's time zone in IANA format, for example `Asia/Kolkata`, `Europe/London` or `America/New_York`. It is written into the clinic settings once, in step 10.6; after that, change it in the dashboard | none |

The clinic's name, phone number, address, emergency number and opening hours are **not** in `.env`. They come
from the demo data (step 10.6) and you change them in the dashboard (**Clinic settings**).

---

## 9. Create the dashboard settings file (`apps/web/.env.local`)

**If you only use the start script (step 12), you can skip this step.** The script reads `API_PORT` from the
root `.env` and passes it to the dashboard.

You need `apps/web/.env.local` only to run the dashboard by hand (`npm run dev`) or to run its end-to-end
tests:

```powershell
Copy-Item apps/web/.env.example apps/web/.env.local
notepad apps/web/.env.local
```

| Setting | When needed | What to put |
|---|---|---|
| `API_PORT` | running the dashboard by hand | **The same number as `API_PORT` in the root `.env`.** The dashboard forwards every `/api/v1/...` request to `http://127.0.0.1:<API_PORT>`. This number is built into the dashboard, so rebuild after changing it |
| `E2E_BASE_URL` | end-to-end tests | Dashboard address, `http://localhost:3000` |
| `E2E_EXPECT_TIMEOUT_MS` | end-to-end tests | `5000`; raise up to `15000` if the database is far away |
| `E2E_TEST_TIMEOUT_MS` | end-to-end tests | `30000`; raise up to `90000` if the database is far away |
| `E2E_ADMIN_USERNAME`, `E2E_ADMIN_PASSWORD` | end-to-end tests | An **admin** staff account you create for testing (step 13.2) |
| `E2E_RECEPTIONIST_USERNAME`, `E2E_RECEPTIONIST_PASSWORD` | end-to-end tests | A **receptionist** staff account you create for testing (step 13.2) |

Like `.env`, this file is never uploaded to GitHub.

---

## 10. Prepare the database (one time)

This creates the restricted database users ("roles"), the schemas (`clinic` for the app and `platform` for the
tenant catalog, each with a `_test` twin for tests), the tables, demo data and your first admin login.

### 10.1 Create the roles and schemas (Supabase SQL Editor)

1. Open the SQL file in Notepad and copy all of it:
   ```powershell
   notepad infrastructure\db\bootstrap.sql
   ```
2. In Supabase, open **SQL Editor** (left sidebar) and start a new query.
3. Paste the SQL and click **Run**. You should get a success message without errors. If the editor warns about
   the query and asks you to confirm, confirm. The file only creates the extension `btree_gist`, the roles
   `clinic_migrator`, `clinic_app` and `clinic_test_app`, and the schemas `clinic` and `clinic_test`, turns
   off statement logging for those roles (Supabase keeps its logs in the EU), and it is safe to run more than
   once.
4. Do the same with `infrastructure\db\bootstrap_phase2.sql`. It creates the `platform` schema (the tenant
   catalog, with no patient data) and its test twin `platform_test`, and the roles `clinic_gateway`,
   `clinic_platform_ops` and `clinic_maintenance` with their `clinic_test_...` twins. These roles get no
   password until a program uses them. It is also safe to run more than once.

### 10.2 Give the roles their passwords

From the project root:

```powershell
uv run --no-project python scripts/db_role_passwords.py
```

It prints three lines like this (the long part after `SCRAM-SHA-256$` differs every time):

```sql
alter role clinic_migrator with password 'SCRAM-SHA-256$4096:...';
alter role clinic_app with password 'SCRAM-SHA-256$4096:...';
alter role clinic_test_app with password 'SCRAM-SHA-256$4096:...';
```

Copy all three lines into a **new** SQL Editor query and click **Run**. These are salted hashes of the
passwords in your `.env`, so the real passwords never leave your PC. Don't share these lines. If the SQL
Editor kept the query in its list, delete it afterwards.

If the script prints `... is missing or not a generated URL-safe password; refusing`, that password in `.env`
is shorter than 32 characters or contains other characters. Make a new one with the command in step 8.2.

If you ever change one of these passwords in `.env`, run this step again.

### 10.3 Check every setting

This logs in to the database as each role, asks Telegram who your bot is, and sends one tiny test request to
Gemini. It never prints your secrets.

```powershell
uv run --no-project --with "psycopg[binary]==3.3.6" --with "google-genai==2.34.0" python scripts/check_env.py
```

The first run downloads a few packages. Expected result (your bot name, versions and IDs will differ):

```text
[db]
  TLS mode: verify-full
  [PASS] clinic_migrator: logged in as clinic_migrator; Postgres 17.x; client TLS=True; schema 'clinic' usage=True create=True; no access to n/a
  [PASS] clinic_app: logged in as clinic_app; Postgres 17.x; client TLS=True; schema 'clinic' usage=True create=False; no access to ['clinic_test']
  [PASS] clinic_test_app: logged in as clinic_test_app; Postgres 17.x; client TLS=True; schema 'clinic_test' usage=True create=False; no access to ['clinic']
[telegram]
  [PASS] bot @your_bot_username (id 1234567890) is reachable
[gemini]
  [PASS] key valid; model 'gemini-3.5-flash-lite' available; test reply: 'OK'

Summary: db=PASS, telegram=PASS, gemini=PASS
```

`TLS mode: require (set DB_SSL_ROOT_CERT for verify-full)` instead of `verify-full` just means you skipped the
certificate. Don't continue until the summary says PASS three times; [Troubleshooting](#16-troubleshooting) lists
the usual causes. You can check one part at a time by adding `db`, `telegram` or `gemini` at the end of the
command.

### 10.4 Install the backend's Python packages

The backend needs 47 Python packages (libraries), or 81 with the tools for tests and code checks. The lists are
in `apps/backend`:

| File | What it contains |
|---|---|
| `pyproject.toml` | The packages the project asks for directly, for example `fastapi>=0.162.0` |
| `uv.lock` | The exact version of every package, including the packages those packages need |
| `requirements.txt` | The same exact versions for `pip`: everything the bot, the API and the scripts need |
| `requirements-dev.txt` | `requirements.txt` plus the tools for tests, code style and security checks |

`requirements.txt` and `requirements-dev.txt` are made from `uv.lock`, so both ways below install exactly the
same versions. Choose **one**. Way A is shorter and is what the GitHub checks use.

**Way A (recommended): uv**

```powershell
Set-Location apps/backend
uv sync --locked
```

This creates the folder `apps/backend/.venv` (a "virtual environment": a private set of Python packages for
this project only) with the exact versions in `uv.lock`, including the test tools. It downloads Python 3.14 if
it is missing.

**Way B: pip with `requirements.txt`**

```powershell
Set-Location apps/backend
& (uv python find 3.14) -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps -e .
python -m pip check
```

What each line does:

1. Goes to the backend folder.
2. Creates the virtual environment `.venv` with the Python 3.14 from step 3.4.
3. Switches this window to it. The prompt now starts with `(.venv)`, and `python` means the project's Python.
   **Run this line again in every new PowerShell window** before you run backend commands.
4. Installs every package at its exact version. pip checks each download against the fingerprint ("hash")
   written in the file and refuses a file that doesn't match. If you only want to run the system and never the
   tests, use `requirements.txt` here instead.
5. Installs the project's own code (the `clinic` package), so that commands like `python -m clinic.api` work.
   `--no-deps` because line 4 already installed the packages; `-e` so code changes work without installing
   again.
6. Checks the result. It must print `No broken requirements found.`

Lines 4 and 5 take a few minutes the first time. pip may print a notice that a newer pip exists; you can ignore
it.

If you used Way B, leave out `uv run` in the backend commands from here on, with the virtual environment
active. For example, `uv run python -m alembic -x schema=clinic upgrade head` becomes
`python -m alembic -x schema=clinic upgrade head`. The commands that start with `uv run --no-project` (steps 8.2,
10.2 and 10.3) stay as they are: they don't use the project's packages.

The start script (step 12) works after either way. It starts the API and the bot with `uv run`, which uses the
same `.venv`. The first time, `uv run` brings `.venv` exactly in line with `uv.lock`, so it may print
`Uninstalled ...` and `Installed ...` lines (for example the test tools, if you installed only
`requirements.txt`). That is expected.

### 10.5 Create the tables

Still in `apps/backend`. There are two migration histories: `platform` (the tenant catalog) and `tenant` (the
clinic tables). Run the platform one first:

```powershell
uv run python -m alembic --name platform -x schema_set=dev upgrade head
uv run python -m alembic --name tenant -x schema_set=dev upgrade head
uv run python -m alembic --name platform -x schema_set=test upgrade head
uv run python -m alembic --name tenant -x schema_set=test upgrade head
```

The platform commands print `Running upgrade` up to revision `p001`, the tenant commands up to `0003`. To check
later, run `uv run python -m alembic --name tenant -x schema_set=dev current` (it should print `0003 (head)`)
and the same with `--name platform` (`p001 (head)`). The older form `uv run python -m alembic -x schema=clinic
upgrade head` still works and runs the tenant history.

### 10.6 Load the demo clinic

```powershell
uv run python scripts/seed.py --target dev
```

Expected: `Seeded schema 'clinic' as clinic_app.` All demo data is made up:

- Clinic settings: "Demo Family Clinic", a fictional phone number, a Bengaluru address, emergency number `112`,
  and the time zone from `CLINIC_TIMEZONE`.
- Three doctors with weekly hours: Dr. Meera Iyer (General Physician, Monday to Saturday), Dr. Arjun Menon
  (Paediatrician, Monday, Wednesday and Friday) and Dr. Kavya Rao (Dermatologist, Tuesday, Thursday and Saturday).
- Clinic answers for timings, fees, address, parking and what to bring.
- Eight demo patients with fictional US test numbers (`+1 202-555-01xx`) and appointments from the past week and
  the coming week. The demo patients have no Telegram account, so the bot can never message a real person.

Running it again is safe: it skips data that already exists. It refuses to run when `ENV=production`.

### 10.7 Create your admin login for the dashboard

```powershell
uv run python scripts/create_admin.py --target dev --username owner --display-name "Clinic Owner"
```

It asks for a password twice and shows nothing while you type. Rules:

- **Username:** 3 to 40 characters, lowercase letters, digits, `.`, `_` or `-`.
- **Password:** at least 12 characters.

Expected: `Admin 'owner' created in schema 'clinic'.` Further staff accounts are created in the dashboard
(step 13.2).

Go back to the project root:

```powershell
Set-Location ../..
```

---

## 11. Install the dashboard

```powershell
npm ci
```

Run it in the project root, not in `apps/web`: one install covers the dashboard and every other web app.
`npm ci` installs the exact versions in `package-lock.json`, which takes a few minutes. At the end npm may print
a line about vulnerabilities and suggest `npm audit fix`. **Don't run `npm audit fix`**: it changes the tested
versions. On a fresh copy (17 Nov 2026), `npm audit` listed 7 moderate issues, all in development tools. The
check that matters, `npm audit --omit=dev --audit-level=high` (the packages the running dashboard uses), found
0. The GitHub checks run that same command on every change.

---

## 12. Start the whole system

From the project root:

```powershell
pwsh scripts/start.ps1
```

The first start builds the dashboard, which takes a few minutes. The script then starts the API, the bot and
the dashboard in the background and waits until each one answers. When it works you see something like this
(your times will differ):

```text
Building the dashboard for API port 8000 ...
api  ready after 6.2 s
web  ready after 9.8 s
bot  ready after 18.4 s

Stack up in 18.4 s.
  Dashboard: http://localhost:3000
  API:       http://127.0.0.1:8000 (health: /healthz, readiness: /readyz)
  Bot:       long polling, reminder jobs every 5 min
  Worker:    outbox relay and queue handlers, clinic notices (health: http://127.0.0.1:8082/readyz)
  Scheduler: recurring jobs (health: http://127.0.0.1:8083/readyz)
  Stop with: pwsh scripts/stop.ps1
```

The bot counts as "ready" when its reminder scheduler has run once, about 15 seconds after it starts. If
something isn't ready within 2 minutes, the script stops everything it started and names the part that failed.
Read `logs\<part>.err.log` and `logs\<part>.out.log` for that part.

Options:

| Command | What it does |
|---|---|
| `pwsh scripts/start.ps1` | API + bot + dashboard on port 3000 |
| `pwsh scripts/start.ps1 -WebPort 3100` | Same, with the dashboard on port 3100 (when 3000 is taken) |
| `pwsh scripts/start.ps1 -NoBot` | API + dashboard only: no Telegram, no reminders |
| `pwsh scripts/start.ps1 -Rebuild` | Rebuild the dashboard first (after pulling new code) |
| `pwsh scripts/start.ps1 -Dev` | Developer mode: the dashboard runs `next dev` and shows code changes at once |

If port 8000 is taken, change `API_PORT` in `.env` (for example to `8010`). The script notices the change and
rebuilds the dashboard by itself.

### Alternative: start each part by hand

Use three PowerShell 7 windows, each starting in the project root. The dashboard takes `API_PORT` from
`apps/web/.env.local` (step 9), or uses `8000` when that file doesn't set it. Either way it must match
`API_PORT` in the root `.env`.

```powershell
# Window 1: staff API
Set-Location apps/backend
uv run python -m clinic.api

# Window 2: Telegram bot
Set-Location apps/backend
uv run python -m clinic.bot

# Window 3: dashboard (development mode)
Set-Location apps/web
npm run dev
```

Stop each part with `Ctrl+C` in its window. For a production-style dashboard use `npm run build` and then
`npm run start` instead of `npm run dev`.

---

## 13. Use it for the first time

### 13.1 Check the API

```powershell
Invoke-RestMethod http://127.0.0.1:8000/healthz
Invoke-RestMethod http://127.0.0.1:8000/readyz
```

Expected: `status` is `ok` for the first and `ready` for the second. `ready` means the API reached the database.
Use your own port if you changed `API_PORT`.

### 13.2 Sign in to the dashboard

1. Open [http://localhost:3000](http://localhost:3000) (or your `-WebPort`). You are sent to the sign-in page.
2. Sign in with the admin username and password from step 10.7.
3. You land on **Today**: today's appointments in the clinic's time zone, with arrows for the previous and next
   day, and an attention panel for things staff must handle.

Screens in the left menu:

| Screen | Who sees it | What it is for |
|---|---|---|
| Today | everyone | Day schedule; mark appointments completed or no-show, cancel them; attention panel (patients asking for staff, emergency alerts, patients to call) |
| Book appointment | everyone | Book for a patient by phone number |
| Doctors and hours | admin | Doctors, weekly hours, leave days |
| Clinic answers | admin | The answers the bot gives (timings, fees, address, ...) |
| Weekly numbers | admin | Bookings (Telegram and front desk), cancellations, completed and no-show per doctor |
| Activity log | admin | Who changed what, and when |
| Staff accounts | admin | Add receptionists or admins, reset passwords |
| Clinic settings | admin | Clinic name, phone, address, front desk hours, emergency number and phrases, booking limits, time zone |

Do these two things now:

- **Clinic settings:** replace the demo name, phone and address with your clinic's details, or keep them for a demo.
  Patients see these in the bot.
- **Staff accounts → Add staff account:** create a receptionist login for front-desk staff.

Staff sessions end after 60 minutes without activity and after 12 hours in total. After 10 sign-in attempts in
a minute from one computer, further attempts are refused for a short time.

### 13.3 Chat with the bot as a patient

1. In Telegram, open your bot: search for its username, or open `https://t.me/<your_bot_username>`.
2. Press **Start** (or send `/start`). The bot welcomes you and asks for consent to store your name, phone number
   and appointments. Tap **I agree**.
3. Tap **Share phone number** and confirm. The bot links your number to this chat.
4. Type your full name. The bot replies `Thanks, <name>! You're registered.`
5. Now just write normally, for example:
   - `Which doctors do you have?`
   - `I want to see the general physician tomorrow morning`
   - `What are your fees?` or `Where is the clinic?`
   - `Show my appointments`, `Move my appointment to Friday`, `Cancel my appointment`
6. Before the bot books, moves or cancels anything, it asks you to confirm.

Commands: `/start` starts or restarts, and `/deletemydata` deletes your data and cancels your upcoming
appointments. The bot only answers in private chats.

Messages that mention an emergency (for example "chest pain") get the emergency number straight away, without
the AI, and staff see an alert on the Today screen. The bot never gives medical advice.

### 13.4 See the booking in the dashboard

In **Today**, use the next-day arrow to go to the date you booked. Your appointment is in the list.

### 13.5 Reminders

While the bot runs, it checks for reminders every 5 minutes and sends one about **24 hours** and one about
**2 hours** before each appointment. A reminder whose time had already passed when the booking was made is
skipped. If a message can't be delivered after 3 attempts, the appointment is flagged "Needs a call" on the
Today screen. Reminders only go out while the bot is running.

---

## 14. Stop, restart and everyday use

```powershell
pwsh scripts/stop.ps1               # stops everything start.ps1 started
pwsh scripts/start.ps1              # start again (for example after restarting the PC)
pwsh scripts/restart.ps1 -Part api  # restart only the API after backend code changes
pwsh scripts/restart.ps1 -Part bot  # restart only the bot
```

- Nothing starts by itself after a PC restart. Run `start.ps1` again.
- Logs are in `logs\`: `api.out.log`, `bot.out.log` and `web.out.log` (JSON lines), plus `.err.log` files.
  They never contain chat text, names, phone numbers or secrets. The meaning of each warning is in
  [`docs/operations/runbook.md`](operations/runbook.md#log-events-worth-watching).
- `logs\stack.pids` records what is running. If the PC restarted or was switched off while the system was
  running, `start.ps1` refuses to start because this file still exists. Nothing from the old run can still be
  running after a restart, so delete the file with `Remove-Item logs\stack.pids` and start again. Don't use
  `stop.ps1` in this case: after a restart Windows may have given one of the old process numbers to a
  different program, and `stop.ps1` would stop that program.

### Getting new code later

```powershell
pwsh scripts/stop.ps1
git pull
Set-Location apps/backend; uv sync --locked
uv run python -m alembic --name platform -x schema_set=dev upgrade head
uv run python -m alembic --name tenant -x schema_set=dev upgrade head
uv run python -m alembic --name platform -x schema_set=test upgrade head
uv run python -m alembic --name tenant -x schema_set=test upgrade head
Set-Location ../..; npm ci
pwsh scripts/start.ps1 -Rebuild
```

If you installed the packages with pip (step 10.4, Way B), replace the `uv sync --locked` line with these two
lines, then run the `alembic` lines without `uv run`:

```powershell
Set-Location apps/backend; .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

---

## 15. Run the tests (optional, for developers)

Backend, from `apps/backend`:

```powershell
uv run ruff check                 # code style
uv run ruff format --check        # formatting
uv run mypy                       # type check
uv run python -m pytest           # unit + integration tests (use the clinic_test schema only)
uv run python -m pip_audit --skip-editable   # known vulnerabilities in packages
```

- The integration tests talk to your Supabase database, so they take time: about 26 minutes from India to a
  Paris database, and about 22 seconds next to a local database on GitHub. A nearby region is much faster.
- Tests only use the `clinic_test` schema and wipe it. They never touch the `clinic` data.
- Run one test session at a time.
- With pip (step 10.4, Way B), use the same commands without `uv run` and with `python -m` in front of the tool,
  for example `python -m ruff check`, `python -m mypy` and `python -m pytest`.

If you add, remove or upgrade a Python package (`uv add`, `uv remove`, `uv lock --upgrade`), make the pip files
again from the new `uv.lock`, in `apps/backend`. A test fails with this hint until you do:

```powershell
uv export --locked --no-dev --no-emit-project -o requirements.txt
uv export --locked --no-emit-project -o requirements-dev.txt
```

Opt-in tests that use real services and your Gemini daily quota:

```powershell
uv run python -m pytest -m live                                         # real Gemini and Telegram smoke tests
uv run python -m pytest -m eval tests/integration/test_agent_eval.py    # 38-scenario AI evaluation, about 20 minutes
```

Dashboard, from `apps/web`:

```powershell
npm run lint
npx tsc --noEmit
npm run test        # unit and component tests
npm run build
```

End-to-end browser tests (`apps/web`) need the running system (step 12), the four `E2E_*` account settings in
`apps/web/.env.local` (step 9), and one-time browser setup:

```powershell
npx playwright install chromium
npm run test:e2e
```

They write to the `clinic` schema and clean up after themselves.

Every push to GitHub runs the same backend and dashboard checks automatically (`.github/workflows/ci.yml`),
except the live, evaluation and end-to-end tests.

---

## 16. Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `uv`, `node` or `pwsh` "is not recognized" | The window was open before the install | Close PowerShell and open a new PowerShell 7 window |
| `... cannot be loaded. The file ... is not digitally signed` when running a script | The code came from a ZIP download, so Windows treats the scripts as "from the internet" | Use `git clone` (step 4), or in the project folder run `Get-ChildItem -Recurse \| Unblock-File` once |
| `Activate.ps1 cannot be loaded because running scripts is disabled on this system` (step 10.4, Way B) | The window is the old Windows PowerShell 5, which can block all scripts. PowerShell 7 allows scripts made on your PC | Use a PowerShell 7 window (step 3.3). Or skip activating and call the environment's Python by its path, for example `.\.venv\Scripts\python.exe -m pip check`. Don't change Windows security settings |
| `ModuleNotFoundError: No module named 'clinic'` (or another package name) after installing with pip | The virtual environment isn't active in this window, or line 5 of Way B was skipped | In `apps/backend` run `.\.venv\Scripts\Activate.ps1`, and if needed `python -m pip install --no-deps -e .` |
| `start.ps1`: `.env is missing` | Step 8 not done, or you are in the wrong folder | Run from the project root; create `.env` |
| `start.ps1`: `Dashboard dependencies are missing` | Step 11 not done, or done in `apps/web` | In the project root: `npm ci` |
| `start.ps1`: `The stack looks like it is already running (logs\stack.pids exists)` | It is running, or the PC restarted without `stop.ps1` | If it is running: `pwsh scripts/stop.ps1`. After a PC restart: `Remove-Item logs\stack.pids` (see step 14). Then start again |
| `start.ps1`: `Port 8000 is already in use` or `Port 3000 is already in use` | Another program uses the port | Change `API_PORT` in `.env`, or use `-WebPort 3100` |
| `start.ps1`: `The api process exited early` / `bot` / `web` | That program crashed at start | Read `logs\<part>.err.log`. The most common cause is a missing or wrong value in `.env` (the error names the setting) |
| `ValidationError ... db_ssl_root_cert ... Path does not point to a file` | `DB_SSL_ROOT_CERT` is wrong or a short (relative) path | Use the full path, for example `C:\Projects\certs\prod-ca-2021.crt` |
| `check_env`: `[FAIL] ... password authentication failed` | Step 10.2 not run, or a password in `.env` changed afterwards | Run step 10.2 again |
| `check_env` or app: `tenant/user ... not found` | Wrong pooler host for the project's region, or wrong project ref | Copy the host again from **Connect → Session pooler** and check `SUPABASE_PROJECT_REF` |
| Timeouts connecting to `db.<ref>.supabase.co` | You used the direct host (IPv6-only) | Use the Session pooler host |
| `/readyz` answers `unavailable` (503) | The API can't reach the database | Check internet access and the Supabase project status (is it paused? see 7.4) |
| `check_env`: `Telegram getMe HTTP 401` | Wrong bot token | Copy it again from BotFather or get a new one with `/token` |
| Bot log shows `Conflict` | The same bot token runs in two places | Stop the other copy. One token = one running bot |
| The bot doesn't answer at all | The bot program isn't running, or you messaged it in a group | Start with `start.ps1` (without `-NoBot`) and use a private chat |
| `check_env`: `models ['gemini-3.5-flash'] not available to this key` | Google doesn't offer that model to your key | Compare the models listed in the message with the newest file in `apps/backend/src/clinic/assistant/prompts/routing.models` |
| Every bot reply is "Sorry, I can't answer right now..." and `bot.out.log` shows `llm_unavailable` with `reason=quota_exhausted` | Gemini free-tier daily quota used up | Wait for the reset (midnight Pacific time) or use a paid tier |
| Bot replies are sometimes the "try again" message, with `llm_retry` or `agent_budget_exhausted` warnings | The free model sometimes takes longer than 8 seconds per call | Normal now and then. If it happens often, a faster or paid model is needed |
| Dashboard: "Username or password is incorrect" | Wrong username or password | Check both. After repeated failures sign-in is blocked for a while, so wait before trying again. An admin can set a new password in **Staff accounts**; for the only admin, create another one with step 10.7 |
| Dashboard pages show errors after you changed `API_PORT` | The port is built into the dashboard | `pwsh scripts/start.ps1 -Rebuild` (the script normally does this by itself) |
| `Failed to spawn ... An Application Control policy has blocked this file (os error 4551)` | A Windows security policy blocks some `.exe` launchers that Python packages install (on the original PC: `pytest.exe`, `alembic.exe`, `pip-audit.exe`, `clinic-api.exe`) | Run the tool as a Python module, as this guide already does: `uv run python -m pytest`, `uv run python -m alembic ...`, `uv run python -m clinic.api`. The same works for other tools, for example `uv run python -m ruff check` or `uv run python -m mypy` |
| `ImportError: DLL load failed ... An Application Control policy has blocked this file` | The same Windows policy blocked a file inside a Python package | On the original PC this happened once and the same command worked when run again. If it keeps happening, ask whoever manages the PC. Don't switch off Windows security features |
| Dashboard build: `Turbopack is not supported on this platform ... native bindings are not available` | The same Windows policy blocked Next.js's compiler file (`next-swc.win32-x64-msvc.node`) | See the note below this table |
| `EADDRINUSE` (port in use) after stopping, or tests failing with 401 errors | An earlier `node` or `python` process is still running | Find it: `Get-CimInstance Win32_Process -Filter "Name='node.exe' OR Name='python.exe'" \| Select-Object ProcessId, CommandLine`, and stop only that process with `Stop-Process -Id <id>` |
| The dashboard is slow (several seconds per action) | The database region is far from the PC | Create the Supabase project in the nearest region |

**Note on the Turbopack error:** Next.js's default builder (Turbopack) needs a native compiler file. When a
Windows security policy blocks that file, Next.js falls back to a slower WebAssembly compiler that only the
older builder (webpack) can use. On the original PC this happened with a fresh copy of the code. Building with
webpack worked, and `start.ps1` then served the result. Build the dashboard yourself with webpack, then tell
`start.ps1` the build is current so it doesn't rebuild with Turbopack. Replace `8000` twice if your `API_PORT`
is different:

```powershell
Set-Location apps/web
$env:API_PORT = "8000"
npx next build --webpack
Set-Content .next/clinic-api-port "8000" -NoNewline
Set-Location ../..
pwsh scripts/start.ps1
```

Repeat this after every code update or `API_PORT` change, and don't use `-Rebuild`. `-Dev` mode also uses
Turbopack, so it hits the same block.

More known issues and what each log event means: [`docs/operations/runbook.md`](operations/runbook.md).

---

## 17. Keep it safe

- **Never upload `.env` or `apps/web/.env.local`.** They are in `.gitignore`. Check with `git status` before
  every commit: neither file may appear.
- Don't paste tokens, keys or passwords into chats, tickets or screenshots. If one leaks, replace it: a new bot
  token with BotFather `/token`, a new Gemini key in AI Studio (delete the old one), and new database passwords
  in `.env` followed by step 10.2. The full steps, including how to check that the old value is dead, are in the
  [secrets rotation runbook](operations/runbooks/secrets-rotation.md).
- The free Gemini tier is for **test data only**. Before real patients use the system, move to a paid tier and
  review [`docs/security/security-review.md`](security/security-review.md) and
  [`docs/security/threat-model.md`](security/threat-model.md).
- The staff API only listens on `127.0.0.1` (this PC). The dashboard is the only way in, and every request needs a
  signed-in staff session.
- The dashboard itself listens on every network connection of the PC, so other devices on the same network
  can open its sign-in page at `http://<this PC's IP address>:3000`. If Windows asks whether Node.js may use
  networks, allow only private networks, or deny it if only this PC needs the dashboard. The dashboard uses
  plain HTTP, so use it only on networks you trust.
- This setup runs on one PC. There is no cloud deployment, backup procedure or privacy assessment yet (see the
  [README](../README.md#status)).

---

## Appendix A: command cheat sheet

| Task | Command (from the project root unless noted) |
|---|---|
| Check settings | `uv run --no-project --with "psycopg[binary]==3.3.6" --with "google-genai==2.34.0" python scripts/check_env.py` |
| Role password SQL | `uv run --no-project python scripts/db_role_passwords.py` |
| New random secret | `uv run --no-project python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| Install backend | `apps/backend`: `uv sync --locked` |
| Install backend with pip | `apps/backend`: `& (uv python find 3.14) -m venv .venv`, `.\.venv\Scripts\Activate.ps1`, `python -m pip install -r requirements-dev.txt`, `python -m pip install --no-deps -e .` |
| Remake the pip files after a package change | `apps/backend`: `uv export --locked --no-dev --no-emit-project -o requirements.txt` and `uv export --locked --no-emit-project -o requirements-dev.txt` |
| Create or upgrade tables | `apps/backend`: `uv run python -m alembic --name platform -x schema_set=dev upgrade head`, then `--name tenant` (and both with `schema_set=test`) |
| Undo the last migration | `apps/backend`: `uv run python -m alembic --name tenant -x schema_set=dev downgrade -1` (or `--name platform`) |
| Check the platform schema holds no patient data | `apps/backend`: `uv run python scripts/lint_platform_schema.py --schema-set dev` |
| Demo data | `apps/backend`: `uv run python scripts/seed.py --target dev` |
| New admin from the command line | `apps/backend`: `uv run python scripts/create_admin.py --target dev --username <name> --display-name "<Name>"` |
| Install dashboard | Project root: `npm ci` |
| Start everything | `pwsh scripts/start.ps1` (`-WebPort 3100`, `-NoBot`, `-Rebuild`, `-Dev`) |
| Stop everything | `pwsh scripts/stop.ps1` |
| Restart one part | `pwsh scripts/restart.ps1 -Part api` or `-Part bot` |
| Health | `Invoke-RestMethod http://127.0.0.1:8000/healthz` and `/readyz` |

## Appendix B: macOS and Linux (not verified)

The start, stop and restart scripts are Windows-only: they use `Get-NetTCPConnection` and `taskkill`. The
backend and dashboard install, test and build on Linux in the GitHub checks (Ubuntu), but running the whole
system on macOS or Linux has **not** been tried. If you do:

1. Install Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`),
   Node.js 24 and Python 3.14 (`uv python install 3.14`).
2. Follow steps 4 to 11 with the same commands, writing paths with `/`, and with `cp` instead of `Copy-Item` and
   any text editor instead of Notepad. For `DB_SSL_ROOT_CERT` use a full path such as
   `/home/<you>/certs/prod-ca-2021.crt`. For step 10.4 Way B, create the environment with
   `"$(uv python find 3.14)" -m venv .venv` and activate it with `source .venv/bin/activate`.
3. Start the three parts by hand as in [step 12's alternative](#alternative-start-each-part-by-hand), with
   `export API_PORT=8000` (or `.env.local`) before `npm run dev`.

## Appendix C: where to read more

| Topic | Document |
|---|---|
| Project overview and status | [`README.md`](../README.md) |
| Architecture (high- and low-level design) | [`docs/architecture/hld-lld.md`](architecture/hld-lld.md), [`docs/architecture/README.md`](architecture/README.md) |
| Database design | [`docs/architecture/database-design.md`](architecture/database-design.md) |
| AI agent design | [`docs/architecture/agent-design.md`](architecture/agent-design.md) |
| Staff API contract | [`docs/api/staff-api.md`](api/staff-api.md) |
| Operations, logs, known issues | [`docs/operations/runbook.md`](operations/runbook.md) |
| Dashboard details | [`apps/web/README.md`](../apps/web/README.md) |
| Decisions and why they were made | [`docs/tracking/decision-log.md`](tracking/decision-log.md) |
| Test results | [`docs/testing/acceptance-report.md`](testing/acceptance-report.md) |
| Supabase connection strings | [supabase.com/docs/guides/database/connecting-to-postgres](https://supabase.com/docs/guides/database/connecting-to-postgres) |
| Telegram bots | [core.telegram.org/bots/tutorial](https://core.telegram.org/bots/tutorial) |
| Gemini API keys and limits | [ai.google.dev/gemini-api/docs/api-key](https://ai.google.dev/gemini-api/docs/api-key), [rate limits](https://ai.google.dev/gemini-api/docs/rate-limits) |
| uv | [docs.astral.sh/uv](https://docs.astral.sh/uv/) |
