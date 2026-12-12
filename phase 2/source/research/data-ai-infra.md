# Data and AI infrastructure research notes

Checked on 12 December 2026 against official docs, pricing pages, GitHub and PyPI. "Verified (fetched)" means the page was fetched in this session and showed the fact. "Verified (command)" means a local command was run and its output seen. "Not verified" says why. Some GitHub release pages show day and month without a year; those dates are marked.

---

## 1. Supabase

### 1a. Region and Postgres version

- ap-south-1 is a listed project region: "South Asia (Mumbai), `ap-south-1`". Source: https://supabase.com/docs/guides/platform/regions. Verified (fetched).
- You cannot change a project's region after you pick it: "Once you select a region for your project, you cannot change it." Source: https://supabase.com/docs/guides/platform/regions. Verified (fetched).
- "General regions" (Americas, Europe, APAC, where Supabase picks the AWS region) are "not yet supported for read replicas or for management via the API". Pick the specific `ap-south-1` region, not "APAC". Source: https://supabase.com/docs/guides/platform/regions. Verified (fetched).
- The platform default for new projects is Postgres 17: "Postgres 17 is what we currently default to on the Supabase platform" (changelog dated 2026-05-18). Source: https://supabase.com/changelog/46080-self-hosted-supabase-upgrading-from-pg-15-to-17-breaking-change. Verified (fetched).
- The newest Supabase Postgres image tag is `17.12.0.007`, dated Dec 9, 2026. No tag on the first tags page starts with `18.`. OrioleDB-17 builds exist and are labelled experimental. Source: https://github.com/supabase/postgres/tags. Verified (fetched). Not verified: that Postgres 18 is unavailable everywhere on the platform, because only the first tags page was checked.
- Postgres 17 deprecates these extensions: `plcoffee`, `plls`, `plv8`, `timescaledb`, `pgjwt`. Source: https://supabase.com/docs/guides/platform/upgrading. Verified (fetched).

### 1b. Plan features (Free / Pro / Team / Enterprise)

Base price: Free "$0/month", Pro "from $25/month", Team "from $599/month", Enterprise "custom pricing". Source: https://supabase.com/pricing. Verified (fetched).

| Feature | Free | Pro | Team | Enterprise | Source / status |
|---|---|---|---|---|---|
| PITR | Not included | Add-on | Add-on | Add-on, ">28 days retention available" | https://supabase.com/pricing, Verified (fetched) |
| PITR retention and price | n/a | 7 days ~$100/mo ($0.137/h); 14 days ~$200/mo ($0.274/h); 28 days ~$400/mo ($0.55/h) | same | same, plus >28 days | https://supabase.com/docs/guides/platform/backups, Verified (fetched) |
| Daily backups | None (export yourself with `db dump`) | 7 days | 14 days | "up to 30 days" (docs); "Custom" (pricing) | https://supabase.com/docs/guides/platform/backups, Verified (fetched) |
| Read replicas | No | Yes | Yes | Yes | https://supabase.com/docs/guides/platform/read-replicas/getting-started, Verified (fetched) |
| Network restrictions (IP allowlist) | Plan not stated | Plan not stated | Plan not stated | Plan not stated | https://supabase.com/docs/guides/platform/network-restrictions. Not verified per plan: neither the docs nor the pricing page say which plans get it |
| AWS PrivateLink | Not included | Not included | Included | Included | https://supabase.com/pricing and https://supabase.com/docs/guides/platform/privatelink, Verified (fetched) |
| SSL enforcement | Plan not stated | Plan not stated | Plan not stated | Plan not stated | https://supabase.com/docs/guides/platform/ssl-enforcement. Not verified per plan; default is not enforced |
| Log drains | Not included | $60 per drain per month + $0.20 per million events + $0.09 per GB egress | same | Custom | https://supabase.com/pricing, Verified (fetched) |
| Custom domains | Not included | $10 per domain per month per project | same | 1 included, then $10/domain/month | https://supabase.com/pricing, Verified (fetched) |
| Dashboard SSO (SAML 2.0) | No | No | Yes (pricing table: "Contact Us") | Yes ("Contact Us") | https://supabase.com/docs/guides/platform/sso, Verified (fetched) |
| SOC 2 Type 2 report | No | No | Yes | Yes | https://supabase.com/docs/guides/security/soc-2-compliance, Verified (fetched) |
| ISO 27001 certificate | No | No | Yes | Yes | https://supabase.com/security and https://supabase.com/pricing, Verified (fetched) |
| HIPAA (BAA) | No | No | "Available as paid add-on" | "Available as paid add-on" | https://supabase.com/pricing, Verified (fetched). Add-on price is not published |
| Platform audit logs | No | No | Included | Included | https://supabase.com/pricing, Verified (fetched) |
| Log retention (API and DB) | 1 day | 7 days | 28 days | 90 days | https://supabase.com/pricing, Verified (fetched) |
| Uptime SLA | No | No | No | 99.9% per calendar month, per product | https://supabase.com/sla, Verified (fetched) |
| Support | Community | Email, no SLA | Email SLA (table below) | Designated support, SLA | https://supabase.com/pricing and https://supabase.com/sla, Verified (fetched) |

- SLA service credits: 10% below 99.9%, 15% below 99.0%, 20% below 98.0%, 30% below 96.0%. You must request credits within 30 days. Credits are capped at 20% of the fees paid over the prior 12 months. Outages caused by AWS and other third parties are excluded. Source: https://supabase.com/sla. Verified (fetched).
- Support target initial response times. Source: https://supabase.com/sla. Verified (fetched).

| Severity | Team | Enterprise Standard | Priority Plus |
|---|---|---|---|
| Urgent (Sev 1) | 24 hours, 24/7x365 | 1 hour, 24/7x365 | 1 hour, 24/7x365 |
| High (Sev 2) | 1 business day, Mon-Fri | 2 business hours, Mon-Fri | 2 hours, 24/7x365 |
| Normal (Sev 3) | 1 business day | 1 business day | 12 hours, 24/7 |
| Low (Sev 4) | 2 business days | 2 business days | 24 hours, 24/7 |

  "Business hours" means "6am to 6pm local time unless stated otherwise". Pro is not in this table.

- Backup behaviour. Turning on PITR stops daily backups: "we will no longer take Daily Backups". Backups do not include Storage objects. The project is inaccessible during a restore, and downtime grows with database size. Source: https://supabase.com/docs/guides/platform/backups. Verified (fetched).
- Backup region. Per the Data Residency FAQ (v1, October 6, 2026): "Your PostgreSQL database, as well as Auth service and Storage objects are hosted in that region, alongside backups." Restoring to a new project keeps data "in the same region as the source project". Sources: https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq and https://supabase.com/docs/guides/platform/clone-project. Verified (fetched).
- Some data leaves the region. Logs are "ingested and stored at EU-based data centers". "Telemetry, logs, and service metadata are processed outside your region". Support staff may access data when you ask for help. Storage may be served through a global CDN. Account and billing data sits in central systems. India is not mentioned. Source: https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq. Verified (fetched).
- Replica region. Replicas are described as deployable "across multiple regions", and the Management API takes a `read_replica_region` parameter (the example uses `us-east-1`). So a replica can be placed outside ap-south-1, and the region must be pinned on purpose. Source: https://supabase.com/docs/guides/platform/read-replicas/getting-started. Verified (fetched). Not verified: whether an org-level policy can block out-of-region replicas.
- Read replica prerequisites: AWS, at least Small compute, Postgres 15+, not on legacy logical backups. Projects below XL compute get up to 2 replicas; XL and above get up to 5. Replicas use the primary's compute size. Replicas are async and read-only. Auth, Storage and Realtime cannot use replicas, and the REST API only routes GET to them. All replicas must be taken down for project upgrades and restores. Replica disk is billed at 1.25x the primary's size. Sources: https://supabase.com/docs/guides/platform/read-replicas/getting-started and https://supabase.com/docs/guides/platform/manage-your-usage/read-replicas. Verified (fetched).
- PrivateLink scope. Team and Enterprise only. It needs an AWS VPC "in the same region as your Supabase project" and works over VPC Lattice: you accept a RAM resource share within 12 hours. It carries only Postgres: direct on 5432 and the dedicated pooler on 6543. It "doesn't carry the Data API (REST and GraphQL), Auth, Storage, or Realtime". Each database, including each replica, needs its own connection. Source: https://supabase.com/docs/guides/platform/privatelink. Verified (fetched).
- Network restrictions apply to "Postgres and its pooler" only. They "don't apply to HTTPS APIs such as PostgREST, Storage, and Auth". IPv4 and IPv6 CIDRs are both supported. Applying them drops existing Supavisor connections. Source: https://supabase.com/docs/guides/platform/network-restrictions. Verified (fetched).
- SSL enforcement covers direct connections, Supavisor and the dedicated PgBouncer. It is off by default. Turning it on drops non-SSL connections and every shared-pooler connection. The docs recommend `verify-full` with the Supabase CA certificate. Source: https://supabase.com/docs/guides/platform/ssl-enforcement. Verified (fetched).
- Custom domain: one per project, a subdomain only, set up by CNAME. It covers the APIs (Auth, Storage, Edge Functions), not the database. Requests to a custom domain skip the replica load balancer. Sources: https://supabase.com/docs/guides/platform/custom-domains and https://supabase.com/docs/guides/platform/read-replicas. Verified (fetched).
- Log drain destinations: HTTP, OTLP over HTTP/protobuf, Datadog, Grafana Loki, Amazon S3 (you choose the bucket region), Sentry, Axiom, Last9 (cluster can be AP South 1), Syslog (TCP or TLS). Available on Pro, Team and Enterprise. Source: https://supabase.com/docs/guides/telemetry/log-drains. Verified (fetched).
- HIPAA requirements. You need a signed BAA and must be "at least on the Team Plan". Projects are marked "High Compliance". Required settings: PITR, SSL enforcement, network restrictions, Postgres connection logging (`log_connections` is off by default on new projects), MFA on every account, and no PHI in public Storage buckets. Self-hosted Supabase is out of scope. Sources: https://supabase.com/docs/guides/platform/hipaa-projects, https://supabase.com/docs/guides/deployment/shared-responsibility-model and https://supabase.com/docs/guides/security/hipaa-compliance. Verified (fetched).
- Encryption: "All customer data is encrypted at rest with AES-256 and in transit via TLS." Source: https://supabase.com/security. Verified (fetched).

### 1c. Connection pooling

- Connection methods and ports. Source: https://supabase.com/docs/guides/database/connecting-to-postgres. Verified (fetched).

| Method | Port | IP |
|---|---|---|
| Direct | 5432 | IPv6 by default; IPv4 with the IPv4 add-on |
| Shared pooler (Supavisor), session mode | 5432 | IPv4 on every plan |
| Shared pooler (Supavisor), transaction mode | 6543 | IPv4 on every plan |
| Dedicated pooler (PgBouncer), transaction mode only, Pro and above | 6543 | IPv6; IPv4 with the add-on |

- Prepared statements do not work in transaction mode on the shared pooler, so turn them off in the driver. The dedicated pooler supports them on PgBouncer 1.21 and later. Source: https://supabase.com/docs/guides/database/connecting-to-postgres. Verified (fetched).
- LISTEN/NOTIFY and other session state need session mode or a direct connection, because transaction mode doesn't support them. Source: https://supabase.com/docs/guides/database/connecting-to-postgres. Verified (fetched). The docs don't say this explicitly for the dedicated pooler, but it runs only in transaction mode, so the same limit applies (inference).
- Guidance: long-lived servers should use a direct connection, which needs IPv6 or the IPv4 add-on; otherwise use session mode. Use a direct connection for migrations and `pg_dump`. Source: https://supabase.com/docs/guides/database/connecting-to-postgres. Verified (fetched).
- Pool size is per database role, not per project. Keep it at or below 40% of max connections if you use PostgREST heavily, or up to 80% otherwise. Source: https://supabase.com/docs/guides/database/connection-management. Verified (fetched).
- Limits per compute size. Supabase calls the connection numbers "recommended values that can be customized". Source: https://supabase.com/docs/guides/platform/compute-and-disk. Verified (fetched).

| Size | ~USD/mo | CPU | RAM | Max DB conns | Max pooler clients |
|---|---|---|---|---|---|
| Nano (Free) | 0 | shared | up to 0.5 GB | 60 | 200 |
| Micro | 10 | shared | 1 GB | 60 | 200 |
| Small | 15 | shared | 2 GB | 90 | 400 |
| Medium | 60 | shared | 4 GB | 120 | 600 |
| Large | 110 | 2 dedicated vCPU | 8 GB | 160 | 800 |
| XL | 210 | 4 vCPU | 16 GB | 240 | 1,000 |
| 2XL | 410 | 8 vCPU | 32 GB | 380 | 1,500 |
| 4XL | 960 | 16 vCPU | 64 GB | 480 | 3,000 |
| 8XL | 1,870 | 32 vCPU | 128 GB | 490 | 6,000 |
| 12XL | 2,800 | 48 vCPU | 192 GB | 500 | 9,000 |
| 16XL | 3,730 | 64 vCPU | 256 GB | 500 | 12,000 |

- IPv4 add-on: Pro and above. "$0.0055 per hour ($4 per month)" for each database, and each read replica is charged too. Not covered by the spend cap. Sources: https://supabase.com/docs/guides/platform/ipv4-address and https://supabase.com/docs/guides/platform/manage-your-usage/ipv4. Verified (fetched).

### 1d. Moving a project to another region

- In place: not supported ("you cannot change it"). Source: https://supabase.com/docs/guides/platform/regions. Verified (fetched).
- "Restore to a new project" (paid plans, physical backups) also stays in the same region. Source: https://supabase.com/docs/guides/platform/clone-project. Verified (fetched).
- The official path to another region is a new project plus a logical dump and restore with the CLI. Dump with `supabase db dump --role-only`, then the schema, then `--data-only --use-copy`. Restore with `psql --single-transaction ... SET session_replication_role = replica`. These are not carried over: Storage objects, Edge Functions, Auth settings and API keys, Realtime settings, add-ons, compute and disk settings, SSL enforcement, network restrictions, replicas and log drains. Copy the Vault/pgsodium root key over the Management API before you delete the old project. Source: https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore. Verified (fetched).

### 1e. Extensions

- Extension versions pinned in the Supabase image at tag `17.12.0.007` (`nix/ext/versions.json`), highest for PG17: `vector` (pgvector) 0.8.2, `pg_cron` 1.6.4, `supabase_vault` 0.3.2, `pgaudit` 17.1, `pgsodium` 3.1.8, `pg_net` 0.20.4, `pgmq` 1.5.1, `pg_partman` 5.3.1. Source: https://raw.githubusercontent.com/supabase/postgres/17.12.0.007/nix/ext/versions.json. Verified (fetched). Not verified: the version a new project actually installs. Check with `select extversion from pg_extension where extname='vector';` or `pg_available_extension_versions`.
- Upstream pgvector is now at v1.0.0, so Supabase ships an older 0.8.x line. Source: https://github.com/pgvector/pgvector/blob/master/README.md. Verified (fetched).
- Dimension limits from the Supabase docs: "For pgvector versions 0.7.0 and later ... `vector`: up to 2,000 dimensions; `halfvec`: up to 4,000 dimensions; `bit`: up to 64,000 dimensions." The HNSW guide says "For vectors with more than 2,000 dimensions, you can use the `halfvec` type to create indexes." Sources: https://supabase.com/docs/guides/ai/vector-indexes and https://supabase.com/docs/guides/ai/vector-indexes/hnsw-indexes. Verified (fetched).
- Upstream limits: vector storage up to 16,000 dimensions, HNSW and IVFFlat up to 2,000. halfvec storage up to 16,000, indexes up to 4,000. sparsevec HNSW up to 1,000 non-zero elements. halfvec operators were added in 0.7.0. Iterative index scans came in 0.8.0 and are on by default for HNSW in 1.0. Source: https://github.com/pgvector/pgvector/blob/master/README.md. Verified (fetched).
- pg_cron (Supabase Cron): available. Schedules run from every second to once a year. Recommended limits: at most 8 concurrent jobs, each at most 10 minutes. Source: https://supabase.com/docs/guides/cron. Verified (fetched).
- Vault: available. Supabase "creates and manages a unique encryption key for each project". The root key (64-character hex) can be exported, or set on a new project, through the Management API. Source: https://supabase.com/docs/guides/database/vault. Verified (fetched).
- pgaudit: available, but only configurable per role: "PGAudit modifications can only occur at the role level". `pgaudit.log_parameter` is not supported. Audit lines go to the Postgres logs (Logs > Postgres, filter `AUDIT`), which follow log retention and the EU log-residency point above. Source: https://supabase.com/docs/guides/database/extensions/pgaudit. Verified (fetched).

### 1f. Customer-managed keys (BYOK / CMEK)

- No Supabase docs, pricing or security page found offers customer-managed or KMS keys for at-rest encryption of the database or backups. The security page states AES-256 at rest and does not mention CMK. The Vault root key is created and held by Supabase, though it can be exported. The 2026 security retrospective plans to expand "Bring Your Own Cloud" beyond Supabase for Platforms, but says nothing about keys. Sources: https://supabase.com/security, https://supabase.com/docs/guides/database/vault and https://supabase.com/blog/supabase-security-2025-retro. Verified (fetched) that these pages don't mention it. Not verified: that CMK is unavailable under a custom Enterprise or BYOC contract. Ask Supabase sales in writing.

### 1g. Row-level security performance

- In priority order: (1) index the columns your policies filter on; (2) call functions through `select`, e.g. `((select auth.uid()) = user_id)`, which creates an initPlan cached per statement (only valid when the result doesn't depend on the row); (3) name roles with `TO`; (4) add an explicit filter in the query too; (5) avoid joins in policies, using `col in (select ...)` instead; (6) use security definer functions to skip RLS on lookup tables. Sources: https://supabase.com/docs/guides/database/postgres/row-level-security-performance and https://supabase.com/docs/guides/database/postgres/row-level-security. Verified (fetched).
- The page's measured numbers: a sequential scan with RLS showed "Rows Removed by Filter: 100000" and "Execution Time: 171.033 ms". An indexed lookup showed "Execution Time: 0.046 ms". The page does not frame these as a controlled before/after. Source: https://supabase.com/docs/guides/database/postgres/row-level-security-performance. Verified (fetched).

---

## 2. Langfuse self-hosted

- The current major version is v4: the docs are labelled "Version: v4". Source: https://langfuse.com/self-hosting. Verified (fetched).
- The latest server release, v4.97.0, is marked "Latest" on 10 Dec; the page shows no year, so 2026 is assumed. The AWS Terraform module defaults to app_version 4.94.0. Sources: https://github.com/langfuse/langfuse/releases and https://github.com/langfuse/langfuse-terraform-aws. Verified (fetched); year not displayed.
- Components: Langfuse Web (`langfuse/langfuse`), Langfuse Worker (`langfuse/worker`), PostgreSQL, Redis or Valkey (cache and queue), ClickHouse (traces and observations), and S3/blob storage (raw events and media). An AI gateway is optional. Source: https://langfuse.com/self-hosting. Verified (fetched).
  - Postgres: for v4 "the minimum PostgreSQL version is 15", 16 recommended. Aurora and RDS are officially supported. Must run in UTC. Source: https://langfuse.com/self-hosting/deployment/infrastructure/postgres. Verified (fetched).
  - ClickHouse: "Langfuse v4 needs ClickHouse 25.12" (v3 needed 24.3). Single shard only, timezone UTC. ClickHouse Cloud and BYOC are official options. The production starting point is 3 replicas plus 3 Keeper nodes, each with 100Gi, 2 CPU and 8Gi request / 16Gi limit. Source: https://langfuse.com/self-hosting/deployment/infrastructure/clickhouse. Verified (fetched).
  - Redis: at least version 7 (7.2 recommended for v4) with `maxmemory-policy=noeviction`. Valkey 8+ is supported, as are cluster mode and ElastiCache. Source: https://langfuse.com/self-hosting/deployment/infrastructure/cache. Verified (fetched).
- AWS deployment: the official Terraform module https://github.com/langfuse/langfuse-terraform-aws (latest tag 1.2.14 on 07 Dec; year not shown) builds EKS on Fargate, Aurora PostgreSQL Serverless v2, ElastiCache Redis, S3, an ALB, and ClickHouse inside EKS (via the operator, on EFS volumes). ECS is not mentioned. Defaults to change: `ingress_inbound_cidrs` is 0.0.0.0/0, `postgres_deletion_protection` is false, and `redis_multi_az` and `redis_at_rest_encryption` are false. Needs Terraform >= 1.9 and AWS provider >= 6.61, < 7.0. Sources: https://github.com/langfuse/langfuse-terraform-aws, https://github.com/langfuse/langfuse-terraform-aws/releases and https://langfuse.com/self-hosting/deployment/aws. Verified (fetched).
- License. The repo is MIT except the `ee/`, `web/src/ee/`, `worker/src/ee/` and `packages/shared/src/server/ee/` folders, which fall under `ee/LICENSE`. The copyright line reads "Copyright (c) 2023-2026 ClickHouse, Inc." Source: https://raw.githubusercontent.com/langfuse/langfuse/main/LICENSE. Verified (fetched).
- Features that need `LANGFUSE_EE_LICENSE_KEY` (Enterprise or Government): project-level roles, protected prompt labels, data retention policies, server-side data masking, audit logs (including read-access logs), UI customization, organization-creation limits, Org Management API, SCIM, Instance Management API, "External media storage and IAM role authentication for S3 and Amazon Bedrock LLM connections". Government adds FIPS mode and no telemetry. Source: https://langfuse.com/self-hosting/license-key. Verified (fetched).
- Free in open source: Enterprise SSO (Okta, Entra ID), SSO enforcement, org-level RBAC, prompt experiments, LLM-as-judge, Playground, annotation queues. Source: https://langfuse.com/pricing-self-host. Verified (fetched).
- Python SDK: `langfuse` 5.3.0, released Dec 2, 2026. Requires Python ">=3.11, <4.0", with classifiers for 3.11 to 3.15, including 3.14. Described as "v5, OpenTelemetry". Source: https://pypi.org/project/langfuse/. Verified (fetched).
- Masking hooks in the Python SDK: `Langfuse(mask_otel_spans=fn)` is recommended, with signature `(*, params: MaskOtelSpansParams) -> Optional[MaskOtelSpansResult]`. It covers raw OTel span attributes from Langfuse spans and third-party instrumentation. `Langfuse(mask=fn)` is the legacy option and only covers data set through SDK calls. Source: https://langfuse.com/docs/observability/features/masking. Verified (fetched).
- OpenTelemetry: the OTLP endpoint is `/api/public/otel` (traces at `/api/public/otel/v1/traces`). It takes HTTP/JSON and HTTP/protobuf; "gRPC is not supported yet". It aims to follow the GenAI semantic conventions, and the `langfuse.*` namespace takes precedence. Source: https://langfuse.com/integrations/native/opentelemetry. Verified (fetched).

---

## 3. LiveKit self-hosted

- Versions:
  - Server v1.14.0 is marked Latest on 10 Dec (year not shown). Source: https://github.com/livekit/livekit/releases. Verified (fetched).
  - SIP v1.28.0, Dec 8, 2026. Source: https://github.com/livekit/sip/tags. Verified (fetched).
  - Egress v1.15.0, Oct 6, 2026. Source: https://github.com/livekit/egress/tags. Verified (fetched).
- Ports. Source: https://docs.livekit.io/transport/self-hosting/ports-firewall/. Verified (fetched).

| Port | Purpose |
|---|---|
| 7880 | API and WebSocket, behind a TLS-terminating load balancer |
| 7881/TCP | ICE over TCP fallback |
| 7882/UDP | Optional ICE UDP mux, replaces the range below |
| 50000-60000/UDP | ICE host candidates, two ports per participant |
| 3478/UDP | Embedded TURN/STUN |
| 5349 (443 if there is no load balancer) | TURN/TLS |

  LiveKit does TLS termination for TURN itself, so you supply the certificates in its config.
- Networking. "host networking should be used" in Docker, and compute-optimized instances with 10 Gbps or faster networking are recommended. Source: https://docs.livekit.io/transport/self-hosting/deployment/. Verified (fetched).
  - On Kubernetes: "LiveKit pods requires direct access to the network with host networking", so one pod per node. "LiveKit does not support deployment to serverless and/or private clusters." The Helm chart supports EKS. Source: https://docs.livekit.io/transport/self-hosting/kubernetes/. Verified (fetched).
  - AWS: "For Amazon ECS tasks hosted on Fargate, the `awsvpc` network mode is required." Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html. Verified (fetched).
  - Conclusion: run LiveKit server, SIP and Egress on EC2, either directly or as EKS managed EC2 nodes, not Fargate. This is an inference from the two sources above; LiveKit's docs don't name Fargate.
- Redis: "In distributed mode, Redis is required as shared data store and message bus". A room lives on exactly one node. Multi-region routing is region-aware. Source: https://docs.livekit.io/transport/self-hosting/distributed/. Verified (fetched).
- SIP service: runs separately with Redis. "Both SIP signaling port (`5060`) and media port range (`10000-20000`) must be accessible from the Internet." Config keys: `sip_port`, `rtp_port`, `use_external_ip`. Source: https://docs.livekit.io/transport/self-hosting/sip-server/. Verified (fetched).
  - Features: inbound trunks (restrictable by IP or number), outbound trunks, dispatch rules, DTMF, cold transfer (REFER), warm transfer, SRTP, and transport over UDP, TCP or TLS. Phone Numbers is LiveKit Cloud only. Source: https://docs.livekit.io/telephony/. Verified (fetched).
  - Secure trunking: TLS (default port 5061) plus SRTP, set with `media_encryption` (`SIP_MEDIA_ENCRYPT_ALLOW` or `_REQUIRE`) and `SIP_TRANSPORT_TLS`. It is off by default. Source: https://docs.livekit.io/telephony/features/secure-trunking/. Verified (fetched). Not verified: that it works on self-hosted SIP; the page is Cloud-oriented.
- Call transfer:
  - Cold transfer: the `TransferSIPParticipant` API makes LiveKit send a SIP REFER. The provider trunk must allow transfers ("Plivo SIP trunks support SIP REFER by default"). The call must already be answered. Caller ID is fixed per trunk. `ringing_timeout` defaults to 30 seconds. Source: https://docs.livekit.io/telephony/features/transfers/cold/. Verified (fetched).
  - Warm transfer: done with `CreateSIPParticipant` to dial the human, then the `MoveParticipant` API. It needs an outbound trunk, not REFER. The prebuilt `WarmTransferTask` is in beta for Python. Sources: https://docs.livekit.io/telephony/features/transfers/warm/ and https://docs.livekit.io/agents/prebuilt/tasks/warm-transfer/. Verified (fetched) for the first page; the WarmTransferTask page was seen only in search results.
- Egress: needs the same Redis as the server. Give each instance at least 4 CPU and 4 GB. RoomComposite uses 2-6 CPUs. "Each instance can record one room at a time." Outputs: MP4 or HLS, RTMP, and upload to S3, Azure or GCP. Chrome sandbox is off by default. Autoscale on the `livekit_egress_available` metric. Source: https://docs.livekit.io/transport/self-hosting/egress/. Verified (fetched).
- Agents (Python): `livekit-agents` 1.9.2, released Dec 10, 2026. Requires Python ">=3.10, <3.16", with classifiers 3.10 to 3.15, including 3.14. 2.0.0b1 and 2.0.0b2 are pre-releases. Source: https://pypi.org/project/livekit-agents/. Verified (fetched).
- Gemini Live plugin exists: `livekit-agents[google]`, class `google.realtime.RealtimeModel`. Default models: `gemini-2.5-flash-native-audio-preview-12-2025` on the Gemini API, `gemini-live-2.5-flash-native-audio` on Vertex. Vertex AI is on with `vertexai=True`, `project` and `location`; location defaults to the service-account location or `us-central1`. Limits on Gemini 3.1: no affective dialog or proactive audio, and no async tool calls. Source: https://docs.livekit.io/agents/models/realtime/plugins/gemini/. Verified (fetched). Not verified: which Gemini Live models are available in an Indian Vertex region.
- Python 3.14 resolution test. Command: `uv pip compile req.in --python-version 3.14 --python-platform x86_64-unknown-linux-gnu --only-binary :all:`, with req.in containing `presidio-analyzer`, `presidio-anonymizer`, `langfuse` and `livekit-agents[google]`. Result: `UV_EXIT=0`, "Resolved 116 packages". Pins: livekit-agents 1.9.2, livekit-plugins-google 1.9.2, google-genai 3.9.0, langfuse 5.3.0, opentelemetry-sdk 1.45.3, presidio-analyzer and presidio-anonymizer 2.2.366, spacy 3.8.21, thinc 10.0.0, numpy 2.4.6. Verified (command). This only shows that wheels exist; nothing was installed or imported.
- Indian SIP trunks:
  - Plivo: official LiveKit quickstart. For India numbers or destinations, "you must enable region pinning for your LiveKit project", otherwise calls fail. Origination uses `;transport=tcp`, or `;transport=tls` for secure trunking. The guide is written for LiveKit Cloud. Source: https://docs.livekit.io/telephony/start/providers/plivo/. Verified (fetched).
  - Plivo's own guide adds that India numbers "Requires KYC verification" and that region pinning is "a regulatory requirement". Source: https://www.plivo.com/docs/voice-agents/sip-trunking/integration-guides/livekit.md. Verified (fetched).
  - Vobiz: official LiveKit quickstart: "Calls to and from Indian phone numbers must stay in India to comply with local telephony regulations." It uses UDP 5060, or TLS on 5061 for secure trunking. Source: https://docs.livekit.io/telephony/start/providers/vobiz/. Verified (fetched).
  - Exotel: no LiveKit guide found; Exotel's LiveKit URL redirects to an empty "Voice AI Ecosystem" page. Source: https://docs.exotel.com/exotel-agentstream/voice-ai-ecosystem. Verified (fetched).
  - Exotel's Mumbai SIP trunk: signaling is "SIP over TCP (Port 5070)", media is RTP over UDP on 10000-40000, codecs are G.711 PCMA/PCMU, "Your static public IP must be whitelisted by Exotel", SIP REGISTER is not supported, and the default limit is "20 calls per minute (CPM) per trunk". Source: https://docs.exotel.com/dynamic-sip-trunking/exotel-sip-trunking-tcp-india. Verified (fetched).
  - Tata Tele Business Services: no official LiveKit or TTBS integration doc found. Community reports of Exotel 503s and Tata outbound timeouts were seen only in search results. Not verified (pages not fetched, unofficial).
  - The LiveKit India data-sovereignty field guide URL returned 404. Not verified.

---

## 4. Presidio

- Project home has moved. The repo now says "Presidio has moved to a new home!" It is "an independent, community-governed open source project" under the Data Privacy Stack GitHub org, and "Microsoft supported this transition". Docs are now at https://presidio.dataprivacystack.org. License is MIT. Sources: https://github.com/microsoft/presidio, https://github.com/data-privacy-stack/presidio and https://raw.githubusercontent.com/data-privacy-stack/presidio/main/docs/project_transition.md. Verified (fetched).
- Versions: presidio-analyzer 2.2.366 and presidio-anonymizer 2.2.366, both released Oct 27, 2026. Requires Python ">=3.11, <3.15", with the 3.14 classifier present. So 3.14 is allowed and 3.15 is not. Sources: https://pypi.org/project/presidio-analyzer/ and https://pypi.org/project/presidio-anonymizer/. Verified (fetched).
- Install on 3.14: wheel-only resolution for CPython 3.14 on linux x86_64 succeeded (see section 3). Verified (command). Not verified: an actual install and import on 3.14, or downloading a spaCy model such as `en_core_web_lg`, which is not on PyPI.
- Built-in India recognizers (six). Source: https://presidio.dataprivacystack.org/supported_entities/. Verified (fetched).
  - IN_PAN: pattern and context.
  - IN_AADHAAR: pattern, context and checksum.
  - IN_VEHICLE_REGISTRATION: pattern, context and checksum.
  - IN_VOTER: pattern and context.
  - IN_PASSPORT: pattern and context.
  - IN_GSTIN: pattern, context and validation.
  - The IN_PAN description as fetched says "12 character", while PAN is commonly a 10-character format; test before relying on it.
  - There is no ABHA (health ID) recognizer.
- All India recognizers are off by default: each has `enabled: false` and `country_code: in` in `default_recognizers.yaml`. The `supported_countries` filter is commented out. Source: https://raw.githubusercontent.com/data-privacy-stack/presidio/main/presidio-analyzer/presidio_analyzer/conf/default_recognizers.yaml. Verified (fetched) on the `main` branch. Not verified at the 2.2.366 tag.
- Custom recognizers: `PatternRecognizer(supported_entity=..., patterns=[Pattern(name, regex, score)], context=[...], deny_list=[...])`, registered with `registry.add_recognizer(...)`, or loaded from YAML with `registry.add_recognizers_from_yaml(file)` or `RecognizerRegistryProvider(conf_file=...)`. Country-specific recognizers set `COUNTRY_CODE`. Source: https://presidio.dataprivacystack.org/analyzer/adding_recognizers/. Verified (fetched); the `Pattern` import comes from the API and was not shown verbatim on that page.

---

## 5. Open Integration Engine

- Repository: https://github.com/OpenIntegrationEngine/engine, a fork of Mirth Connect made after Mirth went proprietary. License MPL-2.0 (GitHub API `spdx_id`). Not archived, last push 2026-12-09T17:54:26Z. Sources: https://api.github.com/repos/OpenIntegrationEngine/engine and https://github.com/OpenIntegrationEngine/engine. Verified (fetched).
- Releases. Source: https://api.github.com/repos/OpenIntegrationEngine/engine/releases?per_page=6. Verified (fetched).
  - Latest: v4.7.0, published 2026-10-21T16:17:54Z.
  - Earlier: v4.6.0 (2026-07-09), v4.6.0-rc1 (2026-05-07, pre-release), v4.5.2 and v4.5.2-tp.1.
- Java: "Java 17 minimum. Older JVMs are no longer supported" (from v4.6.0). In v4.7.0 the bundled-JRE installers ship Eclipse Temurin 21. Builds use JDK 17 with Gradle, which replaced Ant in 4.7.0. Sources: https://github.com/OpenIntegrationEngine/engine/releases and https://github.com/OpenIntegrationEngine/engine/releases/tag/v4.7.0. Verified (fetched).
- v4.7.0 breaking and security changes:
  - No default `admin/admin`; set `server.initialadminpassword`.
  - Password policy: 15-character minimum.
  - DOCTYPE is rejected in the strict HL7 v2 XML parser and in XSLT.
  - The SQL Server driver now sets `encrypt=true` by default.
  - Three engine CVEs fixed: CVE-2026-82583, CVE-2026-78224, CVE-2026-82578.
  - Source: https://github.com/OpenIntegrationEngine/engine/releases/tag/v4.7.0. Verified (fetched).
- Docker. Docker Hub `openintegrationengine/engine` has 19 tags, only `latest*`, `4.5.2*` and `4.5.2-tp.1*` (ubuntu or alpine, jre or jdk), all last updated 2025-08-17. There is no 4.6.0 or 4.7.0 image. The v4.7.0 notes say the in-repo Docker build "do[es] not announce a new published image or registry tag". Sources: https://hub.docker.com/v2/repositories/openintegrationengine/engine/tags?page_size=100 and https://github.com/OpenIntegrationEngine/engine/releases/tag/v4.7.0. Verified (fetched).
- Governance: an Eclipse project page `technology.oie` appeared in search results. Not verified (not fetched).

---

## Design implications

1. **Supabase plan.** The minimum is the Team plan ($599/month base) plus the HIPAA add-on (price not published). Team is the lowest tier with PrivateLink, SOC 2 and ISO 27001 reports, a BAA, dashboard SSO and platform audit logs. Only Enterprise gives an uptime SLA (99.9%) and 1-hour urgent support; Team's urgent target is 24 hours. Budget for Enterprise if clients contractually need an SLA.
2. **PrivateLink covers only Postgres.** Run the Python backend in an ap-south-1 VPC and connect over PrivateLink to direct 5432 or the dedicated pooler 6543. Treat the Supabase Data API, Auth, Storage and Realtime as public-internet services that network restrictions don't cover. Prefer disabling or tightly limiting the Data API, and keep PHI access behind our own backend.
3. **No customer-managed keys.** Plan for application-level envelope encryption for the most sensitive fields, using AWS KMS in ap-south-1 or a per-tenant DEK. Keep Supabase at-rest AES-256 as the baseline. Get a written answer from Supabase on CMK/BYOC before committing.
4. **Logs leave India.** Supabase logs, including pgaudit output, are "ingested and stored at EU-based data centers". Avoid PHI in SQL text by using parameterized queries (`pgaudit.log_parameter` is unsupported anyway). Keep the authoritative business audit trail in an in-database audit table in ap-south-1. Use a log drain to an S3 bucket in ap-south-1 for long retention, while noting the logs have already passed through the EU. Review this against DPDP obligations and client contracts.
5. **Backups and DR.** Turn on PITR, which HIPAA requires; 14 days is about $200/month. PITR replaces daily backups. Restores cause downtime and stay in-region. There is no in-place region move, so the DR plan is a CLI logical dump/restore, plus Storage objects, Edge Functions, settings and the Vault root key. Replicas can be cross-region, so pin replicas to ap-south-1, or decide explicitly on an out-of-country DR replica.
6. **Pooling.** Long-lived Python workers should use a direct connection (IPv4 add-on at $4/month, or PrivateLink) or the dedicated pooler. Use Supavisor transaction mode only with prepared statements disabled. LISTEN/NOTIFY needs session mode or a direct connection. Pool size is per role, which matters if we use per-tenant roles.
7. **RLS and pgvector.** Index `tenant_id` and every other policy column. Wrap `current_setting`/`auth.*` calls in `(select ...)`. Add explicit `tenant_id` filters in queries. Use `halfvec` HNSW for embeddings over 2,000 dimensions (up to 4,000). Supabase ships pgvector 0.8.2, not 1.0, so iterative scans must be enabled explicitly. Filtered vector queries need iterative scans or a partial or partitioned index per tenant.
8. **LiveKit hosting.** LiveKit needs host networking, which means EC2 or EKS on EC2 nodes (Fargate is not possible) with Elastic IPs. SIP needs public 5060 and RTP 10000-20000. Exotel requires static IP whitelisting and TCP on 5070, and defaults to 20 calls per minute per trunk. Self-hosting in ap-south-1 keeps signaling and media in India, which LiveKit's India provider guides say is required. Plivo and Vobiz have official LiveKit guides; Exotel and Tata need their own integration testing.
9. **Langfuse.** Self-hosting needs ClickHouse 25.12+ (3 replicas plus 3 Keepers in production), Postgres 15+, Redis 7+ with noeviction, and S3. Data retention policies, server-side masking and audit logs are Enterprise-only. Either buy the EE license or mask PHI client-side (`mask_otel_spans` calling Presidio) and add our own ClickHouse/S3 retention jobs. Use OTLP over HTTP; gRPC isn't supported.
10. **Presidio.** It runs on Python 3.14 (not 3.15). India recognizers must be enabled explicitly. Add custom recognizers for ABHA number and address, MRN, and similar IDs. The project moved to Data Privacy Stack, so pin the version and watch the new repo.
11. **Open Integration Engine.** Build our own image from the v4.7.0 source on JDK 17/21. The Docker Hub images stop at 4.5.2 from August 2025 and lack 4.7.0's CVE fixes. Set the initial admin password through configuration.

## Open questions

- Supabase: Is CMK/BYOK available under an Enterprise or BYOC contract, and in ap-south-1? What does the HIPAA add-on cost? Which plans get network restrictions and SSL enforcement? Is the Team plan supported in ap-south-1 for PrivateLink, i.e. is VPC Lattice resource sharing available in Mumbai? (Not verified; the AWS page didn't show regional availability.)
- Supabase: Can we stop Postgres or pgaudit logs from being stored in the EU? Is there an India-only logging option? What retention does the DPA give for EU-stored logs?
- Supabase: Which pgvector version does a new ap-south-1 project actually install today? Check with `pg_available_extension_versions` on a scratch project.
- Langfuse: Does "IAM role authentication for S3" being Enterprise-only force static access keys for S3 on an OSS self-hosted EKS deployment? And is the year on the latest release tags 2026?
- LiveKit: Is secure trunking (TLS and SRTP) fully supported on self-hosted SIP, and does the self-hosted SIP service have feature parity with Cloud (warm transfer, region features)? Which Gemini Live models can run on Vertex AI in an Indian region (`asia-south1`)?
- Indian carriers: Confirm with Exotel and TTBS that REFER is supported, along with TLS/SRTP, codecs (G.711 only on Exotel), static-IP whitelisting for the SIP server's Elastic IPs, and CPM limits. Run a test call on each before committing.
- Presidio: Is the IN_PAN recognizer pattern 10 or 12 characters (the docs text says 12)? Confirm `enabled: false` at the 2.2.366 tag, and test an install and import on Python 3.14 with the chosen spaCy model.
- Open Integration Engine: Is it now an Eclipse Foundation project? Will there be an official published image for 4.7.x?
