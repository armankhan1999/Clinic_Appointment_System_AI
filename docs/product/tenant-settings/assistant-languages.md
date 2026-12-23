# Assistant languages (admin guide)

Applies to stories E10-S05 (Hindi) and E10-S06 (regional languages). The languages are part of the assistant
settings (`PATCH /api/v1/assistant/settings`, permission `assistant.settings.manage`).

## Languages you can turn on

| Group | Languages | What it needs |
|---|---|---|
| Base | English (`en`), Hindi (`hi`, Devanagari or written in Latin letters) | Every plan |
| First wave | Marathi (`mr`) first; then Tamil (`ta`), Telugu (`te`), Bengali (`bn`), Kannada (`kn`), Gujarati (`gu`) | The regional languages plan feature, and a passed evaluation for that language |

## Why a request can be refused

- **403 `FEATURE_NOT_IN_PLAN`**: your plan does not include regional languages (feature `F10.regional`). Ask
  us to change the plan. Nothing is saved.
- **409 `LANGUAGE_NOT_CERTIFIED`**: the language has not passed its evaluation yet. A language is certified
  once at least 40 test conversations in that language pass within 5 points of the English result. Until
  then it cannot be turned on for any hospital. Nothing is saved. No regional language is certified yet.

The plan is checked first, then the certification. Both are checked by the server on every request, not only
on the screen.

## What patients get

- The assistant answers in the language and script the patient writes in, and keeps it for the conversation
  until the patient switches.
- If a patient writes in a language you have not turned on, the reply is in your default language and starts
  with the list of languages you offer, for example "I can chat with you in: English, हिन्दी."
- If an answer comes back in the wrong language or script, the assistant asks for it once more. If it is still
  wrong, the patient gets the standard "something went wrong" message and the chat goes to your staff.

## Your own wording of the fixed texts

The menu, error, handoff and emergency messages come from our approved set in each language. You can word them
your own way through `/api/v1/tenant/texts` (permissions `tenant.texts.read`, `tenant.texts.write` and
`tenant.texts.approve`); the Translations screen is being built:

1. One staff member writes the new wording; a different staff member approves it.
2. When a new English wording is approved, its translations are retired. The assistant drafts a translation for
   each other language you have turned on. A draft is never sent to patients.
3. Until someone approves a translation, patients in that language get your English wording.
4. Each wording must keep the placeholders of the original, such as `{number}`. The emergency message must also
   name 108 and 112; a wording without them is refused, and if one ever reaches the assistant it sends our
   standard emergency message instead.
