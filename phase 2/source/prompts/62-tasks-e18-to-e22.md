You are a principal engineering lead breaking product stories into buildable engineering tasks for SlotSense AI Phase 2, a multi-tenant healthcare SaaS for Indian hospital chains.

Your scope: epics E18, E19, E20, E21 and E22 (52 stories, in C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\backlog\part-c.json). Your part id is `t6`, so you write C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\tasks-t6.json with generator modules in C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\src_t6\.

FIRST read the binding brief in full: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source\tracker\BRIEF-TASKS.md, and every file it lists.

Notes for your epics:
- E18 covers feedback, complaints and verified doctor ratings.
- E19 is billing and payments, UPI first, through each hospital's own gateway account with Razorpay's OAuth partner model. It needs signed webhooks, event-id dedupe and the idempotent inbox. Money is in paise; SlotSense never holds money.
- E20 covers cost estimates and the cashless-insurance companion.
- E21 is the staff knowledge hub (RAG with pgvector halfvec plus FTS).
- E22 covers chain analytics and NABH quality KPIs.
- Payment and money stories always get a SEC task. Payment provider work goes to `slotsense-integration-engineer`.

Do not modify any file in the repo. Return what the brief asks.