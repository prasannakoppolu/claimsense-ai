"""ASGI entry point: `uvicorn claimsense.api.main:app`."""

import logging

from claimsense.api.app import create_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
