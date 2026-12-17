"""Container entry point: one image, two services.

    CLAIMSENSE_SERVICE=api           co-pilot API            (default port 8000)
    CLAIMSENSE_SERVICE=data-access   data access boundary    (default port 8001)

`python -m claimsense.serve`
"""

import os

import uvicorn

APPS = {
    "api": ("claimsense.api.main:app", 8000),
    "data-access": ("claimsense.data_access.main:app", 8001),
}


def main() -> None:
    service = os.environ.get("CLAIMSENSE_SERVICE", "api")
    if service not in APPS:
        raise SystemExit(f"CLAIMSENSE_SERVICE must be one of {sorted(APPS)}, got {service!r}")
    app, default_port = APPS[service]
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", default_port)), proxy_headers=True)


if __name__ == "__main__":
    main()
