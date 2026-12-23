"""Chats, tickets and the desk service of North Hospital for the E01-S06 tests (see ../hospitals.py)."""

import uuid
from datetime import datetime

from clinic.services.availability import AvailabilityService
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_ops import StaffOpsService

from ..hospitals import Hospitals

CHAT = """
insert into conversations (id, channel_account_id, channel, external_thread_key_ct, external_thread_key_bidx,
 enc_key_version, bidx_key_version, branch_id, patient_id)
values (:id, :account, 'whatsapp', 'sealed', sha256(uuid_send(:id)), 1, 1, :branch, :patient)
"""


async def chat(hospitals: Hospitals, branch: str | None, patient: uuid.UUID | None = None) -> uuid.UUID:
    """A WhatsApp chat of North Hospital at `branch` (None: no branch chosen yet)."""
    north, account, chat_id = hospitals.world.north, uuid.uuid7(), uuid.uuid7()
    await hospitals.run(
        north,
        "insert into channel_accounts (id, channel, provider, external_account_id) "
        "values (:id, 'whatsapp', 'meta_whatsapp_cloud', cast(cast(:id as uuid) as text))",
        id=account,
    )
    await hospitals.run(
        north,
        CHAT,
        id=chat_id,
        account=account,
        branch=hospitals.ids[branch] if branch else None,
        patient=patient,
    )
    return chat_id


async def person(hospitals: Hospitals, phone: str, group: str = "default") -> uuid.UUID:
    found = uuid.uuid7()
    await hospitals.run(
        hospitals.world.north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via, "
        "record_group) values (:id, :phone, 'Asha Verma', now(), 'staff_verbal', 'staff', :group)",
        id=found,
        phone=phone,
        group=group,
    )
    return found


async def ticket(
    hospitals: Hospitals, branch: str | None, *, patient: uuid.UUID | None, conversation: uuid.UUID | None
) -> uuid.UUID:
    found = uuid.uuid7()
    await hospitals.run(
        hospitals.world.north,
        "insert into handoff_tickets (id, patient_id, conversation_id, branch_id, reason) "
        "values (:id, :patient, :conversation, :branch, 'patient_requested')",
        id=found,
        patient=patient,
        conversation=conversation,
        branch=hospitals.ids[branch] if branch else None,
    )
    return found


def desk_ops(hospitals: Hospitals, now: datetime) -> StaffOpsService:
    settings = ClinicSettingsService(hospitals.factory)
    return StaffOpsService(
        hospitals.factory,
        settings,
        BookingService(hospitals.factory, settings, clock=lambda: now),
        AvailabilityService(hospitals.factory, settings, clock=lambda: now),
        clock=lambda: now,
    )
