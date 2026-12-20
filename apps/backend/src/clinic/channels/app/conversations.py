"""One open conversation per contact and channel account (data LLD 5.6; backend LLD 10.1).

The contact's address on the channel (a WhatsApp id, a Telegram chat id, a phone number, an email address) is
stored only encrypted, with a blind index that finds it under every live index key. Inbound messages and
outbound notices share this, so a patient's answer to a reminder lands in the reminder's conversation.
"""

import uuid
from collections.abc import Mapping
from typing import Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from clinic.channels.infra.models import Conversation
from clinic.shared.crypto import BlindIndexDomain, Field, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork

CONTACT: Final = Field("conversations", "external_thread_key_ct")
BODY: Final = Field("messages", "body_ct")
DOMAINS: Final[Mapping[str, BlindIndexDomain]] = {
    "whatsapp": "wa_id",
    "telegram": "telegram_chat",
    "sms": "phone",
    "email": "email",
}


async def find_open(
    uow: UnitOfWork, account_id: uuid.UUID, candidates: tuple[bytes, ...]
) -> uuid.UUID | None:
    return await uow.session.scalar(
        select(Conversation.id)
        .where(
            Conversation.channel_account_id == account_id,
            Conversation.external_thread_key_bidx.in_(candidates),
            Conversation.status != "closed",
        )
        .with_for_update()
    )


async def open_conversation(
    uow: UnitOfWork,
    keys: TenantKeys,
    *,
    account_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    channel: str,
    contact: str,
    account_holder_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """The open conversation with `contact` on the account, opened now if there is none."""
    domain = DOMAINS[channel]
    candidates = keys.blind_index_candidates(domain, contact)
    found = await find_open(uow, account_id, candidates)
    if found is not None:
        return found
    conversation_id = uuid.uuid7()
    sealed = keys.seal(CONTACT, conversation_id, contact)
    index = keys.blind_index(domain, contact)
    await uow.session.execute(
        insert(Conversation)
        .values(
            id=conversation_id,
            channel_account_id=account_id,
            channel=channel,
            branch_id=branch_id,
            account_holder_id=account_holder_id,
            external_thread_key_ct=sealed.ciphertext,
            enc_key_version=sealed.key_version,
            external_thread_key_bidx=index.value,
            bidx_key_version=index.key_version,
        )
        .on_conflict_do_nothing()
    )
    # A message for the same contact handled at the same time may have opened it first.
    found = await find_open(uow, account_id, candidates)
    if found is None:
        raise LookupError("the conversation could not be opened")
    return found
