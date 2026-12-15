"""t5 open items after the update pass (12 Dec 2026): names still missing from the LLD, judgement calls,
criteria that need attention, and cross-part notes for the coordinator."""

NOT_IN_LLD_TABLES = [
    ("messages.purpose", "column + CHECK", "E14-S10 (created), E13-S10, E15-S12, E17-S09 (widen)",
     "the data LLD meter catalogue says purpose comes from the send record, but `messages` has no purpose column "
     "and Meta's status webhook only carries the message ID"),
    ("prescriptions.replaces_prescription_id, prescriptions.cancelled_at", "columns", "E15-S02",
     "backend LLD 7.3 uses replaces_prescription_id; data LLD 3.10 still describes version_no and supersedes_id, "
     "which the PO cancel-and-re-issue decision retired; the QR page needs the cancellation date"),
    ("partner_pharmacies.whatsapp_opt_in_at", "column", "E15-S11, E15-S05",
     "E15-S05-AC3 allows direct WhatsApp only to partners that opted in"),
]

NOT_IN_LLD_API = []

NOT_IN_LLD_OTHER = [
    ("feature override `F15.dictation` (off by default; switched on by SlotSense operations)", "E15-S09",
     "entitlement catalogue"),
]

JUDGEMENT_CALLS = [
    ("E13-S01", "E13-S01-T04 no longer depends on E08-S04: it publishes `Queue.check_in(source='scan_share')` on the "
     "scheduling contract, which E08-S04-T03 calls. A dependency in either direction between the two stories' "
     "tasks would recreate the cycle E08-S04-T01 -> E13-S01 -> E08-S04."),
    ("E13-S01, E15-S04, E15-S06, E16-S03, E16-S04", "Overlaps removed by depending on the other part's task and "
     "building only the difference: arrive endpoint and IDENTIFIERS_REQUIRED (E07-S01-T02/T04/T05/T07), the "
     "patient document viewer (P8-S05-T02/T03/T04/T06), the visit page and consent call (P8-S06-T03/T04/T05/T07)."),
    ("E14-S02, E14-S04", "R1 stories cannot depend on R2 tasks: E14-S02-AC7 (HIS pending path, E04-S04-T02) and "
     "E14-S04-AC4 (pay-to-confirm, E19-S02) are built on the R1 local hold and pass in the R2 suite."),
    ("E13-S07, E14-S08", "One activation API for every model kind (`/api/v1/prediction-models`, permission "
     "`models.activate`) is built in E13-S07-T05 and reused by E14-S08-T03; E14-S08 lists no FE layer, so its "
     "approval is through the staff API (E13-S07 has a screen)."),
    ("E13-S10, E14-S10, E15-S12, E17-S09", "No purpose meters: the one `meter.whatsapp_message` or "
     "`meter.sms_segment` event per message carries `attributes.purpose`; E14-S10-T02 (R1) extends the E03-S09-T02 "
     "consumer to copy it from `messages.purpose`. The DB tasks of these stories create or widen that column, "
     "because each story still lists a DB layer."),
    ("E14-S04", "New criterion AC7 is built by the appended task E14-S04-T07 (Not me, lapsed confirm window, "
     "front-desk work item) and covered by E14-S04-T04 (button), T05 (SEC) and the QA task T06."),
    ("E14-S04", "Appended E14-S04-T08 (the payment-hold and overbooking columns of `appointments` in revision 0017) and "
     "T09 (revision 0018), because no task wrote revision 0018 and data LLD 4.6 places it in R1 (E14); the guard backs "
     "AC2 and the pay-to-confirm hold of AC4. E04-S04-T01 (R2) now depends on T09."),
    ("E16-S02", "Appended E16-S02-T06 creates `teleconsults` (no task in any part did); E16-S02-T01, E16-S03-T01 and "
     "E16-S06-T01 depend on it."),
    ("E15-S09", "The dictation eval set is platform-wide (it gates the switch for every tenant) yet AC2 names the "
     "Quality and NABH coordinator as owner; tasks treat the pilot hospitals' coordinator as the approver."),
    ("E17-S05", "AC4 still says the prescription is amended into a new version; tasks follow the PO rule that a "
     "correction cancels and re-issues, so reminders move to the replacement prescription."),
    ("E13-S03, E13-S04, E13-S05, E14-S05, E14-S06, E14-S07, E15-S02, E15-S06, E15-S08, E16-S05, E16-S06, E17-S05",
     "Unchanged from the first pass: DB tasks added where criteria need storage but the story lists no DB layer."),
    ("E13-S07", "Unchanged: FE tasks added (ETA accuracy and model approval screen) although the story lists no FE layer."),
]

CRITERIA_ATTENTION = [
    ("every accessibility criterion", "manual", "The NVDA and TalkBack part is a manual pass QA records per release "
     "(reworded in PO-CHANGES); the rest runs in CI."),
    ("E16-S03-AC1", "manual", "Real-device run on Android Chrome and iOS Safari recorded per release."),
    ("E16-S06-AC1, E15-S12-AC2", "staging or production only", "ICE candidate check and S3 Inventory comparison."),
    ("E15-S09-AC1, AC2", "blocked", "Dictation stays off until the Vertex AI terms are confirmed and 200 approved "
     "synthetic eval items exist."),
    ("E14-S02-AC7, E14-S04-AC4", "R2 suite", "R1 stories whose criterion needs an R2 capability."),
    ("E13-S08-AC1", "confirm", "Late-arrival clock rule is the PO reading of NABH PSQ.3c; the Quality and NABH "
     "coordinator confirms before the first submission (story notes)."),
]

CROSS_PART_NOTES = [
    "E08-S04-T01 (t3) depends on the whole story E13-S01; it needs only E13-S01-T01 (`queue_tokens`). "
    "E08-S04-T03 should depend on E13-S01-T04 (the check-in contract it calls).",
    "P8-S05-T01 (t1) depends on the whole story E15-S01; it needs only E15-S01-T01 (`document_deliveries`).",
    "P8-S06-T03 (t1) reads `teleconsults`; it should depend on E16-S02-T06.",
    "E08-S05-T01 (t3) adds `documents.appointment_id` in revision 0024; it should depend on E15-S01-T01.",
    "E04-S04-T01 (t3) checks `slot_holds` kind `his`; the table is created by E14-S04-T01 (R1).",
    "E22-S01-T01 (t6, R3) creates `kpi_daily` and `fact_opd_visits`; E13-S08-T01 (R2) creates them first.",
    "E11-S07-T02 (t4) and E22-S03-T01, E22-S04-T01 (t6) depend on whole t5 stories (E14-S01, E14-S04, E13-S08); "
    "narrowing them to exact task ids is the owning part's change.",
    "E18-S10 (survey messages) should widen `messages.purpose` with `survey` (E14-S10-T01 creates the column).",
    "E03-S09-T02 (t2) is extended by E14-S10-T02 to copy `messages.purpose` into the usage event.",
]
