"""P7-S10-AC1 (P7-S10-T01, CTL-21): a request with an unknown field, a wrong type, or a value outside its
declared length, range or pattern gets 422 problem details naming the field, and nothing is written.

The services behind the real staff API only record calls here, so "nothing written" means that no service
method ran.
The rule that every request model is strict is in test_request_route_table.py.
"""

import json
from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID

import pytest

from clinic.domain.messages import MAX_MESSAGE_CHARS
from clinic.observability import configure_logging
from clinic.services.admin import Block
from clinic.services.staff_ops import NewPatient
from clinic.shared.api.schemas import MAX_DATE, MIN_DATE
from clinic.shared.api.validation import MAX_REPORTED_ERRORS

from .strict_api import ANY_ID, StrictApi, strict_api

PHONE = "+919876543210"  # synthetic; must never come back in a response or a log line
PASSWORD = "correct horse battery staple"

PROBLEM_KEYS = {"type", "title", "status", "detail", "instance", "code", "request_id", "retryable", "errors"}
DOCTOR = f"/api/v1/doctors/{ANY_ID}"
BLOCK = {"weekday": 0, "start": "09:00", "end": "13:00", "slot_minutes": 20}
STAFF = {"username": "neha", "display_name": "Neha", "role": "receptionist", "password": PASSWORD}
NEW_PATIENT = {"full_name": "Ravi Kumar", "phone": PHONE, "verbal_consent": True}
BOOKING = {"doctor_id": ANY_ID, "start": "2030-01-09T09:30:00+05:30", "patient": NEW_PATIENT}


async def send(api: StrictApi, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
    response = await api.client.request(method, path, json=body)
    assert response.headers["content-type"] == "application/problem+json" or response.status_code != 422
    return response.status_code, response.json()


def named(body: dict[str, Any]) -> dict[str, str]:
    """{pointer: field code} of a 422."""
    return {e["pointer"]: e["code"] for e in body["errors"]}


# (method, path, body, {pointer: code})
REJECTED: list[tuple[str, str, Any, dict[str, str]]] = [
    # unknown fields, at every depth
    (
        "POST",
        "/api/v1/auth/login",
        {"username": "a", "password": "b", "tenant_id": "t2"},
        {"/tenant_id": "unknown_field"},
    ),
    ("PATCH", DOCTOR, {"name": "Dr. Rao", "tenant_id": ANY_ID}, {"/tenant_id": "unknown_field"}),
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [BLOCK, {**BLOCK, "room": 4}]},
        {"/blocks/1/room": "unknown_field"},
    ),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {**NEW_PATIENT, "status": "x"}},
        {"/patient/status": "unknown_field"},
    ),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {"id": ANY_ID, "phone": PHONE}},
        {"/patient/phone": "unknown_field"},
    ),
    ("GET", "/api/v1/faq?page=1&limit=5", None, {"/limit": "unknown_field"}),
    ("GET", "/api/v1/doctors?activ=true", None, {"/activ": "unknown_field"}),
    ("GET", "/api/v1/audit?start=2030-01-07", None, {"/start": "unknown_field"}),
    # missing fields and bodies
    ("POST", "/api/v1/doctors", {"name": "Dr. Rao"}, {"/specialty": "required"}),
    ("POST", "/api/v1/doctors", None, {"": "required"}),
    ("GET", f"/api/v1/availability?doctor_id={ANY_ID}", None, {"/date": "required"}),
    ("GET", "/api/v1/metrics/weekly", None, {"/week_start": "required"}),
    # wrong types: JSON bodies are strict, so nothing is coerced
    ("POST", "/api/v1/doctors", ["Dr. Rao", "Skin"], {"": "wrong_type"}),
    ("POST", "/api/v1/doctors", {"name": 12345, "specialty": "Skin"}, {"/name": "wrong_type"}),
    ("PATCH", DOCTOR, {"active": "yes"}, {"/active": "wrong_type"}),
    ("PATCH", DOCTOR, {"active": 0}, {"/active": "wrong_type"}),
    ("PATCH", "/api/v1/settings", {"cutoff_minutes": "180"}, {"/cutoff_minutes": "wrong_type"}),
    ("PATCH", "/api/v1/settings", {"cutoff_minutes": True}, {"/cutoff_minutes": "wrong_type"}),
    ("PATCH", "/api/v1/settings", {"cutoff_minutes": 60.5}, {"/cutoff_minutes": "wrong_type"}),
    ("PATCH", "/api/v1/settings", {"emergency_phrases": "fits"}, {"/emergency_phrases": "wrong_type"}),
    ("PATCH", "/api/v1/settings", {"morning_end": 43200}, {"/morning_end": "wrong_type"}),
    ("POST", f"{DOCTOR}/leaves/preview", {"date": 1893456000}, {"/date": "wrong_type"}),
    ("POST", "/api/v1/appointments", {**BOOKING, "start": 1893456000}, {"/start": "wrong_type"}),
    ("POST", "/api/v1/appointments", {**BOOKING, "doctor_id": 7}, {"/doctor_id": "wrong_type"}),
    ("POST", "/api/v1/appointments", {**BOOKING, "patient": PHONE}, {"/patient": "wrong_type"}),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {**NEW_PATIENT, "verbal_consent": "true"}},
        {"/patient/verbal_consent": "wrong_type"},
    ),
    ("GET", "/api/v1/faq?page=two", None, {"/page": "wrong_type"}),
    ("GET", "/api/v1/doctors?active=maybe", None, {"/active": "wrong_type"}),
    # lengths
    (
        "POST",
        "/api/v1/doctors",
        {"name": "A", "specialty": "x" * 81},
        {"/name": "too_short", "/specialty": "too_long"},
    ),
    ("POST", "/api/v1/doctors", {"name": "  A  ", "specialty": "Skin"}, {"/name": "too_short"}),
    ("POST", f"/api/v1/appointments/{ANY_ID}/cancel", {"reason": "   "}, {"/reason": "too_short"}),
    ("POST", f"/api/v1/appointments/{ANY_ID}/cancel", {"reason": "x" * 201}, {"/reason": "too_long"}),
    ("POST", "/api/v1/staff-users", {**STAFF, "password": "short"}, {"/password": "too_short"}),
    ("POST", "/api/v1/staff-users", {**STAFF, "password": "x" * 257}, {"/password": "too_long"}),
    ("PUT", f"{DOCTOR}/schedule", {"blocks": [BLOCK] * 71}, {"/blocks": "too_long"}),
    ("PATCH", f"/api/v1/faq/{ANY_ID}", {"aliases": ["a"] * 21}, {"/aliases": "too_long"}),
    (
        "PATCH",
        f"/api/v1/faq/{ANY_ID}",
        {"aliases": ["ok", "x" * (MAX_MESSAGE_CHARS + 1)]},
        {"/aliases/1": "too_long"},
    ),
    (
        "PATCH",
        "/api/v1/settings",
        {"emergency_phrases": ["x" * (MAX_MESSAGE_CHARS + 1)]},
        {"/emergency_phrases/0": "too_long"},
    ),
    ("GET", f"/api/v1/audit?action={'x' * 61}", None, {"/action": "too_long"}),
    # without a phrase no patient message would be recognised as an emergency (E5-S3-AC1)
    ("PATCH", "/api/v1/settings", {"emergency_phrases": []}, {"/emergency_phrases": "too_short"}),
    ("PATCH", "/api/v1/settings", {"emergency_phrases": [" ", ""]}, {"/emergency_phrases": "too_short"}),
    (
        "PATCH",
        "/api/v1/settings",
        {"emergency_phrases": ["-", "...", "'", "\N{ZERO WIDTH SPACE}", "!?"]},
        {"/emergency_phrases": "too_short"},
    ),
    # ranges
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [{**BLOCK, "weekday": 7}]},
        {"/blocks/0/weekday": "out_of_range"},
    ),
    ("PATCH", "/api/v1/settings", {"booking_window_days": 0}, {"/booking_window_days": "out_of_range"}),
    ("PATCH", "/api/v1/settings", {"cutoff_minutes": 10**40}, {"/cutoff_minutes": "out_of_range"}),
    ("GET", "/api/v1/faq?page=0", None, {"/page": "out_of_range"}),
    ("GET", "/api/v1/faq?page_size=101", None, {"/page_size": "out_of_range"}),
    ("GET", "/api/v1/staff-users?page=-1", None, {"/page": "out_of_range"}),
    ("GET", "/api/v1/audit?page=92233720368547760", None, {"/page": "out_of_range"}),  # past bigint's offset
    ("GET", "/api/v1/schedule?date=9999-12-31", None, {"/date": "out_of_range"}),
    ("GET", "/api/v1/metrics/weekly?week_start=0001-01-01", None, {"/week_start": "out_of_range"}),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "start": "9999-12-31T23:59:59-05:00"},
        {"/start": "out_of_range"},
    ),
    # patterns and formats
    ("POST", "/api/v1/faq", {"topic": "Bad Topic!", "answer": "x"}, {"/topic": "invalid_format"}),
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [{**BLOCK, "start": "25:00"}]},
        {"/blocks/0/start": "invalid_format"},
    ),
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [{**BLOCK, "end": "9:00"}]},
        {"/blocks/0/end": "invalid_format"},
    ),
    ("PATCH", "/api/v1/settings", {"morning_end": "12:00+05:30"}, {"/morning_end": "invalid_format"}),
    ("PATCH", "/api/v1/settings", {"address": "12 MG Road\x00"}, {"/address": "invalid_format"}),
    ("POST", f"{DOCTOR}/leaves/preview", {"date": "2030-02-30"}, {"/date": "invalid_format"}),
    ("POST", f"{DOCTOR}/leaves/preview", {"date": "2030-01-31T00:00:00"}, {"/date": "invalid_format"}),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "start": "2030-01-09T09:30:00"},
        {"/start": "invalid_format"},
    ),
    ("POST", "/api/v1/appointments", {**BOOKING, "start": "1893456000"}, {"/start": "invalid_format"}),
    ("POST", "/api/v1/appointments", {**BOOKING, "doctor_id": "dr-rao"}, {"/doctor_id": "invalid_format"}),
    ("GET", "/api/v1/schedule?date=1893456000", None, {"/date": "invalid_format"}),
    ("DELETE", "/api/v1/faq/12", None, {"/entry_id": "invalid_format"}),
    # values outside a fixed list
    ("POST", f"/api/v1/appointments/{ANY_ID}/attendance", {"status": "late"}, {"/status": "not_allowed"}),
    ("POST", "/api/v1/staff-users", {**STAFF, "role": "owner"}, {"/role": "not_allowed"}),
    ("GET", "/api/v1/audit?actor_type=patient", None, {"/actor_type": "not_allowed"}),
    # null means nothing in a PATCH: leave the field out
    ("PATCH", "/api/v1/settings", {"clinic_name": None}, {"/clinic_name": "null_not_allowed"}),
    ("PATCH", f"/api/v1/faq/{ANY_ID}", {"answer": None}, {"/answer": "null_not_allowed"}),
    ("PATCH", DOCTOR, {"active": None}, {"/active": "null_not_allowed"}),
    # a body where the endpoint takes none
    ("POST", "/api/v1/auth/logout", {"everywhere": True}, {"/everywhere": "unknown_field"}),
    ("DELETE", f"/api/v1/faq/{ANY_ID}", {"reason": "old"}, {"/reason": "unknown_field"}),
]


@pytest.mark.parametrize(("method", "path", "body", "expected"), REJECTED)
async def test_a_bad_request_is_a_422_naming_the_field_and_reaches_no_service(
    method: str, path: str, body: Any, expected: dict[str, str]
) -> None:
    api = strict_api()
    status, answer = await send(api, method, path, body)
    assert (status, named(answer)) == (422, expected)
    assert set(answer) == PROBLEM_KEYS | {"error"}
    assert (answer["code"], answer["status"], answer["retryable"]) == ("VALIDATION_ERROR", 422, False)
    assert answer["type"] == "urn:slotsense:problem:validation-error"
    assert all(set(e) == {"pointer", "code", "message"} and e["message"] for e in answer["errors"])
    assert api.calls == [], "nothing is written: no service method ran"


# What apps/web sends today (lib/api/endpoints.ts and the forms that call it).
DASHBOARD_REQUESTS: list[tuple[str, str, Any, str]] = [
    ("POST", "/api/v1/auth/login", {"username": "asha", "password": " spaces kept "}, "login"),
    ("POST", "/api/v1/auth/logout", None, "logout"),
    ("GET", "/api/v1/schedule?date=2030-01-09", None, "schedule"),
    ("GET", "/api/v1/clinic/today", None, "clinic_today"),
    ("GET", "/api/v1/attention", None, "attention"),
    ("GET", "/api/v1/doctors", None, "database"),
    ("GET", "/api/v1/doctors?active=true", None, "database"),
    ("GET", f"/api/v1/availability?doctor_id={ANY_ID}&date=2030-01-09", None, "free_slots"),
    ("POST", "/api/v1/patients/lookup", {"phone": "98765 43210"}, "find_patients"),
    ("POST", "/api/v1/appointments", BOOKING, "book"),
    ("POST", "/api/v1/appointments", {**BOOKING, "patient": {"id": ANY_ID}}, "book"),
    ("POST", f"/api/v1/appointments/{ANY_ID}/cancel", {"reason": "Doctor is ill"}, "cancel"),
    ("POST", f"/api/v1/appointments/{ANY_ID}/attendance", {"status": "no_show"}, "mark_attendance"),
    ("POST", f"/api/v1/appointments/{ANY_ID}/clear-attention", None, "clear_attention"),
    ("POST", f"/api/v1/tickets/{ANY_ID}/resolve", None, "resolve_ticket"),
    ("POST", f"/api/v1/alerts/{ANY_ID}/acknowledge", None, "acknowledge_alert"),
    ("POST", "/api/v1/doctors", {"name": "Dr. Rao", "specialty": "Skin"}, "create_doctor"),
    ("PATCH", DOCTOR, {"name": "Dr. Rao", "specialty": "Skin"}, "update_doctor"),
    ("PATCH", DOCTOR, {"active": False}, "update_doctor"),
    ("GET", f"{DOCTOR}/schedule", None, "schedule"),
    ("PUT", f"{DOCTOR}/schedule", {"blocks": [BLOCK]}, "replace_schedule"),
    ("PUT", f"{DOCTOR}/schedule", {"blocks": []}, "replace_schedule"),
    ("GET", f"{DOCTOR}/leaves", None, "leaves"),
    ("POST", f"{DOCTOR}/leaves/preview", {"date": "2030-01-16"}, "preview_leave"),
    (
        "POST",
        f"{DOCTOR}/leaves",
        {"date": "2030-01-16", "reason": "Conference", "confirm_affected": True},
        "create_leave",
    ),
    ("DELETE", f"{DOCTOR}/leaves/{ANY_ID}", None, "delete_leave"),
    ("GET", "/api/v1/faq?page=1&page_size=100", None, "faq"),
    ("POST", "/api/v1/faq", {"topic": "parking", "aliases": ["car park"], "answer": "Basement."}, "save_faq"),
    ("PATCH", f"/api/v1/faq/{ANY_ID}", {"topic": "parking", "aliases": [], "answer": "Level 2."}, "save_faq"),
    ("DELETE", f"/api/v1/faq/{ANY_ID}", None, "delete_faq"),
    ("GET", "/api/v1/settings", None, "get_settings"),
    (
        "PATCH",
        "/api/v1/settings",
        {
            "clinic_name": "City Clinic",
            "phone": "+91 80 1234 5678",
            "address": "12 MG Road\nBengaluru",
            "staff_hours_text": "Mon-Sat 9 to 6",
            "timezone": "Asia/Kolkata",
            "emergency_number": "112",
            "emergency_phrases": ["chest pain", "can't breathe"],
            "cutoff_minutes": 120,
            "booking_window_days": 30,
            "max_upcoming_per_patient": 3,
            "max_per_doctor_per_day": 1,
            "morning_end": "12:00",
            "afternoon_end": "17:00:00",
        },
        "update_settings",
    ),
    ("GET", "/api/v1/audit?page=1&page_size=50", None, "audit"),
    (
        "GET",
        f"/api/v1/audit?from=2030-01-07&to=2030-01-08&actor_type=staff&action=faq.save&patient_id={ANY_ID}"
        "&page=2&page_size=50",
        None,
        "audit",
    ),
    ("GET", "/api/v1/metrics/weekly?week_start=2030-01-07", None, "weekly_metrics"),
    ("GET", "/api/v1/staff-users?page=1&page_size=100", None, "staff_users"),
    ("POST", "/api/v1/staff-users", STAFF, "create_staff_user"),
    ("PATCH", f"/api/v1/staff-users/{ANY_ID}", {"password": PASSWORD}, "update_staff_user"),
    ("PATCH", f"/api/v1/staff-users/{ANY_ID}", {"role": "admin"}, "update_staff_user"),
    ("PATCH", f"/api/v1/staff-users/{ANY_ID}", {"active": True}, "update_staff_user"),
    ("POST", f"/api/v1/staff-users/{ANY_ID}/unlock", None, "unlock_staff_user"),
]


@pytest.mark.parametrize(("method", "path", "body", "service_call"), DASHBOARD_REQUESTS)
async def test_every_request_the_dashboard_sends_still_reaches_its_service(
    method: str, path: str, body: Any, service_call: str
) -> None:
    api = strict_api()
    response = await api.client.request(method, path, json=body)
    assert [name for name, _, _ in api.calls] == [service_call], response.text


async def test_text_is_trimmed_but_a_password_is_not() -> None:
    api = strict_api()
    await send(api, "POST", "/api/v1/auth/login", {"username": "  asha ", "password": " a b "})
    await send(api, "POST", "/api/v1/doctors", {"name": "  Dr. Rao ", "specialty": " Skin "})
    (_, login_args, _), (_, doctor_args, _) = api.calls
    assert login_args == ("asha", " a b ")
    assert doctor_args[1:] == ("Dr. Rao", "Skin")


async def test_the_accepted_values_reach_the_service_with_their_types() -> None:
    api = strict_api()
    await send(api, "POST", "/api/v1/appointments", BOOKING)
    await send(
        api,
        "PATCH",
        "/api/v1/settings",
        {"morning_end": "12:00", "emergency_phrases": [" fits ", " ", "..."]},
    )
    await send(api, "GET", f"/api/v1/audit?from=2030-01-07&action=faq.save&patient_id={ANY_ID}&page=2")
    [(_, _, booking), (_, (_, changes), _), (_, (reader, *audit), _)] = api.calls
    assert booking == {
        "doctor_id": UUID(ANY_ID),
        "start": datetime(2030, 1, 9, 4, 0, tzinfo=UTC),
        "patient_id": None,
        "new_patient": NewPatient("Ravi Kumar", PHONE, True),
    }
    assert changes == {"morning_end": time(12), "emergency_phrases": ["fits"]}
    filters = {"from": date(2030, 1, 7), "to": None, "actor_type": None, "action": "faq.save"}
    assert audit == [filters | {"patient_id": UUID(ANY_ID)}, 2, 50]
    assert reader == api.auth.principal


async def test_the_dates_at_the_edge_of_the_range_are_accepted() -> None:
    api = strict_api()
    for day in (MIN_DATE, MAX_DATE):
        await send(api, "GET", f"/api/v1/metrics/weekly?week_start={day.isoformat()}")
    principal = api.auth.principal
    assert [args for _, args, _ in api.calls] == [(principal, MIN_DATE), (principal, MAX_DATE)]


async def test_the_stored_schedule_is_answered_in_the_shape_it_is_saved_in() -> None:
    api = strict_api()
    api.admin.answers["schedule"] = [Block(0, time(9), time(13), 20)]
    response = await api.client.get(f"{DOCTOR}/schedule")
    assert (response.status_code, response.json()) == (200, {"blocks": [BLOCK]})
    assert (await api.client.get("/api/v1/auth/me")).status_code == 200


# --- rules the services check: the same 422 shape, with the message the dashboard shows today ---

SERVICE_RULES: list[tuple[str, str, Any, str, str, dict[str, Any]]] = [
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [BLOCK, {**BLOCK, "weekday": 1, "end": "08:00"}]},
        "/blocks/1/end",
        "Each block must end after it starts.",
        {"weekday": 1},
    ),
    (
        "PUT",
        f"{DOCTOR}/schedule",
        {"blocks": [BLOCK, BLOCK]},
        "/blocks",
        "Blocks on the same day must not overlap.",
        {"weekday": 0},
    ),
    (
        "POST",
        "/api/v1/patients/lookup",
        {"phone": "12345"},
        "/phone",
        "That is not a valid phone number.",
        {},
    ),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {**NEW_PATIENT, "verbal_consent": False}},
        "/patient/verbal_consent",
        "Record the patient's verbal consent first.",
        {},
    ),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {**NEW_PATIENT, "full_name": "R2 D2"}},
        "/patient/full_name",
        "digits are not allowed",
        {},
    ),
    (
        "POST",
        "/api/v1/appointments",
        {**BOOKING, "patient": {**NEW_PATIENT, "phone": "12345"}},
        "/patient/phone",
        "not a valid phone number",
        {},
    ),
    (
        "POST",
        "/api/v1/staff-users",
        {**STAFF, "username": "Not Valid"},
        "/username",
        "usernames are 3-40 characters: a-z, 0-9, dot, underscore, hyphen",
        {},
    ),
]


@pytest.mark.parametrize(("method", "path", "body", "pointer", "message", "details"), SERVICE_RULES)
async def test_a_value_a_service_refuses_is_the_same_422_and_keeps_its_message(
    method: str, path: str, body: Any, pointer: str, message: str, details: dict[str, Any]
) -> None:
    api = strict_api(real_services=True)
    status, answer = await send(api, method, path, body)
    assert status == 422
    assert set(answer) == PROBLEM_KEYS | {"error"}
    assert answer["errors"] == [{"pointer": pointer, "code": "invalid_value", "message": message}]
    envelope = {"code": "VALIDATION_ERROR", "message": message, "request_id": answer["request_id"]}
    assert answer["error"] == (envelope | {"details": details} if details else envelope)
    assert api.calls == [], "nothing is written: no database session was opened"


# --- the Phase 1 envelope the dashboard parses today (apps/web/lib/api/client.ts, field-errors.ts) ---


async def test_the_phase1_error_envelope_stays_in_the_body_with_the_paths_the_dashboard_maps() -> None:
    api = strict_api()
    _, body = await send(
        api, "POST", "/api/v1/appointments", {**BOOKING, "patient": {"full_name": "x" * 61, "phone": "1"}}
    )
    fields = ["body.patient.full_name", "body.patient.phone", "body.patient.verbal_consent"]
    assert body["error"] == {
        "code": "VALIDATION_ERROR",
        "message": f"Please check these fields: {', '.join(fields)}",
        "request_id": body["request_id"],
        "details": {"fields": fields},
    }
    _, body = await send(api, "GET", "/api/v1/audit?from=yesterday&patient_id=12")
    assert body["error"]["details"] == {"fields": ["query.from", "query.patient_id"]}


# --- rejected values never come back, in the response or in the logs ---

SECRET_REQUESTS: list[tuple[str, str, Any]] = [
    ("POST", "/api/v1/patients/lookup", {"phone": PHONE * 3}),
    ("POST", "/api/v1/patients/lookup", {"phone": [PHONE]}),
    ("POST", "/api/v1/patients/lookup", {PHONE: "lookup"}),  # the value sent as a field name
    ("POST", "/api/v1/appointments", {**BOOKING, "doctor_id": PHONE, "patient": PHONE}),
    ("POST", "/api/v1/appointments", {**BOOKING, "start": PHONE}),
    ("GET", "/api/v1/audit?patient_id=%2B919876543210", None),
    ("GET", "/api/v1/audit?%2B919876543210=1", None),
    ("POST", "/api/v1/appointments/+919876543210/cancel", {"reason": "x"}),
    ("DELETE", "/api/v1/doctors/+919876543210/leaves/919876543210", None),
    ("POST", "/api/v1/auth/login", {"username": "asha", "password": PASSWORD * 10}),
    ("POST", "/api/v1/auth/login", {"username": "asha", "password": {"value": PASSWORD}}),
    ("POST", "/api/v1/auth/login", {"username": PASSWORD * 10, "password": PASSWORD, "otp": PASSWORD}),
    ("POST", "/api/v1/staff-users", {**STAFF, "role": PASSWORD}),
    ("PATCH", f"/api/v1/staff-users/{ANY_ID}", {"active": PASSWORD}),
]


@pytest.mark.parametrize(("method", "path", "body"), SECRET_REQUESTS)
async def test_a_rejected_phone_number_or_password_is_in_neither_the_response_nor_the_logs(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    method: str,
    path: str,
    body: Any,
) -> None:
    configure_logging("DEBUG")
    api = strict_api()
    response = await api.client.request(method, path, json=body)
    captured = capsys.readouterr()
    assert response.status_code == 422
    logs = captured.out + captured.err + caplog.text
    assert '"http_request"' in logs, "the access log line was captured"
    for text in (response.text, logs):
        assert "9876543210" not in text
        assert "correct horse" not in text
    assert api.calls == []


async def test_a_rejected_path_value_is_shown_as_its_name_in_the_instance_and_the_access_log(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    api = strict_api()
    _, body = await send(api, "DELETE", f"/api/v1/doctors/{ANY_ID}/leaves/{PHONE}")
    shown = f"/api/v1/doctors/{ANY_ID}/leaves/{{leave_id}}"
    assert body["instance"] == shown
    [line] = [json.loads(x) for x in capsys.readouterr().out.splitlines() if '"http_request"' in x]
    assert (line["path"], line["status"]) == (shown, 422)


# --- malformed JSON, very many errors, and the order of the checks ---


async def test_malformed_json_is_a_422_about_the_whole_body() -> None:
    api = strict_api()
    response = await api.client.post(
        "/api/v1/auth/login",
        content=f'{{"username": "asha", "password": "{PASSWORD}',
        headers={"Content-Type": "application/json"},
    )
    body = response.json()
    assert (response.status_code, named(body)) == (422, {"": "invalid_json"})
    assert body["error"]["details"] == {"fields": ["body"]}
    assert "correct horse" not in response.text


async def test_the_number_of_reported_errors_is_bounded() -> None:
    api = strict_api(signed_in=False)
    many = {f"field_{i}": i for i in range(MAX_REPORTED_ERRORS * 5)}
    _, body = await send(api, "POST", "/api/v1/auth/login", many)
    assert len(body["errors"]) == MAX_REPORTED_ERRORS
    assert len(body["error"]["details"]["fields"]) <= MAX_REPORTED_ERRORS


async def test_sign_in_and_role_are_checked_before_the_request_is_validated() -> None:
    stranger, receptionist = strict_api(signed_in=False), strict_api(role="receptionist")
    for path in ("/api/v1/audit?nope=1", "/api/v1/settings?nope=1"):
        assert (await stranger.client.get(path)).status_code == 401
        assert (await receptionist.client.get(path)).status_code == 403
    assert (await stranger.client.post("/api/v1/doctors", json={"nope": 1})).status_code == 401
    assert (await receptionist.client.post("/api/v1/doctors", json={"nope": 1})).status_code == 403


async def test_a_refusal_on_a_phase1_endpoint_keeps_the_envelope_that_the_dashboard_reads() -> None:
    """Until the dashboard reads problem details (frontend 12.13), a Phase 1 endpoint answers both shapes."""
    receptionist = strict_api(role="receptionist")
    phase1 = await receptionist.client.get("/api/v1/settings")
    phase2 = await receptionist.client.get(f"/api/v1/staff/{ANY_ID}")
    assert (phase1.status_code, phase2.status_code) == (403, 403)
    old, new = phase1.json(), phase2.json()
    assert set(old) == PROBLEM_KEYS - {"errors"} | {"error"}
    assert old["error"] == {"code": "FORBIDDEN", "message": old["detail"], "request_id": old["request_id"]}
    assert (new["code"], set(new)) == ("FORBIDDEN", PROBLEM_KEYS - {"errors"})
    assert receptionist.calls == []
