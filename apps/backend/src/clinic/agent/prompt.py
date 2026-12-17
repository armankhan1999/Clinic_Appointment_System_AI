"""System prompt of a patient's turn. Contains clinic configuration only, never patient data (D-16)."""

from dataclasses import dataclass
from datetime import date

from clinic.assistant.prompts.registry import load_prompt
from clinic.domain.slots import format_date_long
from clinic.services.clinic_settings import ClinicSettingsView

# Per-tenant rollouts (P6-S05-T02) replace this constant with the version the tenant is on.
ACTIVE_PROMPT = load_prompt("booking", 1)


@dataclass(frozen=True)
class SystemPrompt:
    text: str
    temperature: float
    version_id: str


def build_system_prompt(view: ClinicSettingsView, today: date) -> SystemPrompt:
    text = ACTIVE_PROMPT.render(
        clinic_name=view.clinic_name,
        today=format_date_long(today),
        time_zone=view.tz.key,
        phone=view.phone,
    )
    return SystemPrompt(text, ACTIVE_PROMPT.front.temperature, ACTIVE_PROMPT.version_id)
