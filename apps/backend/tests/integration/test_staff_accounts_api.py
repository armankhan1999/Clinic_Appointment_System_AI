"""Invitations, session lists, the second factor and offboarding through the real API and database
(P3-S02-AC1, AC3; P3-S03-AC2; P3-S06; P3-S07-AC1)."""

import re

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api_harness import api_client
from .test_staff_roles_api import MAIN, STAFF, WHITEFIELD, Hospital, hospital
from .test_staff_sign_in_api import LOGIN, ME, PASSWORD, VERIFY, World, world

__all__ = ["hospital", "world"]

LOOK, ACCEPT = "/api/v1/auth/invitations/look", "/api/v1/auth/invitations/accept"
SESSIONS = "/api/v1/auth/sessions"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"


def token_in_mail(world: World) -> str:
    """The token sits behind the "#", which no browser sends to a server."""
    found = re.search(r"https://staff\.example\.test/accept-invitation#([\w-]+)", world.mail.mails[-1].text)
    assert found is not None
    return found.group(1)


def codes(*answers: httpx.Response) -> list[tuple[int, str]]:
    return [(each.status_code, each.json()["code"]) for each in answers]


async def test_only_the_reader_of_the_mailbox_opens_an_invited_account(
    hospital: Hospital, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    world, admin = hospital.world, hospital.world.client
    await hospital.hire("vikram", hospital.role("branch_admin", WHITEFIELD))
    body = {
        "email": " Kiran@Sunrise.example",
        "display_name": "Kiran Das",
        "roles": [hospital.role("front_desk_executive", WHITEFIELD)],
    }
    async with hospital.desk("vikram") as vikram:
        elsewhere = [
            {**body, "roles": [hospital.role(*role)]} for role in (("chain_admin",), ("nurse", MAIN))
        ]
        refused = [await vikram.post(f"{STAFF}/invitations", json=each) for each in elsewhere]
        invited = await vikram.post(f"{STAFF}/invitations", json=body)
        twice = await vikram.post(f"{STAFF}/invitations", json=body)
    assert [each.status_code for each in refused] == [403, 403]
    assert invited.status_code == 201, invited.text
    kiran = invited.json()["staff_id"]
    assert world.mail.mails[-1].to == "kiran@sunrise.example"
    first = token_in_mail(world)
    shown = (await admin.get(f"{STAFF}/{kiran}")).json()
    assert (shown["invitation_open"], shown["mfa_factor"]) == (True, None)

    again = f"{STAFF}/{kiran}/invitations/resend"
    too_soon = await admin.post(again, json={})
    await hospital.run("update staff_invitations set created_at = created_at - interval '2 minutes'")
    assert (await admin.post(again, json={})).status_code == 200
    token = token_in_mail(world)
    async with api_client(world.settings, session_factory, mail=world.mail) as guest:
        forged = token[:-1] + ("A" if token[-1] != "A" else "Q")
        dead = [await guest.post(LOOK, json={"token": each}) for each in (first, forged, "x")]
        page = (await guest.post(LOOK, json={"token": token})).json()
        weak = await guest.post(ACCEPT, json={"token": token, "password": "short"})
        accepted = await guest.post(ACCEPT, json={"token": token, "password": PASSWORD})
        replay = await guest.post(ACCEPT, json={"token": token, "password": "another long password"})
        me = await world.sign_in(guest, "kiran@sunrise.example")
    assert codes(twice, too_soon, *dead, replay) == [
        (409, "CONFLICT"),
        (429, "RATE_LIMITED"),
        *[(400, "INVITATION_INVALID")] * 4,
    ]
    assert (page["hospital"], page["display_name"], page["email"]) == (
        "Any Hospitals",
        "Kiran Das",
        "kiran@sunrise.example",
    )
    assert (weak.status_code, accepted.status_code) == (422, 204)
    assert "set-cookie" not in accepted.headers, "a password alone opens nothing"
    assert [each["role"] for each in me["scopes"]] == ["front_desk_executive"]
    shown = (await admin.get(f"{STAFF}/{kiran}")).json()
    assert (shown["invitation_open"], shown["mfa_factor"]) == (False, "email_otp")
    rows = await hospital.run("select action from audit_log where actor_id = :kiran order by ts", kiran=kiran)
    assert [row.action for row in rows] == [
        "staff.invitation_accepted",
        "auth.mfa_enrolled",
        "auth.signed_in",
    ]
    linked = await admin.post(again, json={})
    assert codes(linked) == [(409, "CONFLICT")]


async def test_people_and_their_admin_see_and_end_sessions(hospital: Hospital) -> None:
    """P3-S06-AC1, AC2, AC4: the very next request of an ended session is refused."""
    neha = await hospital.hire("neha", hospital.role("front_desk_executive", WHITEFIELD))
    ravi = await hospital.hire("ravi", hospital.role("front_desk_executive", MAIN))
    await hospital.hire("vikram", hospital.role("branch_admin", WHITEFIELD))
    async with (
        hospital.desk("neha") as desk,
        hospital.desk("neha") as phone,
        hospital.desk("vikram") as admin,
    ):
        phone.headers["User-Agent"] = CHROME
        await hospital.world.sign_in(phone, "neha@sunrise.example")  # a third session, with a known browser
        mine = (await desk.get(SESSIONS)).json()["items"]
        other = next(each for each in mine if each["device"] == "Chrome on Windows")
        stranger = (await admin.get(SESSIONS)).json()["items"][0]["id"]
        not_mine = await desk.delete(f"{SESSIONS}/{stranger}")
        ended = await desk.delete(f"{SESSIONS}/{other['id']}")
        assert (await phone.get(ME)).status_code == 401
        assert (await desk.get(ME)).status_code == 200

        seen = await admin.get(f"{STAFF}/{neha}/sessions")
        hidden = [await admin.request(method, f"{STAFF}/{ravi}/sessions") for method in ("GET", "DELETE")]
        closed = await admin.delete(f"{STAFF}/{neha}/sessions")
        assert (await desk.get(ME)).status_code == 401

        await hospital.world.sign_in(desk, "neha@sunrise.example")
        await hospital.world.sign_in(phone, "neha@sunrise.example")
        everywhere = await desk.post(f"{SESSIONS}/revoke-all")
        assert [(await each.get(ME)).status_code for each in (desk, phone)] == [401, 401]
    assert [each["current"] for each in mine].count(True) == 1
    assert len(mine) == 3
    assert "user_agent" not in other, "only the short name leaves the server"
    assert (not_mine.status_code, ended.status_code) == (404, 204)
    assert len(seen.json()["items"]) == 2
    assert [each.status_code for each in hidden] == [404, 404]
    assert (closed.status_code, everywhere.status_code) == (204, 204)
    events = await hospital.run(
        "select payload ->> 'extent' as extent, payload ->> 'reason' as reason from outbox_events "
        "where event_type = 'session.revoked' and aggregate_id = :neha order by id",
        neha=neha,
    )
    assert [tuple(each) for each in events][-3:] == [("one", "logout"), ("all", "admin"), ("all", "logout")]


async def test_a_reset_factor_and_a_leaver_lose_every_session_at_once(hospital: Hospital) -> None:
    """P3-S02-AC3, P3-S07-AC1. Both need a fresh sign-in of the administrator and nobody does it to
    themselves."""
    world, admin = hospital.world, hospital.world.client
    neha = await hospital.hire("neha", hospital.role("front_desk_executive", WHITEFIELD))
    await hospital.hire("vikram", hospital.role("branch_admin", WHITEFIELD))
    ravi = await hospital.hire(
        "ravi", hospital.role("front_desk_executive", WHITEFIELD), hospital.role("front_desk_executive", MAIN)
    )
    asha = world.staff[world.north]
    async with hospital.desk("neha") as desk, hospital.desk("vikram") as vikram:
        above = await vikram.post(f"{STAFF}/{asha}/deactivate")
        wider = [await vikram.post(f"{STAFF}/{ravi}/{each}") for each in ("mfa-reset", "deactivate")]
        assert (await admin.post(f"{STAFF}/{neha}/mfa-reset")).status_code == 200
        assert (await desk.get(ME)).status_code == 401
        await world.sign_in(desk, "neha@sunrise.example")
        waiting = await world.begin(desk, "neha@sunrise.example")

        myself = await admin.post(f"{STAFF}/{asha}/deactivate")
        await world.platform("update staff_sessions set mfa_at = mfa_at - interval '6 minutes'")
        stale = await admin.post(f"{STAFF}/{neha}/deactivate")
        assert (await desk.get(ME)).status_code == 200, "a refused change changes nothing"
        await world.sign_in()
        gone = await admin.post(f"{STAFF}/{neha}/deactivate")
        repeated = await admin.post(f"{STAFF}/{neha}/deactivate")
        assert (await desk.get(ME)).status_code == 401
        late = await desk.post(VERIFY, json=waiting)
        back = await desk.post(LOGIN, json={"email": "neha@sunrise.example", "password": PASSWORD})
    assert (above.status_code, myself.status_code) == (404, 403)
    assert [each.status_code for each in wider] == [403, 403], (
        "Ravi also works at a branch Vikram does not run"
    )
    assert codes(stale) == [(401, "STEP_UP_REQUIRED")]
    assert (gone.status_code, gone.json()["active"], gone.json()["roles"]) == (200, False, [])
    assert repeated.status_code == 200
    assert codes(late) == [(400, "LOGIN_STATE_INVALID")]
    assert back.status_code == 401
    rows = await hospital.run("select status from memberships where staff_user_id = :neha", neha=neha)
    assert {row.status for row in rows} == {"ended"}
    audited = await hospital.run(
        "select action from audit_log where args_json ->> 'staff_user_id' = :neha "
        "and action in ('auth.mfa_reset', 'staff.offboarded') order by ts",
        neha=str(neha),
    )
    assert [row.action for row in audited] == ["auth.mfa_reset", "staff.offboarded"]
    [identity] = await world.platform(
        "select i.status, i.password_hash, x.status as link from staff_identities i "
        "join staff_identity_index x on x.cognito_sub = 'local:' || i.id "
        "where x.staff_user_id = :neha",
        neha=neha,
    )
    assert tuple(identity) == ("disabled", None, "disabled")


async def test_giving_admin_access_or_sending_an_invitation_elsewhere_needs_a_fresh_sign_in(
    hospital: Hospital,
) -> None:
    """An unattended screen must not create an administrator or send someone's access to another mailbox.
    Ordinary roles and the address on file need no fresh sign-in."""
    world, admin = hospital.world, hospital.world.client
    neha = await hospital.hire("neha", hospital.role("front_desk_executive", WHITEFIELD))
    lead = {
        "email": "lead@sunrise.example",
        "display_name": "Lead Admin",
        "roles": [hospital.role("branch_admin", WHITEFIELD)],
    }
    desk = {**lead, "email": "desk2@sunrise.example", "roles": [hospital.role("front_desk_executive", MAIN)]}
    await world.platform("update staff_sessions set mfa_at = mfa_at - interval '6 minutes'")
    stale = await admin.post(f"{STAFF}/invitations", json=lead)
    moved = {"email": "other@sunrise.example"}
    elsewhere = await admin.post(f"{STAFF}/{neha}/invitations/resend", json=moved)
    plain = await admin.post(f"{STAFF}/invitations", json=desk)
    await world.sign_in()
    fresh = await admin.post(f"{STAFF}/invitations", json=lead)
    assert codes(stale, elsewhere) == [(401, "STEP_UP_REQUIRED")] * 2
    assert (plain.status_code, fresh.status_code) == (201, 201), (plain.text, fresh.text)
    [(invited,)] = await hospital.run("select count(*) from staff_users where email = 'lead@sunrise.example'")
    assert invited == 1
