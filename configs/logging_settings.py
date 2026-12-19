"""Loguru logging for the AgriGuard AI backend.

- One sink on stdout (works for a terminal and for ``docker logs``): colored
  human-readable lines in development, JSON lines when ``LOG_JSON=true``.
- Standard ``logging`` (uvicorn, SQLAlchemy, Alembic) is forwarded to Loguru, so
  every line has one format and nothing is printed twice. Uvicorn's own access
  log is disabled: the request middleware writes one access line per request.
- ``diagnose`` is off so tracebacks never include local variable values
  (which may hold credentials). Each line carries ``request_id`` (``-`` outside
  a request); the middleware sets it with ``logger.contextualize``.

``setup_logging`` is idempotent: it removes previous sinks before adding one.
"""

from __future__ import annotations

import inspect
import logging
import sys

from loguru import logger

from configs.settings import Settings

CONSOLE_FORMAT = (
    "<dim>{time:YYYY-MM-DD HH:mm:ss.SSS}</dim> | "
    "<level>{level: <8}</level> | "
    "<dim>{extra[request_id]}</dim> | "
    "<cyan>{name}</cyan>:<magenta>{function}</magenta>:<yellow>{line}</yellow> | "
    "<level>{message}</level>"
)

_FORWARDED_LOGGERS = ("uvicorn", "uvicorn.error", "sqlalchemy", "alembic", "asyncio")
_SILENCED_LOGGERS = ("uvicorn.access",)


class InterceptHandler(logging.Handler):
    """Forward standard ``logging`` records to Loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = inspect.currentframe(), 0
        while frame:
            filename = frame.f_code.co_filename
            is_logging = filename == logging.__file__
            is_frozen = "importlib" in filename and "_bootstrap" in filename
            if depth > 0 and not (is_logging or is_frozen):
                break
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup_logging(settings: Settings) -> None:
    """(Re)configure logging from settings. Safe to call more than once."""
    logger.remove()
    logger.configure(extra={"request_id": "-"})
    logger.add(
        sys.stdout,
        level=settings.LOG_LEVEL,
        format=CONSOLE_FORMAT,
        colorize=settings.LOG_COLORIZE and not settings.LOG_JSON,
        serialize=settings.LOG_JSON,
        backtrace=False,
        diagnose=False,
        enqueue=False,
    )

    logging.basicConfig(handlers=[InterceptHandler()], level=logging.INFO, force=True)
    for name in _FORWARDED_LOGGERS:
        std_logger = logging.getLogger(name)
        std_logger.handlers = []
        std_logger.propagate = True
    for name in _SILENCED_LOGGERS:
        std_logger = logging.getLogger(name)
        std_logger.handlers = []
        std_logger.propagate = False
    # SQL statements only when DB_ECHO is explicitly enabled (parameters stay hidden).
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.DB_ECHO else logging.WARNING
    )


def shutdown_logging() -> None:
    """Flush and remove Loguru sinks (used at application shutdown and in tests)."""
    logger.complete()
    logger.remove()
