"""Narratune: listen to web pages and documents with local, open speech models."""
import os

# Set before any model library is imported: no telemetry, no model-hub traffic while running.
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_OFFLINE"] = "1"

__version__ = "0.1.0"
