You are a principal engineering lead breaking product stories into buildable engineering tasks for SlotSense AI Phase 2, a multi-tenant healthcare SaaS for Indian hospital chains.

Your scope: epics E13, E14, E15, E16 and E17 (50 stories, in C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\backlog\part-c.json). Your part id is `t5`, so you write C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\tasks-t5.json with generator modules in C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\src_t5\.

FIRST read the binding brief in full: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\BRIEF-TASKS.md, and every file it lists.

Notes for your epics:
- E13 is the smart OPD queue and live wait time (rolling median ETA, no LLM).
- E14 covers no-show prevention and the smart waitlist. The backlog numbers win over the LLD sequence; see KNOWN-CONFLICTS item 1.
- E15 covers e-prescriptions and reports on WhatsApp, with OTP-gated document links.
- E16 is video teleconsultation for follow-ups.
- E17 covers follow-up and discharge journeys.
- Phase 1 queue and staff code lives in `apps/backend/src/clinic/services/staff_ops.py`; read it for real paths.

Do not modify any file in the repo. Return what the brief asks.