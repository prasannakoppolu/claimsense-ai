#!/usr/bin/env python3
"""ClaimSense pricing model. Every number in docs/milestone-2/03-pricing-model.md comes from here.

Change an assumption, re-run, and paste the output. All money in USD.
Model prices: OpenAI standard tier, short context, read from developers.openai.com/api/docs/pricing on 2026-12-03.
AWS prices: us-east-1 public list-price estimates; confirm in the AWS Pricing Calculator before signing.
"""

from decimal import ROUND_HALF_UP
from decimal import Decimal as D

A = {
    # ---- Engagement (fixed fee) ----
    "weeks": 5,
    "roles": [  # (role, FTE, hourly rate)
        ("Forward deployed engineer", D("1.0"), D("225")),
        ("Engineering lead / architect review", D("0.2"), D("250")),
        ("Evaluation & QA support", D("0.2"), D("150")),
    ],
    "hours_per_week": 40,
    "contingency": D("0.15"),
    # ---- Model usage per claim (3 judgment agents, gpt-6.2-sol) ----
    "model": "gpt-6.2-sol",
    "price_in": D("2.00"),
    "price_cached": D("0.10"),
    "price_out": D("10.00"),  # per 1M tokens
    "agents": [  # (agent, input tokens, output tokens)
        ("Policy Coverage Agent", 6000, 900),
        ("Fraud & Consistency Agent", 7000, 1000),
        ("Specialist Referral Agent", 4500, 600),
    ],
    "cached_share": D("0.30"),  # share of input that is the cached static prefix (instructions + schema)
    "embed_tokens": 300,
    "price_embed": D("0.02"),  # text-embedding-3-small, query embedding per claim
    "rerun_overhead": D("0.20"),  # retries, re-runs after document updates
    # ---- Evaluation gate during the engagement ----
    "suite_cases": 150,
    "gate_repeats": 3,
    "full_gate_runs": 25,
    "smoke_cases": 40,
    "smoke_runs": 80,
    # ---- AWS monthly, pilot environment (estimates) ----
    "aws_pilot": [
        ("ECS Fargate: 2 services x 2 tasks, 0.5 vCPU / 1 GB", D("72")),
        ("Application Load Balancer", D("25")),
        ("RDS PostgreSQL db.t4g.small + 20 GB (pgvector, audit, synthetic CMS/PAS)", D("30")),
        ("NAT gateway (egress to OpenAI)", D("35")),
        ("CloudWatch logs, metrics, dashboard, alarm", D("15")),
        ("S3 + CloudFront (frontend, documents), ECR, Secrets Manager, Cognito", D("8")),
    ],
    "aws_prod_multiplier": D("2.5"),  # multi-AZ RDS, more tasks at production volume
    # ---- Client volume and value ----
    "claims_per_month": 5000,
    "manual_first_pass_min": 90,  # hypothesis from discovery; validate with the time-and-motion study
    "review_with_copilot_min": [20, 30, 45],  # optimistic, expected, conservative
    "adjuster_loaded_cost_per_hour": D("55"),
    "support_retainer_per_month": D("8000"),
}


def money(x, q="0.01"):
    return x.quantize(D(q), rounding=ROUND_HALF_UP)


def main():
    # Engagement fee
    print("## Engagement fee")
    labor = D(0)
    for role, fte, rate in A["roles"]:
        hours = fte * A["weeks"] * A["hours_per_week"]
        cost = hours * rate
        labor += cost
        print(f"| {role} | {fte} | {hours:.0f} | ${rate} | ${cost:,.0f} |")
    cont = labor * A["contingency"]
    cost = labor + cont
    fee = D(round(cost / 1000) * 1000)  # quoted fixed fee, rounded to the nearest $1,000
    print(
        f"Labor ${labor:,.0f}; contingency {A['contingency']:.0%} ${cont:,.0f}; total ${cost:,.0f}; "
        f"quoted fixed fee ${fee:,.0f}"
    )

    # Model cost per claim
    print("\n## Model cost per claim")
    total = D(0)
    for name, tin, tout in A["agents"]:
        cached = D(tin) * A["cached_share"]
        fresh = D(tin) - cached
        c = (fresh * A["price_in"] + cached * A["price_cached"] + D(tout) * A["price_out"]) / D(1_000_000)
        total += c
        print(f"| {name} | {tin:,} | {tout:,} | ${c:.4f} |")
    embed = D(A["embed_tokens"]) * A["price_embed"] / D(1_000_000)
    base = total + embed
    per_claim = base * (1 + A["rerun_overhead"])
    print(
        f"Agents ${total:.4f} + embedding ${embed:.6f} = ${base:.4f}; with {A['rerun_overhead']:.0%} re-run overhead "
        f"${per_claim:.4f} per claim"
    )

    # Eval gate
    full = A["suite_cases"] * A["gate_repeats"] * A["full_gate_runs"] * base
    smoke = A["smoke_cases"] * A["smoke_runs"] * base
    print(
        f"\n## Evaluation gate model spend: full ${full:,.2f} ({A['full_gate_runs']} runs x "
        f"{A['suite_cases']} cases x {A['gate_repeats']}), smoke ${smoke:,.2f} ({A['smoke_runs']} runs x "
        f"{A['smoke_cases']}), total ${full + smoke:,.2f}"
    )

    # AWS
    pilot = sum(v for _, v in A["aws_pilot"])
    prod = pilot * A["aws_prod_multiplier"]
    print(f"\n## AWS: pilot ${pilot}/month; production estimate ${prod:,.0f}/month")
    for k, v in A["aws_pilot"]:
        print(f"| {k} | ${v} |")

    # Run cost at volume
    n = A["claims_per_month"]
    model_month = per_claim * n
    run_month = model_month + prod
    print(
        f"\n## Run cost at {n:,} claims/month: model ${model_month:,.2f} + AWS ${prod:,.0f} = ${run_month:,.2f} "
        f"-> ${run_month / n:.3f} per claim; "
        f"with support retainer ${run_month + A['support_retainer_per_month']:,.0f}/month "
        f"-> ${(run_month + A['support_retainer_per_month']) / n:.2f} per claim"
    )

    # Value
    print("\n## Value (adjuster time released)")
    for review in A["review_with_copilot_min"]:
        saved_h = D(A["manual_first_pass_min"] - review) / 60 * n
        value = saved_h * A["adjuster_loaded_cost_per_hour"]
        net = value - run_month - A["support_retainer_per_month"]
        payback_days = fee / (net / 30)
        print(f"| {review} min | {saved_h:,.0f} h | ${value:,.0f} | ${net:,.0f} | {payback_days:.1f} days |")


if __name__ == "__main__":
    main()
