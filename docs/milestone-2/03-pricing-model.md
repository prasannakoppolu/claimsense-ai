# Pricing Model

Every number here comes from `scripts/pricing_model.py`. To change an assumption, edit it there and re-run. Model prices are OpenAI standard-tier, short-context list prices, read on 2026-12-03 from [developers.openai.com/api/docs/pricing](https://developers.openai.com/api/docs/pricing). AWS figures are us-east-1 list-price estimates, to be confirmed in the AWS Pricing Calculator before signature.

## 1. Commercial structure

| Component | Price | Why this structure |
|---|---|---|
| Engagement (5 weeks, discovery to handover) | **Fixed fee $70,000** | Scope, acceptance criteria and timeline are fixed in the SoW, so the client carries no overrun risk. A 15% contingency covers the provider's risk. |
| Cloud and model usage | **Pass-through at cost**, about $1,500 for the engagement | Usage scales with the client's volume and model choice, which the provider does not control |
| Post-handover support (optional) | **$8,000 / month** | Model and prompt upgrades re-run against the eval gate, corpus updates, incident response during business hours |

**Alternatives considered.** *Time and materials:* rejected, because the client asked for cost certainty and the scope is well bounded. *Per-claim fee:* rejected for the build phase, because volume during a 5-week pilot is too low to fund the work; reconsider for scale-out. *Value share of adjuster hours saved:* rejected because the baseline isn't measured yet. Revisit once the time-and-motion study and SC-3 pilot data exist.

## 2. Engagement fee build-up

| Role | FTE | Hours (5 wks × 40 h) | Rate | Cost |
|---|---|---|---|---|
| Forward deployed engineer | 1.0 | 200 | $225 | $45,000 |
| Engineering lead / architecture review | 0.2 | 40 | $250 | $10,000 |
| Evaluation & QA support | 0.2 | 40 | $150 | $6,000 |
| **Labor** | | | | **$61,000** |
| Contingency (15%) | | | | $9,150 |
| **Total cost / quoted fixed fee** | | | | $70,150 → **$70,000** |

Payment schedule: 30% on signature ($21,000), 40% on Week 3 acceptance ($28,000), 30% on final acceptance ($21,000).

## 3. Run cost per claim (model)

Three judgment agents on **gpt-6.2-sol**: $2.00 per 1M input tokens, $0.10 cached input, $10.00 output. Query embeddings use text-embedding-3-small at $0.02 per 1M.

| Agent | Input tokens | Output tokens | Cost |
|---|---|---|---|
| Policy Coverage Agent (instructions, retrieved clauses, claim, policy, documents) | 6,000 | 900 | $0.0176 |
| Fraud & Consistency Agent (instructions + all documents) | 7,000 | 1,000 | $0.0200 |
| Specialist Referral Agent (instructions, facts, medical and estimate documents) | 4,500 | 600 | $0.0124 |
| Query embedding | 300 | — | < $0.0001 |
| **Per claim** | | | **$0.050** |
| **With 20% re-run overhead** | | | **$0.060** |

Assumptions: 30% of input is a cached static prefix (instructions and schema). Documents average about 1,500 tokens per claim. Denials on a lapsed policy cost $0, because agents are skipped (ADR-003).

## 4. Evaluation gate spend during the engagement

| Run type | Count | Cases × repeats | Spend |
|---|---|---|---|
| Full gate (merge to `main`, release tag) | 25 | 150 × 3 (worst-of-3, SC-1) | $562.85 |
| Smoke gate (pull requests) | 80 | 40 × 1 | $160.10 |
| **Total** | | | **$722.95** |

## 5. AWS (monthly)

| Item | Pilot |
|---|---|
| ECS Fargate: 2 services × 2 tasks, 0.5 vCPU / 1 GB | $72 |
| Application Load Balancer | $25 |
| RDS PostgreSQL db.t4g.small + 20 GB (pgvector, audit, synthetic CMS/PAS) | $30 |
| NAT gateway (egress to OpenAI) | $35 |
| CloudWatch logs, metrics, dashboard, alarm | $15 |
| S3 + CloudFront, ECR, Secrets Manager, Cognito | $8 |
| **Pilot total** | **$185** |
| Production estimate (× 2.5: multi-AZ RDS, more tasks) | **$462** |

Engagement pass-through: about $723 for the eval gate, plus about $185 × 1.25 months of AWS, plus ad-hoc development calls, which is **about $1,500**.

## 6. Run cost and value at client volume

Assumed volume is **5,000 claims a month** (60,000 a year).

| | Monthly |
|---|---|
| Model ($0.060 × 5,000) | $300 |
| AWS (production) | $462 |
| **Run cost** | **$763 → $0.15 per claim** |
| With support retainer | $8,763 → $1.75 per claim |

Value is the adjuster time released. The baseline manual first pass is **90 minutes** (a hypothesis to be confirmed by the time-and-motion study), and loaded adjuster cost is **$55 an hour**.

| Adjuster review time with co-pilot | Hours released / month | Gross value / month | Net of run + support | Payback of $70k fee |
|---|---|---|---|---|
| 20 min (optimistic) | 5,833 | $320,833 | $312,071 | 6.7 days |
| 30 min (expected) | 5,000 | $275,000 | $266,237 | 7.9 days |
| 45 min (conservative) | 3,750 | $206,250 | $197,487 | 10.6 days |

**Reading this honestly.** The run cost is negligible next to the value. The case therefore stands or falls on two unvalidated numbers: the 90-minute baseline and the review time in practice. Even if the baseline were half (45 minutes) and review took 30 minutes, the 15 minutes saved per claim would be worth about $68,750 a month (about $60,000 net), and the fee would pay back in about 35 days. These two numbers are what SC-2, SC-3 and the Week 1 time-and-motion study are there to settle.

## 7. Sensitivities that would change the price

| If… | Effect |
|---|---|
| A larger model is needed to reach SC-1 (e.g. gpt-6.2-astra at $8/$40) | About 4× model cost, ≈ $0.24 per claim. Still immaterial to the value |
| Documents average 10k tokens, not 1.5k | Fraud & Consistency Agent cost roughly triples. Mitigate with per-document summaries cached in code |
| Volume is 10× | Model scales linearly; AWS sub-linearly. Revisit per-claim pricing for scale-out |
| Scope adds injury valuation or payment release | Out of SoW. Change request; re-price |
