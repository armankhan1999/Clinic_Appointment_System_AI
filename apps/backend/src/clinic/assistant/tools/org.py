"""`get_fee`: a consultation fee from the hospital's fee master, never from a model or a passage (E10-S04-T04;
ADR-215). The amount is written once in rupees for the patient and once in paise with the fee version, so the
grounding check finds it in a tool result and a later payment reconciles with the quote (E09-S02-AC5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.agent.tools import ToolContext, ToolResult, ToolSpec
from clinic.domain.results import ResultCode
from clinic.org.contracts import FeeQuery, FeeQuote, Fees
from clinic.org.infra.models import Branch, DoctorBranch, DoctorDepartment
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db import tenant_session


def rupees(paise: int) -> str:
    whole, part = divmod(paise, 100)
    return f"₹{whole:,}" if part == 0 else f"₹{whole:,}.{part:02d}"


class VisitFees:
    """The fee of a doctor's visit at their branch, in the doctor's primary department."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], fees: Fees, clinic_settings: ClinicSettingsService
    ) -> None:
        self._sessions = sessions
        self._fees = fees
        self._settings = clinic_settings

    async def quote(
        self,
        doctor_id: uuid.UUID,
        visit_type: Literal["new", "follow_up"],
        at: datetime | None,
        patient: uuid.UUID,
    ) -> FeeQuote | None:
        async with tenant_session(self._sessions) as session:
            branch = (
                await session.execute(
                    select(Branch.id, Branch.timezone)
                    .join(DoctorBranch, DoctorBranch.branch_id == Branch.id)
                    .where(DoctorBranch.doctor_id == doctor_id, DoctorBranch.status == "active")
                    .order_by(DoctorBranch.created_at)
                    .limit(1)
                )
            ).first()
            if branch is None:
                return None
            department = await session.scalar(
                select(DoctorDepartment.department_id).where(
                    DoctorDepartment.doctor_id == doctor_id, DoctorDepartment.is_primary
                )
            )
            zone = ZoneInfo(branch.timezone) if branch.timezone else (await self._settings.get(branch.id)).tz
            query = FeeQuery(
                doctor_id, branch.id, department, visit_type, at or datetime.now(zone), zone, patient
            )
            return await self._fees.fee_for(session, query)


class GetFeeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doctor_id: uuid.UUID = Field(description="The doctor_id from list_doctors.")
    visit_type: Literal["new", "follow_up"] = Field(
        default="new", description="follow_up when the patient saw this doctor for the same problem recently."
    )
    slot_start: AwareDatetime | None = Field(
        default=None, description="A slot_start from check_availability, when the visit time is known."
    )


async def get_fee(ctx: ToolContext, args: GetFeeArgs) -> ToolResult:
    fees = ctx.require_services().fees
    quote = (
        None
        if fees is None
        else await fees.quote(args.doctor_id, args.visit_type, args.slot_start, ctx.patient_id)
    )
    if quote is None:
        return ToolResult(
            ResultCode.NOT_FOUND,
            {
                "next_step": "Say you do not have the fee for this visit and that staff can confirm it. "
                "Never guess."
            },
        )
    return ToolResult(
        ResultCode.OK,
        {
            "fee": rupees(quote.fee_paise),
            "fee_paise": quote.fee_paise,
            "fee_schedule_id": str(quote.fee_schedule_id),
            "follow_up_free": quote.follow_up_free,
            "next_step": "Quote exactly this fee. Say the hospital confirms it at the visit.",
        },
    )


GET_FEE = ToolSpec(
    name="get_fee",
    description="The consultation fee for a visit to a doctor, from the hospital's fee list.",
    args_model=GetFeeArgs,
    executor=get_fee,
)
