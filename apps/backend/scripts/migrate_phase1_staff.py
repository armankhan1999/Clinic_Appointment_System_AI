"""Move the first hospital's username accounts to a work email (P3-S03-T01).

    uv run python scripts/migrate_phase1_staff.py --target dev --emails staff-emails.csv

The file has the columns `username` and `email`; an account whose email is stored already needs no line. Each
person gets their role and an invitation to choose a new password. No password is read or exported, and the
username sign-in keeps working until LEGACY_PASSWORD_LOGIN=false. The command can run again at any time.
"""

import argparse
import asyncio
import csv
import sys
from pathlib import Path

from clinic.config import DbTarget, get_settings
from clinic.db.session import make_engine, make_session_factory
from clinic.identity.domain.sign_in import normalise_email
from clinic.identity.jobs import JOB, MigratedStaff, staff_jobs
from clinic.shared.db import install_context_guard
from clinic.shared.mail import mail_sender
from clinic.shared.tenancy import Actor, tenant_one_scope


class EmailFileError(Exception):
    """The file cannot be used; the message names the line, never an address."""


def read_emails(path: Path) -> dict[str, str]:
    """Email by username. One bad line stops the run before anything is written."""
    emails: dict[str, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        if not {"username", "email"} <= set(rows.fieldnames or ()):
            raise EmailFileError("The file needs the columns username and email.")
        for row in rows:
            username = (row["username"] or "").strip().lower()
            email = normalise_email(row["email"] or "")
            if not username or email is None:
                raise EmailFileError(f"Line {rows.line_num} needs a username and a valid email.")
            if username in emails or email in emails.values():
                raise EmailFileError(f"Line {rows.line_num} repeats a username or an email.")
            emails[username] = email
    return emails


async def _main(target_name: str, file: Path | None) -> int:
    settings = get_settings()
    target = DbTarget.app(settings) if target_name == "dev" else DbTarget.test(settings)
    try:
        emails = read_emails(file) if file else {}
    except (EmailFileError, OSError, UnicodeDecodeError) as exc:
        print(exc if isinstance(exc, EmailFileError) else "The email file cannot be read.", file=sys.stderr)
        return 1
    engine = make_engine(target, settings, null_pool=True)
    install_context_guard(engine)
    try:
        jobs = staff_jobs(settings, make_session_factory(engine), mail_sender(settings))
        with tenant_one_scope(JOB, source="job", actor=Actor(kind="system", audit_id=JOB)):
            report = await jobs.phase1_migration.run(emails)
    finally:
        await engine.dispose()
    _print(report)
    return 1 if any(each.outcome == "mail_failed" for each in report) else 0


def _print(report: list[MigratedStaff]) -> None:
    for each in report:
        print(f"{each.outcome:12} {each.username}")
    print(f"{len(report)} accounts, {sum(each.outcome == 'migrated' for each in report)} invited now.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", choices=("dev", "test"), required=True)
    parser.add_argument("--emails", type=Path)
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.target, args.emails)))
