"""Structured logging with structlog.

Both kinds of loggers end up in the same handler and format:
- structlog loggers:  structlog.get_logger(__name__).info("deck_built", size=50)
- stdlib loggers:     Django, Celery, third-party libs, logging.getLogger(__name__)

Values bound with structlog.contextvars (such as request_id) are added to
every line from either kind.
"""

from typing import Any

import structlog
from structlog.typing import Processor

# Run on every log entry, from structlog and from stdlib loggers.
SHARED_PROCESSORS: list[Processor] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
]


def configure_structlog() -> None:
    """Send structlog entries through the stdlib handlers set up by LOGGING."""
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *SHARED_PROCESSORS,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.StackInfoRenderer(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


def build_logging_config(log_format: str, level: str) -> dict[str, Any]:
    """Return a Django LOGGING dict.

    log_format: "console" (coloured, for people) or "json" (for log tools).
    """
    renderer: Processor
    if log_format == "json":
        renderer = structlog.processors.JSONRenderer()
        final_processors: list[Processor] = [
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.dict_tracebacks,
            renderer,
        ]
    elif log_format == "console":
        renderer = structlog.dev.ConsoleRenderer()
        final_processors = [
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ]
    else:
        msg = f"LOG_FORMAT must be 'console' or 'json', got {log_format!r}"
        raise ValueError(msg)

    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "structlog": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": final_processors,
                # Applied to stdlib records before the final processors.
                "foreign_pre_chain": SHARED_PROCESSORS,
            },
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "structlog",
            },
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            # Django attaches its own handlers to these; route them through
            # ours instead, and stop propagation to avoid duplicate lines.
            "django": {"handlers": ["console"], "level": level, "propagate": False},
            "django.server": {
                "handlers": ["console"],
                "level": level,
                "propagate": False,
            },
            # httpx logs every request at INFO; a TMDB import makes thousands.
            # Failures still show up via the client's own tmdb_retry warnings.
            "httpx": {"level": "WARNING"},
            "httpcore": {"level": "WARNING"},
        },
    }
