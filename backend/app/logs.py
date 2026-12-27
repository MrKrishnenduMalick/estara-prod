"""One line per event: plain text while developing, JSON in production (LOG_FORMAT)."""

import json
import logging
from datetime import UTC, datetime

from app.settings import get_settings


class JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        row = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "source": record.name,
            "message": record.getMessage(),
        }
        row |= getattr(record, "fields", {})
        if record.exc_info:
            row["error"] = self.formatException(record.exc_info)
        return json.dumps(row, ensure_ascii=False)


def configure() -> None:
    s = get_settings()
    handler = logging.StreamHandler()
    as_json = (s.log_format or ("json" if s.environment == "production" else "text")) == "json"
    text = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handler.setFormatter(JsonLines() if as_json else text)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=as_json)
    if as_json:  # the web server's own lines too, so every line can be parsed
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            logging.getLogger(name).handlers.clear()
            logging.getLogger(name).propagate = True
    # These libraries log full addresses at INFO, and some hold access tokens.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
