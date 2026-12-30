#!/usr/bin/env python3
"""Create the dataset's users in the Cognito user pool (runbook §1 on AWS, ADR-033).

Each user gets a one-time temporary password, printed once, and is put in exactly one role group
(role-ADJUSTER, role-SUPERVISOR or role-AUDITOR) plus one region group per region. On first sign-in
Cognito's page asks them to choose their own password. Users that already exist are left alone.

    python scripts/aws/create_users.py --users-file data/client_sample/users.json
    python scripts/aws/create_users.py --users-file data/client_sample/users.json --only heidi

Needs the aws CLI signed in to the account. AWS_REGION and STACK as for deploy.sh.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import string
import subprocess
import sys
from pathlib import Path

ROLES = {"ADJUSTER", "SUPERVISOR", "AUDITOR"}


def aws(*args: str) -> dict:
    out = subprocess.run(["aws", *args, "--output", "json"], check=True, capture_output=True, text=True)
    return json.loads(out.stdout) if out.stdout.strip() else {}


def temporary_password() -> str:
    """Meets the pool's policy (12+ characters, upper, lower, digit)."""
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(16))
        if any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def groups_for(user: dict) -> list[str]:
    if user["role"] not in ROLES:
        raise ValueError(f"{user['user_id']}: unknown role {user['role']!r}")
    if user["role"] == "AUDITOR" and user["regions"]:
        raise ValueError(f"{user['user_id']}: auditors have no regions")
    return [f"role-{user['role']}", *(f"region-{r}" for r in user["regions"])]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--users-file", type=Path, required=True)
    ap.add_argument("--only", nargs="*", help="create just these user IDs")
    args = ap.parse_args()
    region = os.environ.get("AWS_REGION", "us-east-1")
    stack = os.environ.get("STACK", "claimsense")
    outputs = aws("cloudformation", "describe-stacks", "--region", region, "--stack-name", stack)["Stacks"][0][
        "Outputs"
    ]
    pool = next(o["OutputValue"] for o in outputs if o["OutputKey"] == "UserPoolId")

    users = json.loads(args.users_file.read_text())
    if args.only:
        users = [u for u in users if u["user_id"] in set(args.only)]
    created = []
    for u in users:
        groups = groups_for(u)
        password = temporary_password()
        try:
            aws(
                "cognito-idp", "admin-create-user", "--region", region, "--user-pool-id", pool,
                "--username", u["user_id"], "--temporary-password", password, "--message-action", "SUPPRESS",
            )  # fmt: skip
        except subprocess.CalledProcessError as exc:
            if "UsernameExistsException" in exc.stderr:
                print(f"  {u['user_id']}: already exists, left alone")
                continue
            raise
        for g in groups:
            aws(
                "cognito-idp", "admin-add-user-to-group", "--region", region, "--user-pool-id", pool,
                "--username", u["user_id"], "--group-name", g,
            )  # fmt: skip
        created.append((u["user_id"], ", ".join(groups), password))

    if created:
        print("\nCreated. Hand each person their temporary password privately; it works once, for 7 days:\n")
        for user_id, groups, password in created:
            print(f"  {user_id:<12} {password}   ({groups})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
