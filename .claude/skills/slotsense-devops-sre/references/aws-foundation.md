# AWS accounts, network and service facts

## Accounts (P1, AWS Organizations)

| Account | Holds |
|---|---|
| management | Organizations, SCPs, billing; no workloads |
| security / log-archive | CloudTrail organisation trail, security findings, S3 Object Lock archive of audit and security logs |
| shared-services | ECR, Terraform state buckets, CI roles, shared DNS |
| dev, staging, prod | One VPC and one workload stack each; Hyderabad enabled where DR resources live |

Service control policies (Proposed): deny Regions other than `ap-south-1`, `ap-south-2` and the global
services we need; deny leaving the organisation; deny disabling CloudTrail.

## Network (Proposed layout; the HLD deployment view is authoritative)

- VPC per environment in `ap-south-1` across at least two Availability Zones.
- Public subnets: ALB, NAT gateways, LiveKit EC2 instances with Elastic IPs (media must be reachable).
- Private subnets: ECS tasks (`api`, `gateway`, `worker`, `scheduler`, `voice-agent`, Next.js BFFs),
  Open Integration Engine, Langfuse.
- Isolated subnets: ElastiCache (Valkey), interface endpoints, the Supabase PrivateLink endpoint.
- VPC endpoints for S3, SQS, Secrets Manager, KMS, ECR, CloudWatch Logs and STS so service traffic stays
  inside AWS and NAT cost stays low.
- CloudFront in front of the ALB for the web apps; AWS WAF on CloudFront/ALB and on the Cognito user pool.
  WAF inspects only the first 8 KB of a body on ALB (64 KB on Cognito and API Gateway), so webhook bodies
  (WhatsApp up to 3 MB) are protected by signature verification, not by WAF body rules.
  Source: https://docs.aws.amazon.com/general/latest/gr/waf.html
- `gateway` serves only the hooks host (never an app host) with its own listener rules and rate limits;
  `apps/ops` is IP-restricted by a WAF allowlist (LLD 7.1, 12.2).
- Live updates use one Server-Sent Events stream per tab through CloudFront and the ALB, with a 15 s
  heartbeat inside the ALB's default 60 s idle timeout and a 30-minute server recycle (LLD 12.12). Not
  verified (LLD): that CloudFront and the ALB pass `text/event-stream` through without buffering, the
  origin read timeout against the heartbeat, and the ALB idle-timeout maximum; prove it with a load test
  before relying on it.

## Supabase connectivity

- PrivateLink: Team and Enterprise only; carries Postgres only (5432 direct, 6543 dedicated pooler);
  needs our VPC in the same Region; set up over VPC Lattice with a RAM share accepted within 12 hours.
  Source: https://supabase.com/docs/guides/platform/privatelink
- Not verified: VPC Lattice resource-share availability in `ap-south-1`; check before planning the link.
- Network restrictions (IP allowlists) apply to Postgres and its pooler, not to the HTTPS APIs; applying
  them drops existing Supavisor connections. Source:
  https://supabase.com/docs/guides/platform/network-restrictions
- SSL enforcement is off by default; turn it on and use `verify-full` with the Supabase CA (Phase 1
  already refuses unverified TLS in production, `apps/backend/src/clinic/db/session.py:19-34`).

## Service availability in Mumbai and Hyderabad (verified 12 December 2026)

Source unless noted: `cloud-aws-vertex.md` Q2.

| Service | Mumbai | Hyderabad | Note and source |
|---|---|---|---|
| ECS on Fargate | yes | yes | https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate-Regions.html |
| ElastiCache | yes | yes | Not verified: Valkey engine and Serverless explicitly in Hyderabad |
| SQS standard and FIFO | yes | yes | FIFO high-throughput 9,000 TPS Mumbai vs 2,400 TPS Hyderabad |
| KMS multi-Region keys | yes | yes | existing single-Region keys cannot be converted; https://docs.aws.amazon.com/kms/latest/developerguide/multi-region-keys-overview.html |
| Secrets Manager replication | yes | yes | only to enabled Regions; https://docs.aws.amazon.com/secretsmanager/latest/userguide/create-manage-multi-region-secrets.html |
| GuardDuty Malware Protection for S3 | yes | yes | same-Region buckets; objects up to 100 GB; https://docs.aws.amazon.com/guardduty/latest/ug/gdu-malware-protection-s3.html |
| S3 Object Lock | yes | yes | compliance mode cannot be shortened by anyone, including root; https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html |
| AWS Backup cross-Region and cross-account copy | yes | yes | https://docs.aws.amazon.com/aws-backup/latest/devguide/backup-feature-availability.html |
| Managed Service for Prometheus | yes | yes | https://docs.aws.amazon.com/general/latest/gr/prometheus-service.html |
| **Managed Grafana** | **no** | **no** | https://docs.aws.amazon.com/general/latest/gr/grafana-service.html |
| EventBridge Scheduler | yes | yes | CreateSchedule 5,000 RPS Mumbai vs 250 Hyderabad; https://docs.aws.amazon.com/general/latest/gr/eventbridgescheduler.html |
| Cognito user pools | yes | yes | https://docs.aws.amazon.com/general/latest/gr/cognito_identity.html |

MeitY empanelment covers AWS Mumbai and Hyderabad (holder AWS India Pvt Ltd; letters on AWS Artifact);
Not verified: which individual services are in scope. Source: https://aws.amazon.com/compliance/MeitY/

## Compute notes

- Fargate tasks get credentials from the task role through the container credential provider, not the EC2
  metadata server. This is why Vertex AI workload identity federation needs a custom
  `AwsSecurityCredentialsSupplier` in Python (google-auth >= 1.27.0) rather than the stock `--aws`
  credential config. Sources:
  https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html,
  https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds
- LiveKit on EC2: compute-optimised instances, host networking, ports in `slotsense-integrations`
  (telephony reference).

## Cognito (staff identity, ADR-206)

Facts (https://docs.aws.amazon.com/cognito/latest/developerguide/, pages cited in `cloud-aws-vertex.md` Q1):
quotas are per account and Region and shared by all tenants; the managed-login session cookie lasts 1 hour
and cannot be changed; app clients get write access to all attributes unless restricted; revoked JWTs still
pass offline verification; 50 custom attributes per pool (not adjustable); threat protection (Plus) does
not evaluate federated users; one secondary replica Region at most, and replicas cannot create users, reset
passwords or use TOTP. Prices: Essentials USD 0.015/MAU after 10,000 free, Plus USD 0.020/MAU, federated
MAU USD 0.015 above 50 (https://aws.amazon.com/cognito/pricing/).
