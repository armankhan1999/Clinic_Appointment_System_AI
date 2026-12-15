"""Per-process settings (backend LLD 6.11, 11.2): a shared base and the gateway's own class.

The gateway reads its webhook secrets from the environment, two values during rotation (LLD 7.6, 11.2), and
never needs a Phase 1 variable such as TELEGRAM_BOT_TOKEN to start.
"""

from typing import Any

import pytest
from pydantic import ValidationError

from clinic.config import GatewaySettings, ProcessSettings, Settings

META_NEW = "meta-app-secret-new-value"
META_OLD = "meta-app-secret-old-value"


def gateway_settings(**overrides: Any) -> GatewaySettings:
    values: dict[str, Any] = {"env": "test", "meta_app_secrets": META_NEW}
    values.update(overrides)
    return GatewaySettings(_env_file=None, **values)


def test_settings_and_gateway_settings_share_the_process_base() -> None:
    assert issubclass(Settings, ProcessSettings)
    assert issubclass(GatewaySettings, ProcessSettings)
    assert {"env", "log_level"} <= set(ProcessSettings.model_fields)


def test_the_gateway_starts_without_phase_1_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "DB_HOST", "CLINIC_TIMEZONE", "AUTH_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("META_APP_SECRETS", META_NEW)
    settings = GatewaySettings(_env_file=None)
    assert [secret.get_secret_value() for secret in settings.meta_app_secrets] == [META_NEW]


def test_rotation_accepts_the_current_and_the_previous_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("META_APP_SECRETS", f"{META_NEW}, {META_OLD}")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRETS", "rzp-new,rzp-old")
    settings = GatewaySettings(_env_file=None)
    assert [s.get_secret_value() for s in settings.meta_app_secrets] == [META_NEW, META_OLD]
    assert [s.get_secret_value() for s in settings.razorpay_webhook_secrets] == ["rzp-new", "rzp-old"]


def test_the_meta_app_secret_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("META_APP_SECRETS", raising=False)
    with pytest.raises(ValidationError) as caught:
        GatewaySettings(_env_file=None)
    assert [error["loc"] for error in caught.value.errors()] == [("meta_app_secrets",)]


@pytest.mark.parametrize("value", ["", " ", "a,,b", "a,", "a,b,c"])
def test_malformed_secret_lists_are_refused(value: str) -> None:
    with pytest.raises(ValidationError):
        gateway_settings(meta_app_secrets=value)


def test_razorpay_secrets_are_optional_and_empty_means_none_configured() -> None:
    # Not verified whether Razorpay partner-app webhooks use one secret per app or per merchant (LLD 10.9);
    # with none configured the verifier refuses every Razorpay webhook.
    assert gateway_settings().razorpay_webhook_secrets == ()
    assert gateway_settings(razorpay_webhook_secrets="").razorpay_webhook_secrets == ()


def test_secrets_never_appear_in_repr_or_str() -> None:
    settings = gateway_settings(meta_app_secrets=f"{META_NEW},{META_OLD}", razorpay_webhook_secrets="rzp-x")
    rendered = repr(settings) + str(settings)
    for secret in (META_NEW, META_OLD, "rzp-x"):
        assert secret not in rendered


def test_the_body_cap_defaults_above_metas_3_mb_payloads_and_cannot_go_below() -> None:
    assert gateway_settings().webhook_max_body_bytes == 4_194_304
    with pytest.raises(ValidationError):
        gateway_settings(webhook_max_body_bytes=3_000_000)


def test_the_gateway_port_is_its_own_setting() -> None:
    assert gateway_settings(gateway_port=8092).gateway_port == 8092
    with pytest.raises(ValidationError):
        gateway_settings(gateway_port=80)
