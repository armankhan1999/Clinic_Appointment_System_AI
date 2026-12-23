# Doctor profile fields patients see (admin guide)

Applies to story E09-S08. The setting is `profiles.visible_fields` in the hospital settings
(`PATCH /api/v1/tenant/settings` with `{ "profiles": { "visible_fields": [...] } }`, permission `settings.write`,
`If-Match`). A hospital chooses which published fields of a doctor's profile appear to patients.

## Fields

| Field | Shown by default | Can be hidden |
|---|---|---|
| `photo`, `qualifications`, `specialty`, `department`, `languages`, `consult_modes`, `bio`, `fee`, `hpr_id` | yes | yes |
| `registration_council`, `registration_number` | yes | no: the NMC rules need them on every public profile |

The list you send replaces the whole list. A field missing from it is hidden. A list without both registration
fields is refused with `422 required_field_cannot_be_hidden` (pointer `/profiles/visible_fields`), and nothing is
saved. Each field may appear once, and an unknown name is refused with `422`. Hiding a field needs
`settings.write` for the whole hospital.

## Where it applies

The server leaves a hidden field out of the directory's entries (`clinic.org.app.directory`), which feed the
public directory and profile pages (`GET /api/patient/v1/doctors`, `/doctors/{slug}`) and the doctor card a patient
receives and forwards (E09-S04). The value never leaves the server, so a hidden field cannot be read from the page
source or the network tab.

A doctor's bio appears only after it is approved. When an AI draft helped write it, patients see the
"AI-assisted" label.
