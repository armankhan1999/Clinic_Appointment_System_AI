# Disaster recovery, compliance logging and cost

## DR to Hyderabad (`ap-south-2`)

Targets (`NFR-AVAIL-2`): RPO <= 5 minutes, RTO <= 4 hours for the loss of `ap-south-1`, recovering into
Hyderabad. These are targets, not proven capabilities. Every DR document states what each component can
actually deliver.

| Component | DR mechanism | Facts and gaps |
|---|---|---|
| Opt-in Region | Enable Hyderabad in every account that holds DR resources | "Opt-in: Required" (https://docs.aws.amazon.com/aws-backup/latest/devguide/backup-feature-availability.html) |
| KMS | Multi-Region keys from the start | existing single-Region keys cannot be converted |
| Secrets Manager | Replicate secrets to Hyderabad | only to enabled Regions; rotation propagates |
| S3 documents and archives | Cross-Region replication; AWS Backup copies | CRR re-encrypts objects even with multi-Region keys (`cloud-aws-vertex.md` design implication 8) |
| Supabase Postgres | PITR in Region; backups stay in the project's Region; region move = new project + dump/restore | Not verified: Supabase availability in `ap-south-2`; Not verified: a cross-Region replica in India; scheduled logical dumps to `ap-south-2` give an RPO equal to the dump interval, not 5 minutes |
| RDS/Aurora tenants | Cross-Region replicas or Backup copies | Not verified per engine in Hyderabad |
| SQS | Recreate queues by Terraform; in-flight messages are lost with the Region | FIFO high-throughput 2,400 TPS in Hyderabad vs 9,000 in Mumbai; request quota increases in advance |
| EventBridge Scheduler (if used) | Recreate by Terraform | CreateSchedule 250 RPS in Hyderabad vs 5,000 in Mumbai |
| Cognito | Multi-Region replication add-on (Essentials or Plus, multi-Region KMS key) | one secondary replica; replicas cannot create users, reset passwords or use TOTP; federated users can sign in only if they signed in to the primary before; Not verified: `ap-south-2` as the replica for `ap-south-1` (https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-multi-region.html) |
| Vertex AI | Region `asia-south1` is Google's; a Mumbai-Region AWS outage does not stop it, but our callers move | SZPT is single-zone with no latency SLO; design degrade paths, never a silent switch to a non-India endpoint |
| LiveKit | EC2 Auto Scaling group by Terraform in Hyderabad | carrier SIP trunks must allowlist the DR Elastic IPs |

DR drills run in staging at least once per release (Proposed) and record the measured RPO and RTO.

## Compliance logging

| Rule | Requirement | Source |
|---|---|---|
| CERT-In Directions (28 Apr 2022) | Report listed incidents within 6 hours; keep logs of all ICT systems for a rolling 180 days within Indian jurisdiction; NTP to NIC/NPL or traceable; a point of contact | https://www.cert-in.org.in/PDF/CERT-In_Directions_70B_28.04.2022.pdf |
| CERT-In FAQ | UTC allowed if the time zone is recorded (Q40); cloud native time service allowed (Q42); NTP servers samay1.nic.in, samay2.nic.in, time.nplindia.org (Q43) | https://www.cert-in.org.in/PDF/FAQs_on_CyberSecurityDirections_May2022.pdf |
| DPDP Rules 2025 | Keep personal data, traffic data and logs of processing at least one year (Rules 6(1)(e), 8(3)), including processing by processors | https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf |
| CloudWatch Logs retention | Allowed values include 180, 365, 400, 545, 731 ... up to 3653 days; expired data can take up to 72 hours to delete | https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/API_PutRetentionPolicy.html |

Retention target: `NFR-PRIV-2` sets 365 days in `ap-south-1` for application, security and audit logs
(it states this covers CERT-In's 180 days and DPDP Rule 6(1)(e)). Build to 365. Open question to raise,
not to change alone: DPDP asks for at least one year from processing, a year that contains 29 February
has 366 days, and the next allowed CloudWatch value is 400; ask the architect and the compliance analyst
whether 400 is needed.

Audit and security logs are also archived to S3 Object Lock in the log-archive account: compliance mode
only for records that must never be deleted early (it cannot be shortened, even by root), governance mode
where a break-glass role is acceptable (https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html).

Keep personal data out of log-group names, tags and other metadata: AWS treats them as not customer
content (https://aws.amazon.com/compliance/data-privacy-faq/).

## Cost hygiene

| Driver | Fact or rule |
|---|---|
| Supabase | Team from $599/month plus the HIPAA add-on (price unpublished); Enterprise needed for the 99.9% SLA; PITR about $100/$200/$400 per month for 7/14/28 days; IPv4 add-on $4/month per database (https://supabase.com/pricing, https://supabase.com/docs/guides/platform/backups) |
| Cognito | Essentials USD 0.015/MAU after 10,000 free; Plus USD 0.020/MAU; multi-Region replication add-on USD 0.0045 (Essentials) or 0.0060 (Plus) per MAU (https://aws.amazon.com/cognito/pricing/) |
| Vertex AI | SZPT bought through Google sales; GSU pricing as standard PT; overflow billed pay-as-you-go (https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/szpt) |
| Langfuse self-hosted | ClickHouse production start: 3 replicas + 3 Keeper nodes (https://langfuse.com/self-hosting/deployment/infrastructure/clickhouse) |
| WhatsApp | Per-message pricing billed to each hospital's own account (Tech Provider model) |
| NAT and data transfer | VPC endpoints for AWS services; watch LiveKit egress |
| Logs | Set retention on every log group; no debug logging in production; never drop security logs to save cost |

Rules: tag every resource; AWS Budgets alerts at 80% and 100% per account (`NFR-COST-2`, Proposed);
review gross margin per tenant monthly using the metering ledger (unit cost per booking, message, AI turn,
call minute); `NFR-COST-3`: a WhatsApp booking chat stays within the unit cost the pricing assumes; right-size
Fargate tasks from measured utilisation before buying Savings Plans (Proposed).
