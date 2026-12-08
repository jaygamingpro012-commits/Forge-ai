"""Run with: python -m forge  (from the backend/ folder)."""
import logging
import os

import uvicorn

from .app import create_app

logging.basicConfig(level=logging.INFO)
uvicorn.run(create_app(), host=os.environ.get("FORGE_HOST", "0.0.0.0"),
            port=int(os.environ.get("FORGE_PORT", "7860")), log_level="info")
