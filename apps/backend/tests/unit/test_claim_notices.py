"""Profile-claim notices are security notices (security review of the claim window, D-92): a holder who
opted out of a channel still hears that someone is taking over a record of their family, while other
notices keep honouring the opt-out."""

import uuid

from clinic.channels.app.outbound import Notice, _passes_opt_outs


def test_a_profile_claim_notice_passes_a_channel_opt_out() -> None:
    holder = uuid.uuid7()
    assert _passes_opt_outs(Notice(purpose="profile_claim", account_holder_id=holder))
    assert _passes_opt_outs(Notice(purpose="alert", account_holder_id=holder, urgent=True))
    assert not _passes_opt_outs(Notice(purpose="family_update", account_holder_id=holder, urgent=True))
    assert not _passes_opt_outs(Notice(purpose="alert", account_holder_id=holder))
