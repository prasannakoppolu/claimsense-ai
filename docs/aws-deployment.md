# Deploying ClaimSense to AWS

This puts the whole system on AWS with real sign-in (ADR-032, ADR-033):

```
 browser ──HTTPS──▶ CloudFront ──▶ load balancer ──┬─▶ console      (sign-in, the page)       ECS Fargate
                    (*.cloudfront.net)              ├─▶ co-pilot API (/claims, /audit, /docs)
                                                    └─▶ boundary     (/mcp only; REST stays internal)
 Cognito hosted sign-in page ◀── the console sends users here and back
 Secrets Manager (service token, metrics token, OpenAI key) · EFS (audit trails) · CloudWatch (logs, dashboard, alarm)
```

## Before you start

- **An AWS account and a region.** The scripts default to `us-east-1`; set `AWS_REGION` to change it.
- **A budget alert.** The stack runs all the time, even when nobody is using it: three small Fargate tasks, a load balancer, EFS, CloudFront and logs. Set an alert in AWS Budgets before deploying, and tear the stack down when you're done (see the end of this guide).
- **On your machine:** the AWS CLI v2, signed in to the account (`aws sts get-caller-identity` should show it); Docker; git; Python 3.12; and a clean working tree. The image tag names the commit, so uncommitted changes are refused.
- **An OpenAI API key**, for model verdicts. Without one the system still runs, and every claim that needs judgment gets the labelled fallback.
- **Permissions to create** VPC, ECS, ECR, load balancer, CloudFront, Cognito, EFS, Secrets Manager, IAM roles, CloudWatch and SNS resources.

## Deploy

```bash
ALARM_EMAIL=you@example.com DATASET=client_sample scripts/aws/deploy.sh
```

The script does four things, in order:

1. Creates the image registry.
2. Builds the image and pushes it, tagged `sha-<commit>`.
3. Deploys the main stack.
4. Deploys the dashboard and the alarm.

The first run takes 15–25 minutes, mostly CloudFront. At the end it prints the **console URL** (`https://<something>.cloudfront.net`).

Then, once:

```bash
scripts/aws/set_openai_key.sh                       # paste the key when asked; it isn't echoed
python scripts/aws/create_users.py --users-file data/client_sample/users.json
```

`create_users.py` prints a temporary password for each user: alice, bob, carol, david and eve (adjusters), frank (supervisor) and grace (auditor). Each password works once; at first sign-in Cognito asks for a new one. Finally, confirm the alarm subscription in the email AWS sends to `ALARM_EMAIL`.

## Sign in

Open the console URL and click **Sign in**. Cognito's own page opens; sign in as, say, `alice` with her temporary password and choose a new one. You come back to the console signed in as alice.

To act as someone else, click **Sign out**, then sign in as them. The tour tells you who each step needs. The "Signed in as" menu has one other choice, **Send no token**, which shows what an unauthenticated request gets.

## Check the deployment against the acceptance criteria

| # | Do this | You should see |
|---|---|---|
| 1 | Sign in as **alice**. Open **CLM-2024-1800** and click **Get first decision**. | An outcome, the reasoning, the facts computed in code, and each agent's verdict with cited clauses and quoted evidence (click a quote to find it in the document). Without the OpenAI key: ESCALATE labelled "Fallback: model unavailable". |
| 2 | Note the claim. Sign out, sign in as **bob**, and open the same claim. | "Refused: not entitled (HTTP 403)" in the claim file and the decision panel, with no claim data. In "Behind the scenes", the request shows 403 and a correlation ID. |
| 2 | Sign out, sign in as **grace** (auditor), open "Audit trail" and look up that correlation ID. | `bob · GET_DECISION · CLM-2024-1800 · DENIED`, with its hash. |
| 3 | Any decision. | A badge saying **Model verdict**, **Code rule** or **Fallback**; a "Computed in code" block; a "Model judgment, cited" block. Try **CLM-2024-2530** as **david**: DENY by a code rule (policy expired), with no model call. |
| 4 | On your machine, at the deployed commit: `make eval` (needs the key in `.env`). | The gate's report: accuracy per family, holdout, safety-critical, SIU recall and precision, fallback rate, and PASS or FAIL. |
| 5 | Follow runbook §1 to add a user, open the **CloudWatch dashboard** linked in the console, and do runbook §2 (roll back to the previous tag). | The new user can sign in. The dashboard shows error rate, call volume and p95. The rollback finishes and the alarm stays or returns to OK. |

## Roll back

```bash
IMAGE_TAG=sha-<earlier commit> scripts/aws/deploy.sh
```

This redeploys an earlier release without rebuilding it (runbook §2). A release that never becomes healthy is also rolled back automatically by ECS.

## Tear down

```bash
aws cloudformation delete-stack --stack-name claimsense-observability
aws cloudformation delete-stack --stack-name claimsense
aws cloudformation delete-stack --stack-name claimsense-registry     # delete the images first, or this fails
```

The user pool and the audit file system are **kept** when the stack is deleted, so an accidental delete doesn't lose users or audit history. Delete them yourself when you're sure: Cognito → User pools → `claimsense-users`, and EFS → `claimsense-audit`.

## What's different from the local stack

| | Local (`make up`) | AWS |
|---|---|---|
| Sign-in | Persona dropdown with development tokens | Cognito hosted page; the services verify Cognito's RS256 access tokens against its published keys |
| Role and regions | In the development token | Cognito groups: `role-<ROLE>` (exactly one) and `region-<REGION>` |
| Secrets | `.env` defaults | Secrets Manager, generated at deploy time |
| Audit trails | `./var/audit` | EFS, encrypted, with backups |
| Dashboard and alarm | Grafana and Prometheus (`make ops-up`) | CloudWatch dashboard `claimsense-operations` and alarm `ClaimSenseHighErrorRate`, emailing `ALARM_EMAIL` |
| HTTPS | No (localhost) | CloudFront; the load balancer refuses anything that didn't come through it |

## Known limits of this first deployment

- **No custom domain.** The address is the CloudFront one. A custom domain needs a certificate in ACM and a DNS record.
- **One task per service.** Audit trails are single-writer files, and the console keeps sign-in sessions in memory. Scaling out needs the audit trail in an append-only store and shared sessions.
- **No NAT gateway, to save cost.** Tasks have public IPs for outbound calls (OpenAI and Cognito's keys), but security groups accept traffic only from the load balancer and from each other.
- **Not yet deployed by us.** The templates pass `cfn-lint`, and the services and console are tested against Cognito-style tokens and a simulated token endpoint. The first real deploy is the end-to-end test.
