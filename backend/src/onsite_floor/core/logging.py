"""Logging configuration shared by the whole application."""

import json
import logging
import logging.config
from datetime import UTC, datetime
from typing import Any

from onsite_floor.core.request_context import NO_REQUEST_ID, RequestIdFilter
from onsite_floor.core.settings import Settings

TEXT_FORMAT = "%(asctime)s %(levelname)-8s [%(request_id)s] %(name)s: %(message)s"

# Loggers that uvicorn configures for itself. We strip their own handlers so that their records
# travel to the root logger, and we give them our level, because uvicorn pins its own (INFO).
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error")

# Uvicorn's own access log is replaced by ours (see `core/middleware.py`), so it is silenced: every request
# must be written once, and `ONSITE_FLOOR_ACCESS_LOG` must be able to switch the log off for good.
_UVICORN_ACCESS_LOGGER = "uvicorn.access"

# Extra fields of a record that go into the JSON object as they are (the access log passes them).
_STRUCTURED_FIELDS = ("method", "path", "status", "duration_ms")


class JsonFormatter(logging.Formatter):
    """Render every log record as a single line of JSON, convenient for log collectors."""

    def format(self, record: logging.LogRecord) -> str:
        """Convert a log record into a JSON string.

        Args:
            record: The record to render.

        Returns:
            One JSON object with time, level, logger name and message, plus the request identifier, the
            access-log fields and the traceback when the record has them.
        """
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", NO_REQUEST_ID)
        if request_id != NO_REQUEST_ID:
            payload["request_id"] = request_id
        payload.update({field: record.__dict__[field] for field in _STRUCTURED_FIELDS if field in record.__dict__})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(settings: Settings) -> None:
    """Set up logging for the whole process according to the settings.

    Calling it again replaces the previous configuration instead of stacking handlers on top of it.

    Args:
        settings: Source of the log level and the output format.
    """
    formatter: dict[str, Any] = {"()": JsonFormatter} if settings.log_format == "json" else {"format": TEXT_FORMAT}
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"default": formatter},
            "filters": {"request_id": {"()": RequestIdFilter}},
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "default",
                    "filters": ["request_id"],
                    "stream": "ext://sys.stderr",
                },
            },
            "root": {"level": settings.log_level, "handlers": ["console"]},
            "loggers": {
                **{name: {"handlers": [], "propagate": True, "level": settings.log_level} for name in _UVICORN_LOGGERS},
                _UVICORN_ACCESS_LOGGER: {"handlers": [], "propagate": True, "level": "CRITICAL"},
            },
        }
    )
