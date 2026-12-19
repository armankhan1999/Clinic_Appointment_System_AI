"""Invite the first chain admin of a hospital; they invite everybody else on the staff screen.

    uv run python scripts/invite_chain_admin.py --target dev --tenant <tenant id> \\
        --email owner@hospital.example --display-name "Asha Rao"
"""

import argparse
import asyncio
import sys
from uuid import UUID

from clinic.config import DbTarget, get_settings
from clinic.db.session import make_engine, make_session_factory
from clinic.identity.domain.sign_in import normalise_email
from clinic.identity.jobs import FIRST_ADMIN_JOB, staff_jobs
from clinic.shared.db import install_context_guard
from clinic.shared.errors import ProblemError
from clinic.shared.mail import mail_sender
from clinic.shared.observability import new_request_id
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope


async def _main(target_name: str, tenant_id: UUID, address: str, display_name: str) -> int:
    settings = get_settings()
    target = DbTarget.app(settings) if target_name == "dev" else DbTarget.test(settings)
    email = normalise_email(address)
    if email is None or not display_name.strip():
        print("Not invited: check the email and the name.", file=sys.stderr)
        return 1
    context = TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="system", audit_id=FIRST_ADMIN_JOB),
        source="job",
        request_id=new_request_id(),
    )
    engine = make_engine(target, settings, null_pool=True)
    install_context_guard(engine)
    try:
        jobs = staff_jobs(settings, make_session_factory(engine), mail_sender(settings))
        with tenant_scope(context):
            staff_id = await jobs.first_chain_admin.run(email, display_name.strip())
    except ProblemError as exc:
        print(f"Not invited: {exc.detail}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"Chain admin {staff_id} is ready in schema '{target.schema}'. A new one gets the link by mail.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", choices=("dev", "test"), required=True)
    parser.add_argument("--tenant", type=UUID, required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--display-name", required=True)
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.target, args.tenant, args.email, args.display_name)))
