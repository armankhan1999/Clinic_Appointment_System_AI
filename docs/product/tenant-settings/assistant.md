# Assistant settings (admin guide)

Applies to story E10-S12. Languages have their own guide: [`assistant-languages.md`](assistant-languages.md).
Every change below is checked by the server, not only on the screen, and is written to the audit log without
full phone numbers or chat text.

## Defaults for a new hospital

| Setting | Default | Where it is changed |
|---|---|---|
| Assistant switched on | Off until an emergency number is set | `PATCH /api/v1/assistant/settings` (`assistant.settings.manage`) |
| Languages | English and Hindi | same |
| Handoff hours | 09:00-18:00 India time (`Asia/Kolkata`), Monday to Saturday | same |
| Emergency number, phrases, escalation | No number and no phrases until you add them; escalation after 2 minutes | `PATCH /api/v1/tenant/settings` (`settings.write`) |

The assistant cannot be switched on while the emergency number is empty: the request is refused and nothing
is saved. Changes to the assistant settings are audited as `settings.assistant.updated`, with before and after
hashes, the request id, IP and user agent.

## Emergency number and phrases

- **Number.** Every emergency reply names your casualty number together with 108 and 112, and tells the patient
  that staff have been told.
- **Phrases.** Add the words your patients use, for example `saans nahi aa rahi`. A phrase matches as whole
  words, in any script, ignoring case and punctuation, so "Saans nahi aa rahi!" matches and "saansnahi" does
  not. The filter runs before the AI on every message, even when the AI is switched off or staff own the chat.
- **When it takes effect.** On the patient's next message: saving publishes `tenant.settings_changed`, which
  clears the cached settings at once (otherwise they refresh within 30 seconds).
- **Evaluation.** Each phrase you add becomes an approved case in your emergency evaluation suite. A phrase you
  remove everywhere is retired from the suite; adding it back brings the case back. Not yet: a change saved
  through the older Phase 1 admin settings screen does not publish the event, so it waits for the 30-second
  refresh and does not update the suite.

## Branch casualty numbers

A branch may override the casualty number, the phrases and the escalation time
(`PATCH /api/v1/branches/{branch_id}/settings`). A patient of that branch who triggers an emergency is shown the
branch's number instead of the hospital's. A branch without an override uses the hospital's values.

## Approved answers

Approved answers (opening hours, parking, visiting rules and similar) are what the assistant quotes before it
searches documents. They are managed at `/api/v1/answers` with `answers.manage`.

1. One staff member writes or edits an answer. An edit to an approved answer is held as a pending change: the
   assistant keeps using the approved text.
2. A different staff member approves it. The author or proposer cannot approve their own text
   (403 `SEGREGATION_OF_DUTIES`). Every write carries `If-Match` with the answer's version, so an approval never
   lands on text the approver did not see (412 otherwise).
3. On approval the new text is used from the next message, and the old version stays in the answer's history
   (`GET /api/v1/answers/{answer_id}/versions`).

The assistant never takes a fee, a date or a clock time from an answer: fees come only from the fee master and
times only from the booking tools, and a reply that states one otherwise is replaced.
