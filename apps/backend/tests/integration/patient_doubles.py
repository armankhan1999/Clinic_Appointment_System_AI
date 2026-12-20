"""Stand-ins at the ports the patient features call before their adapters exist: the platform key table
(`DataKeyStore`, platform revision p008) and the code sender (`OtpSender`, W1-D's `Outbound.send`).

Encryption and blind indexes are the real `clinic.shared.crypto` under a local wrapping key.
"""

import os
from dataclasses import dataclass, field

from clinic.identity.app.patient_ports import CodeDelivered, CodeNotSent
from clinic.identity.domain.patient_otp import OtpChannel, OtpPurpose
from clinic.shared.crypto import Crypto, LocalKeyWrapper

from ..unit.test_crypto import FakeKeyStore


def local_crypto() -> Crypto:
    return Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))


@dataclass
class SentCode:
    destination: str
    code: str
    purpose: OtpPurpose
    locale: str
    first: OtpChannel


@dataclass
class RecordingSender:
    """Delivers on `delivers_on`, or on no channel when it is None; keeps what a phone would receive."""

    delivers_on: OtpChannel | None = "whatsapp"
    sent: list[SentCode] = field(default_factory=list)

    async def send_code(
        self, *, destination: str, code: str, purpose: OtpPurpose, locale: str, first: OtpChannel
    ) -> CodeDelivered | CodeNotSent:
        if self.delivers_on is None:
            return CodeNotSent(failed=("whatsapp_provider", "sms_provider"))
        self.sent.append(SentCode(destination, code, purpose, locale, first))
        return CodeDelivered(self.delivers_on)

    def last_code(self) -> str:
        return self.sent[-1].code
