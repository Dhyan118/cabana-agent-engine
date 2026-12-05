"""RQ jobs. Importing this package turns on JSON logging in worker processes."""

from app.logging_setup import setup_logging

setup_logging()
