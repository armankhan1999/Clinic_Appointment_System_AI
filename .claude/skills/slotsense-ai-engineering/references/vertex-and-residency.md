# Vertex AI in Mumbai, residency and platform terms (ADR-213, ADR-228)

All facts below were read by the research team on 10-12 Dec 2026 from the URLs given. Google renames and
retires models often: re-check the pages before relying on a model, date or capability.

## Endpoint is not residency

- "Endpoints don't guarantee data residency or in-region ML processing."
  https://docs.cloud.google.com/gemini/platform/resources/locations
- The **global endpoint gives no residency guarantee**; never use it for SlotSense traffic.
  https://docs.cloud.google.com/gemini/platform/resources/data-residency
- India (`asia-south1`) has an ML-processing commitment for exactly: `gemini-3.5-flash-lite`,
  `gemini-3.5-flash`, `gemini-2.5-flash` (128k context) and `text-embedding-005`. No commitment for the Live
  models, `gemini-3.8-flash`, `gemini-embedding-001`, `gemini-embedding-2`, Chirp. (Same page.)
- "Regional online ML processing outside the US and EU requires **Single Zone Provisioned Throughput**"
  (SZPT). Standard PayGo, Priority PayGo, Flex, regular Provisioned Throughput, the **Live API**, count
  tokens, Grounding with Google Search, tuning, RAG Engine and thought summaries are **not** guaranteed.
  Batch inference and SZPT are. "If a capability is not explicitly listed, ML processing is not guaranteed."
  https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities
- SZPT: bought through a Google Cloud account representative; overflow is processed in-region and billed
  at pay-as-you-go; **not covered by the latency SLO**; no fine-tuning.
  https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/szpt
- Throughput per GSU: `gemini-3.5-flash-lite` 3,360 tokens/s, `gemini-3.5-flash` 675 tokens/s; minimum
  1 GSU. https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/supported-models
- SZPT price: Not verified (sales quote). Size it from measured tokens per tenant before buying.

## Models

| Model | Use | Lifecycle (https://docs.cloud.google.com/gemini/platform/models/model-versions) |
|---|---|---|
| `gemini-3.5-flash-lite` | Default for chat turns (current `.env.example` model) | Released 21 Jul 2026; retires 21 Jul 2027 or later |
| `gemini-3.5-flash` | Hard turns, routed by the supervisor | Released 19 May 2026; retires 19 May 2027 or later |
| `gemini-2.5-*` | Do not use | Listed retirement 20 Oct 2026 (passed) |
| `text-embedding-005` | Embeddings of text that may hold patient data | Retires 1 Apr 2027; English and code only, up to 768 dimensions |

Every model or SDK change (`google-genai` 2.34.0 to 3.9.0 is planned in the BRD) runs the full eval suite
before and after, and rolls out tenant by tenant.

## Retention switches (set them; prove them)

From https://docs.cloud.google.com/gemini/platform/resources/zero-data-retention :
- Implicit caching is **on by default**. Turn it off with `PATCH .../v1/projects/PROJECT_ID/cacheConfig`
  body `{"name":"projects/PROJECT_ID/cacheConfig","disableCache":true}`; needs `roles/aiplatform.admin`;
  applies to all regions. Do it in Terraform or a one-off audited runbook step, and read it back with
  `GET .../cacheConfig` in a deploy check.
- Request-response logging is off by default; keep it off.
- Interactions API: `store` defaults to true; set `store=false` if that API is ever used.
- Grounding with Google Search keeps logs 3 days and **cannot be turned off**: never on patient flows.
- Abuse-monitoring prompt logging (flagged prompts only, up to 90 days in region) is waived by default only
  for customers with a Google Cloud Master Agreement.
  https://docs.cloud.google.com/gemini/platform/models/safety/abuse-monitoring
- Free-tier Gemini API keys are not allowed: the BRD records that free-tier content "is used to improve"
  Google's products.

## Authentication: workload identity federation, no keys

From https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds :
- Workload identity pool + AWS provider; map `google.subject=assertion.arn`; add an attribute condition
  restricting to the account's assumed role ARN (`assertion.arn.startsWith('arn:aws:sts::ACCOUNT:assumed-role/...')`).
- Python support needs google-auth 1.27.0 or later. The credential configuration file holds no private key.
- On ECS Fargate the task-role credentials come from the container credential provider, not EC2 metadata,
  so the stock `--aws` config will not find them. Use a custom `google.auth.aws.AwsSecurityCredentialsSupplier`
  backed by botocore, which must cache credentials itself
  (https://github.com/googleapis/google-auth-library-python/blob/main/docs/reference/google.auth.aws.rst
  and https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html, per the research
  note `phase 2/source/research/cloud-aws-vertex.md`).
  Not verified end to end: no call has been made yet.
- google-genai: `genai.Client(credentials=..., project=..., location="asia-south1")`; the current docs
  select the Vertex backend with `enterprise=True` and call `vertexai=True` the legacy flag
  (https://googleapis.github.io/python-genai/genai.html). Check the installed version before choosing the flag.
- Today `GeminiLLM` uses an API key (`apps/backend/src/clinic/agent/llm.py:131`). Keep the provider-neutral
  `LLM` protocol; add a Vertex adapter behind it; delete the key path only after the eval gate passes.

## Platform terms that limit what the AI may do

| Rule | Source | What it means here |
|---|---|---|
| Telemedicine Practice Guidelines 2020, 5.4: AI/ML platforms "are not allowed to counsel the patients or prescribe any medicines"; AI may "assist and support a RMP" | https://esanjeevani.mohfw.gov.in/assets/guidelines/Telemedicine_Practice_Guidelines.pdf | Prescription drafting (F15) only with the doctor signing; no advice in chat or voice |
| CDSCO medical-device software guidance classifies by intended use | https://www.emergobyul.com/news/india-cdsco-finalizes-guidance-medical-device-software (BRD) | Keep every AI component administrative; no triage, diagnosis, drug-interaction alerts |
| Gemini API Additional Terms: "You may not use the Services in clinical practice, to provide medical advice ..." | https://ai.google.dev/gemini-api/terms-archive/terms_09_25_25 | Applies to the Developer API used today. Vertex service terms for clinical documentation: Not verified; check before building F15 drafting |
| Meta WhatsApp "AI Providers" clause (new users 15 Oct 2025, existing 15 Jan 2026) bars general-purpose assistants; business-specific bots with human escalation remain allowed | https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform/ (secondary; exact Meta terms text Not verified) | Keep the assistant scoped to the hospital's services; always offer staff handoff |
| NMC Guidelines on Ethical Advertising, 6 Oct 2026: AI-generated content must be labelled; no AI-generated promotional campaigns | https://medicaldialogues.in/pdf_upload/2026/10/07/nmc-guidelines-on-ethical-advertising-and-public-communication-478642.pdf (copy; NMC site not read) | Doctor bio drafts (F9) labelled and staff-approved; no AI marketing content |
