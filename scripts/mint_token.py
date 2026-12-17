#!/usr/bin/env python3
"""Mint a local development JWT for a synthetic user (Milestone 3 only; Cognito from Milestone 4).

Usage: python scripts/mint_token.py ADJ-101
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from claimsense.config import Settings  # noqa: E402
from claimsense.security.tokens import mint_user_token  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    settings = Settings.from_env()
    users = {u["user_id"]: u for u in json.loads((settings.data_dir / "users.json").read_text())}
    user = users.get(sys.argv[1])
    if user is None:
        print(f"unknown user {sys.argv[1]!r}; known: {', '.join(sorted(users))}", file=sys.stderr)
        return 1
    print(mint_user_token(user["user_id"], user["role"], user["regions"], settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
