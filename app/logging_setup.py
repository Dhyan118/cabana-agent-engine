"""JSON log setup shared by the API process and the RQ worker processes."""

import json
import logging
import sys


class JsonFormatter(logging.Formatter):
    """One JSON object per line; messages that are already JSON are merged in."""

    def format(self, record: logging.LogRecord) -> str:
        base = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name}
        msg = record.getMessage()
        try:
            parsed = json.loads(msg)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            base.update(parsed)
        else:
            base["msg"] = msg
        return json.dumps(base)


def setup_logging() -> None:
    """Send app loggers to stdout as JSON at INFO. Safe to call more than once."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
