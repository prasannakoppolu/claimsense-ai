"""ASGI entry point: `uvicorn claimsense.data_access.main:app --port 8001`."""

import logging

from claimsense.data_access.app import create_data_access_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_data_access_app()
