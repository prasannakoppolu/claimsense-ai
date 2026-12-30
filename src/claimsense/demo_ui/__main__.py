"""python -m claimsense.demo_ui [--host 127.0.0.1] [--port 8080]"""

import argparse
import sys

import uvicorn

from claimsense.config import Settings
from claimsense.demo_ui.server import DemoUiConfig, DemoUiRefused, check_safe_to_run, create_demo_ui_app


def main() -> int:
    ap = argparse.ArgumentParser(description="ClaimSense demo console (development and demos only)")
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default: this machine only)")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    settings = Settings.from_env()
    config = DemoUiConfig.from_env()
    try:
        check_safe_to_run(settings, auth=config.auth)
    except DemoUiRefused as exc:
        print(f"refusing to start: {exc}", file=sys.stderr)
        return 2
    print(f"ClaimSense demo console on http://{args.host}:{args.port}")
    print(f"  co-pilot API {config.api_url} · boundary {config.data_access_url} · dataset {settings.data_dir.name}")
    uvicorn.run(create_demo_ui_app(settings, config), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
