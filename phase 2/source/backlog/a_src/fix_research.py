"""Apply design-brief section 11 research corrections to the part-a sources (one-off)."""

from pathlib import Path

HERE = Path(__file__).parent

I16 = " " * 16
I20 = " " * 20


def ac_block(given: str, when: str, then: str) -> str:
    return f'{I16}ac(\n{I20}"{given}",\n{I20}"{when}",\n{I20}"{then}",\n{I16}),\n'


TIME_OLD = "Not verified: whether Amazon Time Sync Service satisfies the CERT-In clock-synchronisation direction"
TIME_NEW = (
    "CERT-In requires clocks synced to NIC or NPL time servers and allows UTC when the time zone is recorded "
    "(design brief section 11). Not verified: whether Amazon Time Sync Service meets that direction or a "
    "NIC/NPL-traceable source is needed"
)

EDITS = {
    "people.py": [
        (
            "ICMR RFP 2026 (99.9%); Odisha RFP 2026 (>= 99%, penalties below 99.9%)",
            "ICMR RFP 2026 (99.9%); Odisha RFP 2026 (>= 99%, penalties below 99.9%). Supabase offers a 99.9% uptime SLA only on its Enterprise plan (design brief section 11), so production needs that plan or another database host",
        ),
        (
            "Design brief section 7. Not verified: whether Supabase point-in-time recovery and cross-region options can meet a 5-minute RPO for a restore in `ap-south-2`; the first drill must measure it",
            "Design brief section 7. Supabase keeps backups in the project's region and point-in-time restores cause downtime (design brief section 11), so the region-loss RPO depends on our own replicated dumps or a cross-region replica. Not verified: whether Supabase can run a read replica in `ap-south-2` that meets a 5-minute RPO; the first drill must measure it",
        ),
        (
            'and the AWS Config region inventory"',
            'and the AWS Config region inventory. Supabase platform logs are stored in the EU, so SQL text never carries personal data (parameterised queries only, `log_statement` off for app roles, no pgaudit on tables with personal data), checked on a sample each quarter"',
        ),
        (
            '"ADR-228; BRD F2"',
            '"ADR-228; BRD F2; design brief section 11 (Supabase Data Residency FAQ v1, 6 Oct 2026; staying on Supabase is an open owner decision, ADR-203 re-check)"',
        ),
        (
            "Features doc F2 (90-day rights handling, from Khaitan's summary of the DPDP Rules); internal target Proposed. Not verified against the Rules text",
            "DPDP Rules 2025 r.14(3): 90 days is the ceiling for grievance responses, with no separate shorter deadline for access, correction or erasure (design brief section 11, from the research notes); internal target Proposed",
        ),
        (TIME_OLD, TIME_NEW),
        (
            "no API keys; caching and data-storage features off; no Google Search grounding on patient flows",
            "no API keys; implicit caching off project-wide (`cacheConfig` with `disableCache: true`); no Google Search grounding on patient flows",
        ),
        (
            "\"ADR-213; features doc (free-tier content is used to improve Google's products)\"",
            "\"ADR-213; features doc (free-tier content is used to improve Google's products); design brief section 11 (implicit caching is on by default; abuse-monitoring prompt logging is waived only under a Google Cloud Master Agreement; in-India processing is guaranteed only with Single Zone Provisioned Throughput)\"",
        ),
    ],
    "p1_p4.py": [
        (
            '"MeitY empanelment of the hosting for government buyers (Not verified; tracked under P7)",',
            "\"MeitY empanelment paperwork for government buyers (AWS Mumbai and Hyderabad are empanelled under AWS India, design brief section 11; Supabase's status is not verified; tracked under P7)\",",
        ),
        (
            '"Not verified: Supabase cross-region options may not meet a 5-minute RPO; the first drill must measure it",',
            "\"Supabase keeps backups in the project's region and point-in-time restores cause downtime (design brief section 11), so a 5-minute RPO after region loss needs a cross-region replica. Not verified: whether Supabase can run a read replica in `ap-south-2`; the first drill must measure the real RPO\",\n"
            '        "Supabase platform logs are stored in the EU (Data Residency FAQ v1, 6 Oct 2026): SQL text must never carry personal data, and staying on Supabase or moving production to Amazon RDS or Aurora in Mumbai is an open owner decision (ADR-203 re-check)",\n'
            "        \"Supabase's 99.9% uptime SLA is Enterprise-only and AWS PrivateLink starts at the Team plan (design brief section 11): both are cost items\",\n"
            '        "Hyderabad (`ap-south-2`) is an opt-in region with lower SQS FIFO and EventBridge Scheduler quotas; request increases before the first game day",',
        ),
        (
            "Any use of a break-glass user pages on-call.",
            "Any use of a break-glass user pages on-call. Hyderabad (`ap-south-2`) is an opt-in region and must be enabled in each workload account (design brief section 11).",
        ),
        (
            '"ECS tasks in `ap-south-1` connect through the Supabase pooler",',
            '"ECS tasks in `ap-south-1` connect to the Supabase pooler over AWS PrivateLink (Team plan or above)",',
        ),
        (
            f'"connect time p95 is under 500 ms (Proposed) and `/readyz` passes within its 5 s budget",\n{I16}),\n',
            f'"connect time p95 is under 500 ms (Proposed) and `/readyz` passes within its 5 s budget",\n{I16}),\n'
            + ac_block(
                "Supabase platform logs are stored in the EU (design brief section 11)",
                "the app and migrator roles are configured",
                "`log_statement` is off for them, pgaudit is not enabled on tables holding personal data, and a CI check rejects SQL built by string formatting, so no personal data reaches those logs",
            ),
        ),
        (
            "The 5.0-5.25 s Paris connect time comes from the design brief. Not verified: Supabase private networking options in `ap-south-1` for our plan, and the Postgres major version offered there.",
            "The 5.0-5.25 s Paris connect time comes from the design brief. New Supabase projects in `ap-south-1` run Postgres 17; a project's region cannot change, and Storage objects, Edge Functions, settings and the Vault root key are not carried by a dump; in Supavisor transaction mode asyncpg's statement cache must be disabled (design brief section 11).",
        ),
        (
            '"point-in-time recovery is on for the prod project"',
            '"point-in-time recovery is on for the staging and prod projects"',
        ),
        (
            '"the operator restores to a time 10 minutes ago into a new project"',
            '"in the quarterly drill the operator restores staging to a time 10 minutes ago"',
        ),
        (
            '"the restore completes and matches the source at that time (row counts and the last 10 audit rows)"',
            '"the restore completes, matches the source at that time (row counts and the last 10 audit rows), and the downtime it caused is recorded"',
        ),
        (
            "Not verified: Supabase PITR granularity and cross-region restore options on our plan. The first drill must measure the real RPO and RTO and report them honestly.",
            "Supabase PITR costs about $100-$400 a month for 7-28 days, stops daily backups when enabled, causes downtime on restore and keeps backups in the project's region (design brief section 11), so the cross-region copy is our own dump. Not verified: whether a Supabase read replica in `ap-south-2` is offered; without one, region-loss RPO is up to a day. The first drill must measure the real RPO and RTO and report them honestly.",
        ),
        (
            "Webhook URLs registered with Meta, Razorpay, ABDM and HIS vendors must use hostnames that move with DNS; confirm each provider accepts this.",
            "Webhook URLs registered with Meta, Razorpay, ABDM and HIS vendors must use hostnames that move with DNS; confirm each provider accepts this. Request higher SQS FIFO and EventBridge Scheduler quotas in `ap-south-2` in advance (lower defaults in that opt-in region; design brief section 11).",
        ),
        (
            '"the tenant catalog to route a tenant to a dedicated Supabase project and its own customer-managed KMS key, with the same code and migrations (ADR-205)"',
            '"the tenant catalog to route a tenant to a dedicated database (a dedicated Supabase project, or Amazon RDS or Aurora PostgreSQL in Mumbai with a customer-managed KMS key when the contract requires one), with the same code and migrations (ADR-205)"',
        ),
        (
            "\"C's customer-managed KMS key is disabled by the customer\"",
            "\"C's customer-managed KMS key (for its RDS database, documents and integration secrets) is disabled by the customer\"",
        ),
        (
            "Decision 3 in the features doc (offer dedicated from day one, or build it for the first chain that needs it) is still open.",
            "Decision 3 in the features doc (offer dedicated from day one, or build it for the first chain that needs it) is still open. Supabase offers no customer-managed keys (design brief section 11), so the key option needs RDS or Aurora, and the app must stay plain Postgres (no Supabase Auth, Storage, Realtime, Data API or Edge Functions).",
        ),
        (
            '"Chains may run several identity providers; group-to-role mapping needs care to avoid over-granting",',
            '"Chains may run several identity providers; group-to-role mapping needs care to avoid over-granting",\n'
            "        \"Cognito's managed-login session cookie lasts a fixed 1 hour, Plus threat protection does not evaluate federated (SSO) users, and a pool has one replica region whose replicas cannot reset passwords or use TOTP (design brief section 11). Not verified: whether `ap-south-2` can be that replica\",",
        ),
        (
            f'"every field and error is labelled and announced, focus is visible and contrast is at least 4.5:1",\n{I16}),\n',
            f'"every field and error is labelled and announced, focus is visible and contrast is at least 4.5:1",\n{I16}),\n'
            + ac_block(
                "Cognito app clients can write every user attribute by default (design brief section 11)",
                "the app client's Terraform is checked in CI",
                "the client has no write permission on any custom attribute, and tenant, role and scope come only from our database",
            ),
        ),
        (
            "\"Not verified: each provider's webhook signature header, algorithm and retry schedule\",",
            '"Meta retries webhooks for up to 7 days and Razorpay for 24 hours before disabling the endpoint (design brief section 11), so deduplication keys must outlive the longest retry window. Not verified: signature and retry details for Telegram, ABDM, SMS providers and HIS vendors",',
        ),
        (
            f'"it returns 200 and does not enqueue it again",\n{I16}),\n',
            f'"it returns 200 and does not enqueue it again",\n{I16}),\n'
            + ac_block(
                "deduplication records for each provider",
                "the cleanup job runs",
                "records are kept at least 8 days (Proposed; longer than Meta's 7-day retry window) and only then removed",
            ),
        ),
        (
            "Not verified: each provider's signature header, algorithm and retry schedule (Meta WhatsApp, Razorpay, Telegram secret token, ABDM, HIS vendors); confirm in their docs during build.",
            "Meta signs with `X-Hub-Signature-256` (HMAC-SHA256 with the App Secret) and retries for up to 7 days; Razorpay signs with `X-Razorpay-Signature` (HMAC-SHA256 with the webhook secret), expects an answer within 5 s, retries for 24 hours and then disables the webhook, and sends `x-razorpay-event-id` for deduplication (design brief section 11). Not verified: the details for Telegram, ABDM, SMS providers and HIS vendors.",
        ),
        (
            f'"it sends the message to the DLQ with reason `unsupported_version` instead of guessing",\n{I16}),\n',
            f'"it sends the message to the DLQ with reason `unsupported_version` instead of guessing",\n{I16}),\n'
            + ac_block(
                "a payload larger than 256 KB (the design limit for SQS messages, design brief section 11)",
                "it is published",
                "the payload is stored in S3 under the tenant's prefix with SSE-KMS and the message carries only a pointer",
            ),
        ),
    ],
    "p5_p8.py": [
        (
            'plan_gate=INTERNAL,\n        ),\n        story(\n            "P5-S02",',
            'plan_gate=INTERNAL,\n            notes="No X-Ray SDK (maintenance mode since 25 Feb 2026): traces go over OTLP through ADOT to the CloudWatch and X-Ray backend. Amazon Managed Grafana is not offered in Mumbai or Hyderabad, so dashboards live in CloudWatch or a self-hosted Grafana in Mumbai (design brief section 11).",\n        ),\n        story(\n            "P5-S02",',
        ),
        (TIME_OLD, TIME_NEW),
        (
            '"Not verified: whether `gemini-3.5-flash-lite` processing is guaranteed in India without provisioned throughput (the features doc says only provisioned throughput guarantees it)",',
            '"In-India processing for `gemini-3.5-flash-lite` and `gemini-3.5-flash` is guaranteed only with Single Zone Provisioned Throughput, bought through Google sales with no latency SLO (design brief section 11): a cost and procurement item for tenants that need the guarantee",',
        ),
        (
            '"Not verified: the Vertex controls for turning off data caching and storage",',
            '"Implicit caching is on by default and must be turned off project-wide; abuse-monitoring prompt logging is waived only under a Google Cloud Master Agreement, a procurement item (design brief section 11)",',
        ),
        (
            '"it refuses to start if the location is not `asia-south1`, if Search grounding is enabled for a patient flow, or if an API-key variable such as `GEMINI_API_KEY` is set",',
            "\"it refuses to start if the location is not `asia-south1`, if Search grounding is enabled for a patient flow, or if an API-key variable such as `GEMINI_API_KEY` is set; a daily check alerts if the project's implicit caching is not disabled\",",
        ),
        (
            "Not verified: the exact Vertex settings for disabling data caching and storage (features doc: default settings allow both); confirm on the Vertex data-governance page before build.",
            "Implicit caching is on by default; turn it off with the project-wide `cacheConfig` PATCH (`disableCache: true`). Workload identity federation from Fargate needs a custom `AwsSecurityCredentialsSupplier` (google-auth >= 1.27.0), and `google-genai` accepts `credentials=` (design brief section 11).",
        ),
        (
            "The ABHA number format in the example is illustrative.",
            "The ABHA number format in the example is illustrative. Presidio 2.2.366's India recognisers (Aadhaar, PAN, voter ID, passport, vehicle registration, GSTIN) are off by default and must be enabled; it has no ABHA or UHID recogniser, so we write both (design brief section 11).",
        ),
        (
            "Not verified: the Langfuse server version and backing stores that SDK 5.3 expects, and which features need an enterprise licence (the features doc says some do).",
            "Langfuse v4 needs ClickHouse 25.12+, Postgres 15+, Redis 7+ and S3; retention policies, server-side masking and audit logs need the Enterprise licence (design brief section 11), so masking is client-side (Presidio plus the SDK `mask` hook) and the 90-day retention and erasure deletions are our own jobs.",
        ),
        (
            '"MeitY cloud empanelment for government buyers (Not verified)",',
            '"MeitY cloud empanelment paperwork for government buyers (AWS Mumbai and Hyderabad are empanelled under AWS India, design brief section 11)",',
        ),
        (
            "Not verified: the WASA checklist contents, and whether one WASA covers every tenant's facilities under one vendor client ID (flagged as unverified in the features doc).",
            "One ABDM vendor client can serve many facilities, each linked by Bridge ID with the `X-HIP-ID` header (design brief section 11). Not verified: the WASA checklist contents, and whether one WASA covers every tenant's facilities.",
        ),
    ],
}


def main() -> None:
    results = {}
    for name, edits in EDITS.items():
        text = (HERE / name).read_text(encoding="utf-8")
        for old, new in edits:
            count = text.count(old)
            if count != 1:
                raise SystemExit(f"{name}: expected 1 match, found {count}: {old[:80]!r}")
            text = text.replace(old, new)
        results[name] = text
    for name, text in results.items():
        (HERE / name).write_text(text, encoding="utf-8")
        print(f"{name}: {len(EDITS[name])} edits applied")


if __name__ == "__main__":
    main()
