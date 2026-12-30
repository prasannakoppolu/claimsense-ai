#!/usr/bin/env python3
"""Runbook §1: add a user (synthetic identity store, data/synthetic/users.json).

Validates the user ID, role and regions against the same rules the services enforce,
refuses duplicates, writes the user, and (optionally) mints a short-lived token so the
operator can verify access straight away. In production the identity store is Cognito;
the equivalent commands are in docs/runbook.md §1.

Usage:
    python scripts/add_user.py --user-id ADJ-404 --role ADJUSTER --regions CENTRAL [--mint-token]
    python scripts/add_user.py --users-file data/client_sample/users.json \
        --user-id heidi --role ADJUSTER --regions SOUTH
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.security.tokens import ROLES, mint_user_token  # noqa: E402

CODED_ID = re.compile(r"^(ADJ|SUP|AUD)-\d{3}$")  # generated dataset (data/synthetic)
USER_NAME = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")  # directory user names, e.g. the client sample's "alice" (ADR-031)
PREFIX_FOR_ROLE = {"ADJUSTER": "ADJ", "SUPERVISOR": "SUP", "AUDITOR": "AUD"}
REGIONS = {"CENTRAL", "NORTH", "SOUTH"}


def add_user(users_file: Path, user_id: str, role: str, regions: list[str]) -> dict:
    coded = bool(CODED_ID.match(user_id))
    if not coded and not USER_NAME.match(user_id):
        raise ValueError(
            f"user ID {user_id!r} must look like ADJ-123, SUP-123 or AUD-123, or be a lower-case user name like alice"
        )
    if role not in ROLES:
        raise ValueError(f"role must be one of {sorted(ROLES)}")
    if coded and not user_id.startswith(PREFIX_FOR_ROLE[role]):
        raise ValueError(f"a {role} ID must start with {PREFIX_FOR_ROLE[role]}-")
    unknown = set(regions) - REGIONS
    if unknown:
        raise ValueError(f"unknown regions {sorted(unknown)}; known: {sorted(REGIONS)}")
    if role == "AUDITOR" and regions:
        raise ValueError("auditors have no regions: they never see claim content")
    if role != "AUDITOR" and not regions:
        raise ValueError(f"a {role} needs at least one region")

    users = json.loads(users_file.read_text())
    if any(u["user_id"] == user_id for u in users):
        raise ValueError(f"{user_id} already exists")
    user = {"user_id": user_id, "role": role, "regions": sorted(regions)}
    users.append(user)
    users_file.write_text(json.dumps(sorted(users, key=lambda u: u["user_id"]), indent=2) + "\n")
    return user


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--user-id", required=True)
    ap.add_argument("--role", required=True, choices=sorted(ROLES))
    ap.add_argument("--regions", nargs="*", default=[])
    ap.add_argument("--users-file", type=Path, default=ROOT / "data" / "synthetic" / "users.json")
    ap.add_argument("--mint-token", action="store_true", help="print a 60-minute token to verify access")
    args = ap.parse_args()
    try:
        user = add_user(args.users_file, args.user_id, args.role, args.regions)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"added {json.dumps(user)} to {args.users_file}")
    if args.mint_token:
        print(mint_user_token(user["user_id"], user["role"], user["regions"], Settings.from_env()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
