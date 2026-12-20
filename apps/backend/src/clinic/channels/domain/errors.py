"""The channels context's problem codes (backend LLD 11.1)."""

from clinic.shared.errors import ProblemError


class TemplateRenderFailed(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """A template variable is missing or empty; nothing was sent (P4-S07-AC5). `template` and `variable` name
    them, never their values."""

    code = "TEMPLATE_RENDER_FAILED"
    status = 422
    title = "Message could not be prepared"


class OutsideServiceWindow(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """WhatsApp free text after the patient's 24-hour customer service window (E03-S04-AC2)."""

    code = "OUTSIDE_SERVICE_WINDOW"
    status = 409
    title = "Outside the 24-hour reply window"


class WhatsappCurrencyNotInr(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The WhatsApp account bills in another currency than INR (E03-S01-AC2)."""

    code = "WHATSAPP_CURRENCY_NOT_INR"
    status = 409
    title = "WhatsApp billing must be in INR"


class WhatsappNumberInUse(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The number is routed to another hospital; the answer never names it (E03-S01-AC3)."""

    code = "WHATSAPP_NUMBER_IN_USE"
    status = 409
    title = "Number already connected"


class ChannelAccountExists(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """This hospital already connected the bot or number."""

    code = "CHANNEL_ACCOUNT_EXISTS"
    status = 409
    title = "Already connected"


class ChannelNotConfigured(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The platform settings this channel needs are not set (for example TELEGRAM_WEBHOOK_KEYS)."""

    code = "CHANNEL_NOT_CONFIGURED"
    status = 503
    title = "Channel not available"


class ChannelCredentialsInvalid(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The provider refused the token the admin entered."""

    code = "CHANNEL_CREDENTIALS_INVALID"
    status = 422
    title = "The provider refused these credentials"


class ConversationNotClaimed(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Only the staff member who claimed the chat replies in it or releases it (E10-S07-AC2)."""

    code = "CONVERSATION_NOT_CLAIMED"
    status = 409
    title = "Claim the chat first"


class ConversationClaimed(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """Another staff member owns the chat (first claim wins)."""

    code = "CONVERSATION_CLAIMED"
    status = 409
    title = "Another staff member has this chat"


class ChannelInUse(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """The bot or number is connected to another hospital; the answer never names it."""

    code = "CHANNEL_IN_USE"
    status = 409
    title = "Already connected elsewhere"
