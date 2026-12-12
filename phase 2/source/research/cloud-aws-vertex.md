# Cloud research: AWS Mumbai/Hyderabad and Vertex AI (Gemini platform) asia-south1

Research date: 2026-12-12. Every source was fetched in this session: WebFetch, curl with local parsing, or Context7 for SDK docs. Google pages were last updated 2026-12-10 or 2026-12-11. All search queries used generic technical terms only.

Status labels:
- **Verified (fetched)** means the fact was read on the cited page in this session.
- **Verified (Context7)** means it was read from the library's docs through Context7.
- **Not verified** always gives the reason.

Note: Google has moved the Vertex AI generative docs to `docs.cloud.google.com/gemini/platform/...`. The product is now called "Gemini platform" or "Gemini Enterprise Agent Platform", and the old Vertex AI URLs redirect there.

---

## Q1. Amazon Cognito

### 1a. Feature plans and pricing

**Plans**
- There are three plans: Lite, Essentials and Plus. **Essentials is the default for new user pools**. If `UserPoolTier` is not set, it defaults to Essentials. Setting `AdvancedSecurityMode` to AUDIT or ENFORCED requires Plus. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html. Verified (fetched)
- **Plus only:** compromised-credential detection, adaptive (risk-based) authentication, and exporting and analysing user activity logs. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html. Verified (fetched)
- **Essentials and Plus:**
  - managed login and its branding editor
  - email OTP MFA
  - access-token customisation through the pre-token-generation Lambda
  - passwordless sign-in by email or SMS OTP, and passkeys (FIDO2)
  - refresh-token rotation
  - token exchange, dynamic client registration and resource binding
  - customer managed KMS keys
  - point-in-time recovery: 1 day on Essentials, 14 days on Plus
  - multi-Region replication, as a paid add-on

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html. Verified (fetched)
- **All plans, including Lite:**
  - SAML, OIDC and social federation
  - classic hosted UI
  - M2M client credentials and resource servers
  - TOTP and SMS MFA
  - ID-token customisation
  - Lambda triggers
  - user import

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-sign-in-feature-plans.html. Verified (fetched)

**Prices.** These per-MAU prices are identical in Asia Pacific (Mumbai), Asia Pacific (Hyderabad) and US East (N. Virginia). They come from the pricing page's own regional price map.
- **Essentials:** first 10,000 MAU free, then **USD 0.015/MAU**.
- **Plus:** **USD 0.020/MAU**, with no free tier.
- **Lite:** USD 0.0055/MAU for the first tier, then 0.0046, 0.00325 and 0.0025 in later tiers.
- **SAML/OIDC-federated MAU:** USD 0.015 above a free tier of 50 MAU, on every plan.
- **M2M token requests:** USD 0.00225 per request for the first 250,000, then 0.0015, then 0.001125. There is no free tier.
- **Multi-Region replication add-on:** **USD 0.0045/MAU on Essentials** and **USD 0.0060/MAU on Plus**.

Sources: https://aws.amazon.com/cognito/pricing/ and its data endpoint https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/cognito/USD/current/cognito.json. Verified (fetched)

- SMS and email for MFA and verification are billed separately, through SNS and SES. Source: https://aws.amazon.com/cognito/pricing/. Verified (fetched)

### 1b. Multi-tenant B2B guidance, limits and IdP identifier routing

**AWS guidance**
- Quotas are **per account per Region and shared by all tenants**. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/multi-tenant-application-best-practices.html. Verified (fetched)
- The managed login session cookie lasts **1 hour and cannot be changed**. It signs a local user into every app client in the pool. To prevent cross-tenant single sign-on, use a pool per tenant or API-based sign-in. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/multi-tenant-application-best-practices.html. Verified (fetched)
- **Pool per tenant** gives the most isolation, at high operational effort. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/bp_user-pool-based-multi-tenancy.html. Verified (fetched)
- **App client per tenant** with a tenant-specific IdP costs moderate effort. The hosted UI cookie can carry a session across apps. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/application-client-based-multi-tenancy.html. Verified (fetched)
- On a tenant-ID custom attribute, AWS says: "A custom attribute that defines a tenant ID should be immutable or read-only to the app client." Source: https://docs.aws.amazon.com/cognito/latest/developerguide/custom-attribute-based-multi-tenancy.html. Verified (fetched)
- AWS security recommendations for multi-tenancy:
  - "Use 1:1 mapping between a tenant's external IdP and application client to prevent unauthorized cross-tenant access."
  - Match domains only on verified email.
  - Make tenant attributes immutable and read-only.
  - Use Amazon Verified Permissions for authorisation.

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/multi-tenancy-security-recommendations.html. Verified (fetched)

**Quotas**
- App clients per pool: 1,000, adjustable to 10,000.
- User pools per Region: 1,000, adjustable to 10,000.
- IdPs per pool: 300, adjustable to 1,000.
- Resource servers: 100, up to 300.
- Users per pool: 40,000,000.
- **Custom attributes per pool: 50, not adjustable.** Attribute value: 2,048 bytes. Custom attribute name: 20 characters.
- Groups per pool: 10,000, not adjustable. Groups per user: 100.
- **Identifiers per IdP: 50.**
- Custom domains per Region: 4.
- Default email sending: 50 per day.
- Request rates: UserAuthentication 120 RPS (adjustable), UserFederation 25 RPS (adjustable), ClientAuthentication 150 RPS (not adjustable).

Sources: https://docs.aws.amazon.com/cognito/latest/developerguide/quotas.html and https://docs.aws.amazon.com/general/latest/gr/cognito_identity.html. Verified (fetched)

**IdP identifier routing**
- A SAML IdP can have up to **50 identifiers**, each unique within the pool. Managed login reads the email domain and redirects to the matching IdP, but only if "Domain search input" is turned on in the branding editor.
- You can also pass `idp_identifier=` or `identity_provider=` on `/oauth2/authorize`.
- If every SAML IdP on an app client has an identifier, the IdP buttons are hidden.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-managing-saml-idp-naming.html. Verified (fetched)

- Not verified: whether identifier routing also works for OIDC IdPs. The page covers SAML only.

**Threat protection (Plus)**
- Threat protection **evaluates only local users**. It does not evaluate sign-in through social, SAML or OIDC providers, and it does not affect M2M requests.
- Compromised-credential detection runs only on `USER_PASSWORD_AUTH` and `ADMIN_USER_PASSWORD_AUTH`. It does not run on SRP or custom auth.
- It applies no rate limiting; AWS recommends WAF for that.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pool-settings-threat-protection.html. Verified (fetched)

### 1c. Attribute write permissions, token lifetimes, rotation and revocation

**Attributes**
- Custom attributes are permanent. They cannot be removed, and their type, mutability and length cannot change.
- An immutable attribute can be written only at creation: through SignUp, AdminCreateUser or federation mapping.
- Read and write permissions are set **per app client**. "When you don't specify WriteAttributes for an app client, the app client has write access to all standard and custom attributes."
- To make an attribute read-only, remove write permission for it from **every** app client. A write without permission fails with NotAuthorizedException.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-attributes.html. Verified (fetched)

- The app-client page confirms that an app client created without customised permissions has read and write on all attributes. No app client can be given write access to `email_verified` or `phone_number_verified`. Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-client-apps.html. Verified (fetched)

**Client secrets**
- An app client can hold up to 2 secrets at a time, so secrets can rotate without downtime.
- Cognito can keep the secret in Secrets Manager and rotate it every 7 days by default. With multi-Region replication, the managed secret is replicated too.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-settings-client-apps.html. Verified (fetched)

**Token lifetimes**
- ID token: 5 minutes to 1 day.
- Access token: 5 minutes to 1 day.
- Refresh token: 1 hour to 3,650 days.
- Auth session token: 3 to 15 minutes.
- Managed login session cookie: 1 hour, fixed.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/quotas.html. Verified (fetched)

- Not verified: the default lifetimes of access and ID tokens. They were not stated on the pages I fetched.

**Refresh-token rotation**
- The default refresh-token lifetime is **30 days**.
- Turn rotation on with `RefreshTokenRotation {Feature: ENABLED, RetryGracePeriodSeconds}`. The grace period is at most 60 seconds.
- Rotation does **not** extend the original validity window.
- Rotation is incompatible with `REFRESH_TOKEN_AUTH`. Use `GetTokensFromRefreshToken` or the token endpoint instead.
- AWS recommends turning rotation on. It requires Essentials or Plus.

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-refresh-token.html. Verified (fetched)

**Revocation**
- `RevokeToken` and `/oauth2/revoke` revoke a refresh token together with the access and ID tokens issued from it. `GlobalSignOut` and `AdminUserGlobalSignOut` revoke all of a user's tokens.
- Revocation is on by default for new clients.
- **A revoked JWT still passes offline signature and expiry checks. Only Cognito endpoints reject it.**

Source: https://docs.aws.amazon.com/cognito/latest/developerguide/token-revocation.html. Verified (fetched)

### 1d. Availability in ap-south-1 and ap-south-2, and replication for DR

- The user pool endpoints `cognito-idp.ap-south-1.amazonaws.com` and `cognito-idp.ap-south-2.amazonaws.com` exist, and identity pools exist in both Regions. Neither Region has a FIPS endpoint. Source: https://docs.aws.amazon.com/general/latest/gr/cognito_identity.html. Verified (fetched)
- **Multi-Region replication: prerequisites**
  - The pool must be on Essentials or Plus.
  - The pool must use a **multi-Region customer managed KMS key** that exists in both Regions.
  - There is at most **one secondary replica** per user directory.

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-multi-region.html. Verified (fetched)
- **Multi-Region replication: what a secondary replica cannot do**
  - It cannot create users.
  - Users cannot reset their password or change their profile there.
  - **TOTP MFA is not supported.**
  - Lockout counters are kept per Region.
  - A federated user can sign in to the secondary only if they signed in to the primary before.
  - Replication is eventually consistent.

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-multi-region.html. Verified (fetched)
- **Multi-Region replication: failover**
  - A Route 53 health check plus the domain `Routing` field fails over managed login, federation and M2M. This works with a custom domain or a prefix domain.
  - Apps that call the Cognito API directly must route to the right Region themselves.

  Source: https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-multi-region.html. Verified (fetched)
- Not verified: an explicit statement that **ap-south-2 is a supported replica Region** for ap-south-1. The page lists no restriction and no supported-Region list.

---

## Q2. Service availability in ap-south-1 (Mumbai) and ap-south-2 (Hyderabad)

- **Hyderabad is an opt-in Region**. AWS Backup's feature table marks it "Opt-in: Required", so the Region must be enabled in every account that uses it, and Secrets Manager replicates only to enabled Regions. Source: https://docs.aws.amazon.com/aws-backup/latest/devguide/backup-feature-availability.html. Verified (fetched)
- **ECS on Fargate:** Linux and Windows are available in both Regions. Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate-Regions.html. Verified (fetched)
- **ElastiCache:** endpoints exist in both Regions, and the supported-Regions table lists both. The quota is 40 serverless caches per Region. Serverless caches replicate across AZs except in us-west-1. Sources: https://docs.aws.amazon.com/general/latest/gr/elasticache-service.html and https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/RegionsAndAZs.html. Verified (fetched)
  - Not verified: an explicit per-Region statement for the **Valkey engine** and for **Serverless** in Hyderabad. No exception is documented, but I found no positive listing either.
- **SQS (standard and FIFO):** endpoints exist in both Regions, and the FIFO quotas page gives limits for both. Sources: https://docs.aws.amazon.com/general/latest/gr/sqs-service.html and https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html. Verified (fetched)
- **KMS multi-Region keys:**
  - They are "supported in all AWS Regions that AWS KMS supports", and KMS exists in both Regions.
  - An existing single-Region key cannot be converted.
  - Each Region has its own key policy.

  Source: https://docs.aws.amazon.com/kms/latest/developerguide/multi-region-keys-overview.html. Verified (fetched)
- **Secrets Manager replication:**
  - A secret can be replicated to "all of your enabled AWS Regions", so Hyderabad must be enabled first.
  - Rotation propagates to replicas.

  Source: https://docs.aws.amazon.com/secretsmanager/latest/userguide/create-manage-multi-region-secrets.html. Verified (fetched)
- **WAF (wafv2):**
  - Endpoints, including FIPS, exist in both Regions.
  - A web ACL can be associated with up to 100 Cognito user pools.
  - Body inspection covers 8 KB on ALB and 64 KB on Cognito and API Gateway.

  Source: https://docs.aws.amazon.com/general/latest/gr/waf.html. Verified (fetched)
- **GuardDuty Malware Protection for S3:**
  - GuardDuty has endpoints in both Regions.
  - Malware Protection for S3 "is available in all AWS Regions where GuardDuty is available, excluding China Regions". The current Regions page lists no exception for Mumbai or Hyderabad.
  - It can be used without turning on GuardDuty; it then raises no findings, and results go to EventBridge and CloudWatch, with optional object tags.
  - It protects same-Region buckets only.
  - Maximum object size is 100 GB. Up to 1,000 protected buckets (adjustable).

  Sources: https://docs.aws.amazon.com/general/latest/gr/guardduty.html, https://aws.amazon.com/about-aws/whats-new/2025/03/amazon-guardduty-malware-protection-s3-govcloud, https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_regions.html, https://docs.aws.amazon.com/guardduty/latest/ug/gdu-malware-protection-s3.html and https://docs.aws.amazon.com/guardduty/latest/ug/malware-protection-s3-quotas-guardduty.html. Verified (fetched)
- **S3 Object Lock:** S3 exists in both Regions, and the Object Lock docs state no Region restriction. Source: https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html. Verified (fetched)
- **AWS Backup:**
  - Both Regions support cross-Region copy, cross-account copy, logically air-gapped vaults and Malware Protection. S3 supports cross-Region copy.
  - Hyderabad does not support Aurora DSQL, SAP HANA, Timestream, Backup Gateway for VMware or Neptune.

  Source: https://docs.aws.amazon.com/aws-backup/latest/devguide/backup-feature-availability.html. Verified (fetched)
- **X-Ray and ADOT:**
  - X-Ray is available in both Regions, per AWS's regional services data.
  - **The X-Ray SDKs and daemon entered maintenance mode on 25 Feb 2026.** AWS recommends OpenTelemetry instead: ADOT, or CloudWatch agent 1.300025.0 or later.

  Source: https://docs.aws.amazon.com/xray/latest/devguide/xray-instrumenting-your-app.html. Verified (fetched)
  - Not verified: a separate per-Region ADOT collector listing.
- **Amazon Managed Service for Prometheus:** `aps` endpoints exist in both Regions. Source: https://docs.aws.amazon.com/general/latest/gr/prometheus-service.html. Verified (fetched)
- **Amazon Managed Grafana: NOT available in ap-south-1 or ap-south-2.**
  - Its Regions are us-east-1, us-east-2, us-west-2, ap-northeast-1, ap-northeast-2, ap-southeast-1, ap-southeast-2, eu-central-1, eu-west-1, eu-west-2 and the two GovCloud Regions.

  Source: https://docs.aws.amazon.com/general/latest/gr/grafana-service.html. Verified (fetched)
- **EventBridge Scheduler:**
  - Endpoints exist in both Regions.
  - Mumbai: CreateSchedule 5,000 RPS and 1,000 invocations/s.
  - Hyderabad (in "other Regions"): CreateSchedule 250 RPS and 500 invocations/s.
  - Up to 10,000,000 schedules and 500 schedule groups.

  Source: https://docs.aws.amazon.com/general/latest/gr/eventbridgescheduler.html. Verified (fetched)
- **Cross-check against AWS's regional services data** (dated 2025-11-13, with a disclaimer that it is not guaranteed):
  - Present in both Regions: Backup, KMS, Secrets Manager, WAF, X-Ray, CloudWatch Logs, Cognito, ElastiCache, ECS, EventBridge, GuardDuty, Managed Prometheus, S3, SQS, Verified Permissions, Bedrock and Shield.
  - Absent from both: Managed Grafana.

  Source: https://api.regional-table.region-services.aws.a2z.com/index.json. Verified (fetched)

---

## Q3. Fargate networking (LiveKit) and SQS limits

### Fargate and LiveKit
- **Fargate tasks must use `awsvpc` network mode, so there is no host networking.** The AWS doc says: "For Amazon ECS tasks hosted on Fargate, the awsvpc network mode is required". Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html. Verified (fetched)
- **UDP is supported** in port mappings ("Valid values are tcp and udp").
  - `containerPortRange` needs `awsvpc`. Each container can have at most 100 port ranges, with ports from 1 to 65535.
  - Service Connect supports TCP only.

  Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html. Verified (fetched)
- Each task gets one ENI. It can have a public IP in a public subnet. Services can sit behind an ALB or NLB with the `ip` target type only. Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-networking.html. Verified (fetched)
- On ECS Fargate, EC2 instance profiles are not available to containers. Tasks get credentials from the task IAM role through the SDK "container credential provider". Source: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html. Verified (fetched)
- **What LiveKit's self-hosting guide says:**
  - "If running in a Dockerized environment, host networking should be used for optimal performance."
  - The recommended configuration uses a UDP range of 50000 to 60000 and `tcp_port: 7881`.
  - Set `use_external_ip: true` on most clouds.
  - Put TURN/TLS on 443 when there is no load balancer.
  - It recommends a 10 Gbps network.

  Source: https://docs.livekit.io/home/self-hosting/deployment/ (third-party vendor doc). Verified (fetched)
- **Conclusion:**
  - Fargate cannot meet LiveKit's host-networking recommendation.
  - Fargate can technically map UDP port ranges on a task ENI that has a public IP.
  - For a production LiveKit SFU, **ECS on EC2 with `host` network mode, or plain EC2, is the documented-aligned choice.**
  - Not verified: LiveKit behaviour or performance on Fargate with `awsvpc` and a public IP.
  - Not verified: NLB UDP target-group behaviour for a 10,001-port range.

### SQS
**Messages and queues**
- **Maximum message size is 1,048,576 bytes (1 MiB).** The SQS Extended Client goes up to 2 GB through S3. Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html. Verified (fetched)
  - CONFLICT: the AWS General Reference SQS quota page still says 256 KB. Treat the Developer Guide as current. Source: https://docs.aws.amazon.com/general/latest/gr/sqs-service.html. Verified (fetched)
- Message retention:
  - default 4 days
  - minimum 60 seconds
  - maximum 1,209,600 seconds (14 days)
- Visibility timeout: default 30 seconds, minimum 0, maximum 12 hours.
- Maximum delay: 15 minutes.
- Maximum long-poll wait: 20 seconds.

Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html. Verified (fetched)

**FIFO throughput**
- Without high-throughput mode: 300 TPS per API action per partition, or 3,000 messages/s with batching.
- **High-throughput mode, non-batched:**
  - Mumbai: **9,000 TPS**
  - Hyderabad ("all other Regions"): **2,400 TPS**
- **High-throughput mode, batched:**
  - Mumbai: **90,000 messages/s**
  - Hyderabad: **24,000 messages/s**
- Conflict: the Developer Guide gives 19,000 TPS for Ohio and Frankfurt; the General Reference gives 18,000.

Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html. Verified (fetched)

- In-flight messages: up to 120,000 for both standard and FIFO queues. The FIFO limit can be raised through Support. Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-fifo.html. Verified (fetched)

**Dead-letter queues and redrive**
- A DLQ must be in the same account and Region as its source queue.
- A redrive allow policy can allow up to 10 source queues.
- On redrive, a standard queue keeps the original enqueue timestamp; a FIFO queue resets it.

Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html. Verified (fetched)

- Redrive APIs:
  - `StartMessageMoveTask`, `ListMessageMoveTasks` and `CancelMessageMoveTask` move messages back.
  - The destination must be the same queue type as the source.
  - A custom maximum velocity is capped at 500 messages/s.
  - A task runs for at most 36 hours. An account can have at most 100 active tasks.
  - Redrive resets the retention period.

  Source: https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-configure-dead-letter-queue-redrive.html. Verified (fetched)

---

## Q4. CloudWatch Logs retention and residency; S3 Object Lock modes

### CloudWatch Logs
**Retention**
- `retentionInDays` accepts only these values: 1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288 and 3653. The **maximum is 3653 days (about 10 years)**.
- "Never expire" is set with `DeleteRetentionPolicy`.
- Account-level policies override log-group settings.
- Deleting expired data can take up to 72 hours.

Source: https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/API_PutRetentionPolicy.html. Verified (fetched)

**Residency**
- AWS commits: "We will not move or replicate your content outside of your chosen AWS Region(s) without your agreement." There are two exceptions: when needed to provide a service you started, and when required by law or a binding government order.
- Resource identifiers, tags, rules, permissions and policies are **not** customer content, and the page does not say where they are processed. **Keep PHI out of log-group names, tags and other metadata.**

Source: https://aws.amazon.com/compliance/data-privacy-faq/. Verified (fetched)

- Cross-Region copies of logs happen only if you opt in, through Organizations centralisation rules.
  - These rules copy log data across accounts and Regions at ingestion.
  - They support an optional backup Region.
  - They copy only new data from the time the rule is created.
  - They need AWS Organizations with trusted access.

  Source: https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/CloudWatchLogs_Centralization.html. Verified (fetched)
- Not verified: a CloudWatch-specific page that states in-Region storage of log events. The commitment above is the account-wide data privacy commitment.

### S3 Object Lock
- **Compliance mode:** no user, including the root user, can overwrite or delete a locked version or shorten its retention. The only way to remove it before it expires is to delete the AWS account.
- **Governance mode:** a bypass needs `s3:BypassGovernanceRetention` plus the header `x-amz-bypass-governance-retention:true`.
- Legal holds are independent of retention periods. Versioning is required.
- `s3:object-lock-remaining-retention-days` can limit the retention periods allowed.
- AWS cites a Cohasset assessment against SEC 17a-4, CFTC and FINRA.

Source: https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html. Verified (fetched)

- Not verified: the maximum retention period, and the procedure for turning Object Lock on for an existing bucket.

---

## Q5. MeitY empanelment of AWS

- **Holder:** "Amazon Web Services India Private Limited, a reseller of Amazon's Cloud Services".
- **Regions covered:** "cloud services offered from the AWS Asia-Pacific (Mumbai) and AWS Asia Pacific (Hyderabad) Regions".
- **Evidence:** the empanelment letters are on AWS Artifact.
- **Audit:** empanelment follows an STQC audit, and "AWS also undergoes annual surveillance audit by STQC".
- **Data localisation:** "Customers can store data in either Asia Pacific (Mumbai) or Asia Pacific (Hyderabad) Regions."

Source: https://aws.amazon.com/compliance/MeitY/. Verified (fetched)

- Not verified: which individual AWS services are in scope. The page points to AWS Artifact and the MeitY site for current status.
- Not verified: the MeitY-side listing. I did not fetch a meity.gov.in page; the AMBUD portal was seen only as a search result.

---

## Q6. GCP Workload Identity Federation from an ECS task role

**Two mechanisms are documented:**
1. **AWS IAM credentials.** Google STS checks a signed request to AWS STS `GetCallerIdentity`. No configuration is needed on the AWS side.
2. **AWS outbound identity federation.** AWS acts as an OIDC IdP that issues JWTs, and you then follow the OIDC WIF guide.

Source: https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds. Verified (fetched)

**Steps for mechanism 1**
1. Create a workload identity pool and an AWS provider.
2. Map attributes, for example `google.subject=assertion.arn` and `attribute.aws_role=assertion.arn.extract('assumed-role/{role_name}/')`.
3. Add an attribute condition that allows only your account's assumed roles, for example `assertion.arn.startsWith('arn:aws:sts::ACCOUNT:assumed-role/')`.
4. Grant IAM, either directly to the federated principal (recommended) or through service account impersonation.
5. Create the credential configuration with:
   `gcloud iam workload-identity-pools create-cred-config projects/N/locations/global/workloadIdentityPools/POOL/providers/PROV --aws [--enable-imdsv2] [--service-account=...] [--sts-location=REGION] --output-file=FILE.json`
6. Point `GOOGLE_APPLICATION_CREDENTIALS` at the file.

Source: https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds. Verified (fetched)

- The credential configuration file holds **no private key**, so it is not a secret in the way a service-account key is.
- Regional Google STS endpoints are optional, for example `https://sts.us-central1.rep.googleapis.com`.
- Not verified: whether an asia-south1 regional Google STS endpoint exists.

Source: https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds. Verified (fetched)

**Python client library**
- Python supports WIF with **google-auth 1.27.0 or later**. Source: https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds. Verified (fetched)
- **Where google-auth looks for AWS credentials:**
  - The Region comes from `AWS_REGION` or `AWS_DEFAULT_REGION`, otherwise from the EC2 metadata server.
  - Credentials come from `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and optionally `AWS_SESSION_TOKEN`, otherwise from the **EC2 metadata server** (`169.254.169.254`).

  Sources: https://github.com/googleapis/google-auth-library-python/blob/main/docs/reference/google.auth.aws.rst (Verified (Context7)) and the WIF page above (Verified (fetched)).
- **Implication for ECS Fargate:**
  - ECS task-role credentials come from the container credential provider, not from EC2 instance metadata (https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html, Verified (fetched)).
  - So the stock `--aws` credential config will not find the task-role credentials on Fargate unless you also inject the environment variables.
  - The supported fix is a **custom `google.auth.aws.AwsSecurityCredentialsSupplier`**: return the `botocore`/`boto3` session credentials and Region, then pass it as `aws.Credentials(audience, "urn:ietf:params:aws:token-type:aws4_request", aws_security_credentials_supplier=..., scopes=...)`.
  - The supplier must do its own caching, because google-auth does not cache AWS credentials.

  Source: https://github.com/googleapis/google-auth-library-python/blob/main/docs/user-guide.rst. Verified (Context7)
  - Not verified, because no test was run: end-to-end behaviour of the stock config on Fargate.
  - Not verified: the minimum google-auth version that supports custom suppliers.
  - Not verified: the exact name of the ECS container-credentials environment variable. It is not quoted on the fetched ECS page.
- **google-genai SDK:**
  - `genai.Client(...)` takes `credentials` (a `google.auth.credentials.Credentials`), `project` and `location`, and otherwise falls back to ADC.
  - The current docs call the backend "Gemini Enterprise Agent Platform (previously Vertex AI API)". They select it with `enterprise=True` and describe `vertexai=True` as the **legacy flag**. Setting both to conflicting values raises `ValueError`.
  - Because `google.auth.aws.Credentials` is a google-auth credentials object, passing it, or relying on ADC with an external_account file, is the documented path.

  Source: https://googleapis.github.io/python-genai/genai.html. Verified (Context7)
  - Not verified, because nothing was run: a live call through `google-genai` with external_account credentials.
- **Identity federation support:** the identity federation product list shows **Agent Platform (Vertex AI) at GA**. Its only API limitation concerns Workforce users (emails); nothing is listed for Workload Identity Federation. Source: https://docs.cloud.google.com/iam/docs/federated-identity-supported-services. Verified (fetched)

---

## Q7. Vertex AI / Gemini platform in asia-south1 (Mumbai)

### Endpoint availability is not the same as in-region ML processing
- The locations page says: "Endpoints don't guarantee data residency or in-region ML processing."
- **Available at the asia-south1 endpoint:**
  - gemini-3.8-live
  - gemini-3.5-flash-lite
  - gemini-3.5-flash
  - gemini-2.5-flash
  - gemini-embedding-001
  - text-embedding-005, text-embedding-004 and text-multilingual-embedding-002
  - Embeddings for Multimodal
- **Not available at the asia-south1 endpoint:**
  - gemini-2.5-pro and gemini-2.5-flash-lite
  - gemini-3.8-flash
  - gemini-live-2.5-flash-native-audio
  - gemini-embedding-2
- The `us` and `eu` multi-region endpoints (`aiplatform.{us|eu}.rep.googleapis.com`) serve Gemini 3+ only and need Private Service Connect.
- Do not use the global endpoint when ML-processing requirements apply.

Source: https://docs.cloud.google.com/gemini/platform/resources/locations. Verified (fetched)

### Data residency, ML processing and SZPT
- Data at rest stays in the selected location. Where ML processing happens depends on the endpoint. The **global endpoint gives no residency guarantee**. Source: https://docs.cloud.google.com/gemini/platform/resources/data-residency. Verified (fetched)
- Key quote: "Supported capabilities applies to Gemini generative models, where **regional online ML processing outside the US and EU requires Single Zone Provisioned Throughput**. Legacy text embedding models (text-embedding-004, text-embedding-005, and text-multilingual-embedding-002) follow the per-model online and batch ML processing locations in the following table until their April 1, 2027 retirement. gemini-embedding-001 and gemini-embedding-2 provide ML processing data residency commitments only in the US and EU multi-regions." Source: https://docs.cloud.google.com/gemini/platform/resources/data-residency. Verified (fetched)
- **India (asia-south1) has an ML-processing commitment for exactly four models:**
  - **gemini-3.5-flash-lite**
  - **gemini-3.5-flash**
  - **gemini-2.5-flash (128k context)**
  - **text-embedding-005**
- **No India commitment:**
  - gemini-2.5-flash with 1M context, gemini-2.5-pro and gemini-2.5-flash-lite
  - gemini-3.8-flash and gemini-3.8-live
  - gemini-live-2.5-flash-native-audio
  - gemini-embedding-001, gemini-embedding-2, text-embedding-004 and text-multilingual-embedding-002
  - the Chirp models

  Source: https://docs.cloud.google.com/gemini/platform/resources/data-residency (table parsed locally from the fetched HTML). Verified (fetched)
- **Capabilities with in-region ML processing guaranteed on regional endpoints outside the US and EU:**
  - chat completions
  - code execution
  - controllable parameters
  - context caching
  - function calling
  - long context
  - structured output
  - system instructions
  - thinking budget
  - **Batch inference**
  - **Single Zone Provisioned Throughput (SZPT)**
- **Not guaranteed there:**
  - **Standard PayGo**, Priority PayGo and Flex
  - **regular Provisioned Throughput**
  - **Gemini Live API**
  - Count tokens
  - Grounding with Google Search or Agent Search
  - Model tuning
  - RAG Engine
  - Thought summaries
- The page adds: "If a capability is not explicitly listed, ML processing is not guaranteed."

Source: https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities. Verified (fetched)

- **SZPT:**
  - It reserves throughput "in specific regions where only one zone is available".
  - "All requests are processed in the purchased region, including traffic that exceeds your purchased amount". The overflow is billed at pay-as-you-go rates.
  - GSU pricing is the same as standard PT.
  - **It is not covered by the latency SLO.** It does not support fine-tuning, and latency may be higher.
  - You buy it through a Google Cloud account representative.

  Source: https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/szpt. Verified (fetched)
- **PT throughput per GSU:**
  - gemini-3.5-flash-lite: 3,360 tokens/s
  - gemini-3.5-flash: 675 tokens/s
  - gemini-2.5-flash: 2,690 tokens/s
  - gemini-3.8-live: 1,350 tokens/s
  - Minimum purchase: 1 GSU

  Source: https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/supported-models. Verified (fetched)

### Turning off caching and prompt logging (zero data retention)
- **Implicit caching is ON by default.**
  - In-memory cache: deleted within 24 hours and processed in the serving Region.
  - Durable cache: deleted within 24 hours, stays in the selected location on regional endpoints, and has **no CMEK**.
- **Read the setting:**
  - `GET https://us-central1-aiplatform.googleapis.com/v1/projects/PROJECT_ID/cacheConfig`
  - Needs roles/aiplatform.viewer or roles/aiplatform.user.
- **Turn caching off:**
  - `PATCH` the same URL with `{"name":"projects/PROJECT_ID/cacheConfig","disableCache":true}`.
  - Needs roles/aiplatform.admin.
  - **The setting applies to all Regions.**
  - `retentionType` (DURABLE or EPHEMERAL) can turn off durable caching only.
- Request-response logging is OFF by default; leave it off.
- Live API session resumption is off by default. If turned on, it stores data for 24 hours.
- In the Interactions API, `store` defaults to true; set `store=false`.
- Grounding with Google Search keeps logs for 3 days and **cannot be turned off**. Grounding with Maps keeps them for 30 days.

Source: https://docs.cloud.google.com/gemini/platform/resources/zero-data-retention. Verified (fetched)

- **Abuse-monitoring prompt logging:**
  - It applies only to prompts flagged by classifiers.
  - Logs are kept for up to 90 days in the same Region or multi-region, without CMEK.
  - "customers with a Google Cloud Master Agreement are exempt from prompt logging for this abuse monitoring by default". Accounts on the online Google Cloud Platform Terms of Service are in scope.

  Source: https://docs.cloud.google.com/gemini/platform/models/safety/abuse-monitoring. Verified (fetched)

### Live API
- Models: gemini-3.8-live (GA), gemini-live-2.5-flash-native-audio (GA) and the transcribe-live models.
- Transport: a stateful WebSocket (WSS).
- Audio: 16-bit PCM at 16 kHz in, 24 kHz out.
- Partner integrations include LiveKit and Daily.

Source: https://docs.cloud.google.com/gemini/platform/models/live-api. Verified (fetched)

- **No in-India ML-processing guarantee for the Live API.** Gemini Live API is not in the guaranteed capability list, and no Live model is ticked for India, even though gemini-3.8-live is served at the asia-south1 endpoint. Sources: https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities and https://docs.cloud.google.com/gemini/platform/resources/data-residency. Verified (fetched)
- With PT for the Live API, there is no spillover in the middle of a session. Source: https://docs.cloud.google.com/gemini/platform/models/consumption-options/provisioned-throughput/live-api. Verified (fetched)

### Model lifecycle
- gemini-3.5-flash-lite: released 21 Jul 2026, retires 21 Jul 2027 or later.
- gemini-3.5-flash: released 19 May 2026, retires 19 May 2027 or later.
- gemini-3.8-live: retires 25 Sep 2027 or later.
- **gemini-2.5-flash, gemini-2.5-pro and gemini-2.5-flash-lite: listed retirement 20 Oct 2026, which has already passed.**
- gemini-live-2.5-flash-native-audio: retires 13 Dec 2026, tomorrow.
- text-embedding-005, text-embedding-004 and text-multilingual-embedding-002: retire 1 Apr 2027.
- gemini-embedding-001: retires no sooner than 20 May 2028.

Source: https://docs.cloud.google.com/gemini/platform/models/model-versions. Verified (fetched)

- Not verified: whether the gemini-2.5 models still answer calls after their listed retirement date.

### Embeddings
- **text-embedding-005:** English and code, up to 768 dimensions, 2,048 input tokens.
- **gemini-embedding-001:** 3,072 dimensions, 2,048 tokens, one input per request.
- Request limits: 250 texts and 20,000 tokens per request.

Source: https://docs.cloud.google.com/gemini/platform/models/embeddings/get-text-embeddings. Verified (fetched)

- **The only embedding model with an India ML-processing commitment is text-embedding-005, and it supports English and code only.** The multilingual model (text-multilingual-embedding-002) has no India commitment. Sources: https://docs.cloud.google.com/gemini/platform/resources/data-residency and https://docs.cloud.google.com/gemini/platform/models/embeddings/get-text-embeddings. Verified (fetched)

### Verdicts on the repo claims
- **(a) "Vertex AI lists only text-embedding-005 for in-region embedding in Mumbai, and it retires on 1 April 2027": CONFIRMED, with nuance.**
  - text-embedding-005 is the only embedding model with an India ML-processing commitment, and it retires on 1 Apr 2027.
  - Nuance 1: gemini-embedding-001, text-embedding-004, text-multilingual-embedding-002 and the multimodal embeddings can all be *called* at the asia-south1 endpoint, but without an India processing commitment.
  - Nuance 2: gemini-embedding-001 and gemini-embedding-2 have ML-processing commitments only in the US and EU multi-regions.
  - Nuance 3: text-embedding-005 is English and code only.

  Sources: https://docs.cloud.google.com/gemini/platform/resources/data-residency and https://docs.cloud.google.com/gemini/platform/resources/locations. Verified (fetched)
- **(b) "Mumbai lists gemini-3.5-flash-lite for in-region processing, but processing in India is guaranteed only with provisioned throughput": PARTLY CORRECT. It needs these corrections:**
  1. India in-region ML processing is listed for **gemini-3.5-flash and gemini-2.5-flash (128k) as well**, not only for 3.5-flash-lite.
  2. For online inference, the requirement is specifically **Single Zone Provisioned Throughput**. Regular PT is listed as *not* guaranteed, and so are Standard PayGo, Priority PayGo and Flex.
  3. **Batch inference** is also listed as guaranteed in-region on regional endpoints outside the US and EU.
  4. gemini-2.5-flash's listed retirement date (20 Oct 2026) has passed, so 3.5-flash-lite or 3.5-flash are the realistic in-India models.

  Sources: https://docs.cloud.google.com/gemini/platform/resources/data-residency, https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities and https://docs.cloud.google.com/gemini/platform/models/model-versions. Verified (fetched)

---

## Contradictions and conflicts found
- SQS maximum message size: the Developer Guide says 1 MiB; the General Reference says 256 KB. See Q3.
- SQS FIFO high-throughput in Ohio and Frankfurt: 19,000 TPS in the Developer Guide versus 18,000 in the General Reference. See Q3.
- Amazon Managed Grafana is absent from both Indian Regions. See Q2.
- Repo claim (b) is too narrow on the models and too loose on "provisioned throughput". It must say SZPT, and it misses batch. See Q7.
- The stock AWS credential config for WIF assumes the EC2 metadata server, which ECS Fargate task roles do not use. See Q6.

---

## Design implications
1. **In-India Gemini processing requires buying SZPT** (through Google sales) and calling the **asia-south1 regional endpoint** with gemini-3.5-flash-lite or gemini-3.5-flash. Asynchronous jobs can use batch inference instead.
   - PayGo, regular PT, the global endpoint and the Live API do **not** carry an India processing guarantee.
   - SZPT is single-zone and outside the latency SLO. Design a fallback, such as queueing or degrading the feature, rather than silently failing over to a non-India endpoint.
2. **Embeddings have an end date.** Only text-embedding-005 (English and code) is processed in India, and it retires on 1 Apr 2027. Plan now for a replacement: a self-hosted embedding model in ap-south-1, or a documented decision to accept non-India processing. Store the model and version with every vector so the index can be rebuilt.
3. **Voice and real-time AI cannot be India-guaranteed on the Gemini Live API.** If voice must stay in India, run STT, TTS and LLM through a pipeline you control: LiveKit on **EC2 or ECS-on-EC2 with host networking**, not Fargate, with the LLM step on SZPT.
4. **Run `cacheConfig` `disableCache:true` once per GCP project** (the setting applies to all Regions). Keep request-response logging off, and keep Grounding with Google Search off for PHI flows. Confirm that the Google Cloud agreement is a Master Agreement, which exempts the account from abuse-monitoring prompt logging.
5. **Calling Vertex from ECS with WIF needs a custom `AwsSecurityCredentialsSupplier`** in Python, backed by botocore and cached. Restrict the provider with an attribute condition on the task-role ARN, and pin google-auth to 1.27.0 or later. Use `genai.Client(enterprise=True, ...)`; `vertexai=True` is the legacy flag. No service-account key is needed.
6. **Cognito tenancy:**
   - Use one pool with **one app client per hospital tenant, mapped 1:1 to that hospital's IdP**.
   - Make the tenant ID an immutable custom attribute with write permission removed from **every** app client. The default is that every client can write every attribute.
   - Set `idp_identifier` from the email domain.
   - Remember the fixed 1-hour managed-login cookie, which allows cross-client SSO. Where tenants must not share sessions, use API sign-in or separate pools.
   - Watch the 50 custom attributes per pool (not adjustable) and the shared per-Region RPS quotas.
7. **Cognito plan:**
   - Essentials (USD 0.015/MAU; federated MAU also USD 0.015) gives refresh-token rotation, passkeys and multi-Region replication.
   - Plus (USD 0.020/MAU) adds threat protection, but it **does not evaluate federated hospital SSO users**. Its value depends on how many local, password-based users there are.
   - Revoked JWTs still verify offline, so keep access tokens short-lived. If immediate revocation matters, add a server-side denylist or session check.
8. **Hyderabad DR checklist:**
   - Opt the Region in.
   - Create multi-Region KMS keys from the start; existing single-Region keys cannot be converted.
   - Replicate Secrets Manager secrets after opting in.
   - Set up Backup cross-Region copy and S3 CRR. CRR re-encrypts objects even with multi-Region keys.
   - Cognito multi-Region replication allows one replica only. Secondaries cannot sign up users, reset passwords or use TOTP MFA, so plan a DR-mode UX and prefer passkeys or email OTP over TOTP.
   - SQS FIFO and EventBridge Scheduler quotas are much lower in Hyderabad. Size DR for those limits.
9. **Observability:** Managed Grafana is not in India. Use Managed Prometheus in-Region plus CloudWatch dashboards or self-hosted Grafana in ap-south-1. Use OpenTelemetry (ADOT) rather than the X-Ray SDK, which is in maintenance mode.
10. **Compliance evidence:** MeitY empanelment covers both Mumbai and Hyderabad, held by AWS India Pvt Ltd; the letters are on AWS Artifact. Use S3 Object Lock in **compliance mode** only for records that must never be deleted early. Use governance mode where a break-glass role is acceptable. CloudWatch Logs retention tops out at 3653 days unless set to never expire.

## Open questions
- Is ap-south-2 accepted as a Cognito replica Region for an ap-south-1 pool? The docs list no Regions. Test with `CreateUserPoolReplica` in a sandbox account.
- SZPT in asia-south1: what is the minimum GSU commitment, the term length and the lead time, and which zone is it? This needs the Google account team.
- Do gemini-2.5-flash calls still work after the 20 Oct 2026 retirement date? Calling it would answer this; the docs alone cannot.
- Which embedding model replaces text-embedding-005 after 1 Apr 2027 for India-resident and multilingual (Indic) text? One candidate is Bedrock embedding models in ap-south-1, but their per-model availability was not verified.
- Which AWS services are in scope of the MeitY empanelment? The answer is in the letters on AWS Artifact, which need an account login.
- What are the default lifetimes of Cognito access and ID tokens, and does IdP-identifier routing work for OIDC IdPs? Neither is stated on the pages I fetched.
- Can Object Lock be turned on for existing buckets, and what is the maximum retention period? Not verified.
- Is there an asia-south1 regional endpoint for Google STS? Not verified.
- Does LiveKit perform acceptably on Fargate with `awsvpc`, a public IP and a 10,001-port UDP range? Vendor guidance says to use host networking; this would need a load test to settle.
- Is Valkey Serverless explicitly supported in ap-south-2? There is no positive per-Region statement. Check with `aws elasticache describe-serverless-caches --region ap-south-2`, or try to create one.
