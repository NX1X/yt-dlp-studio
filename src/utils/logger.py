"""
Logging configuration for YT-DLP Studio.

This module sets up logging for the entire application.
Logs are written to both file and console for debugging purposes.

Every log record passes through :class:`SecretScrubbingFormatter` before
reaching a handler, so URL userinfo (``https://user:pass@host``), Bearer
or Basic tokens, ``api_key=`` / ``password=`` / ``token=`` / ``cookie=``
patterns, and AWS-style access key IDs are replaced with ``[REDACTED]``
before they hit the rolling log file or the console. That defends the
rolling log file under ``%APPDATA%\\YT-DLP Studio\\yt-dlp-studio.log``
against credential leakage from ``logger.exception()`` / ``exc_info=``
traceback content, which is what a user shares when they copy the log
path from Settings -> Storage and attach it to a GitHub issue.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from .constants import (
    APP_NAME,
    LOG_BACKUP_COUNT,
    LOG_FORMAT,
    LOG_LEVEL,
    LOG_MAX_SIZE,
    LOG_PATH,
    ensure_app_data_dir,
)
from .secret_scrub import scrub_secrets


class SecretScrubbingFormatter(logging.Formatter):
    """A ``logging.Formatter`` that runs every output line through ``scrub_secrets``.

    Subclassing ``Formatter`` (rather than installing a ``Filter``) catches
    *everything* the formatter would emit: the message after ``%``-args
    interpolation, exception tracebacks rendered from ``exc_info=``, and any
    stack info. A filter, by contrast, only sees ``record.msg`` and
    ``record.args`` before formatting, so tracebacks would slip through.
    """

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        formatted = super().format(record)
        return scrub_secrets(formatted)


class Logger:
    """
    Application logger singleton.

    ``get_logger`` only returns the named logger. It adds no handler and
    writes nothing, so importing app modules (tests, scripts) never creates
    the log file. Until ``setup_logging()`` runs, records at WARNING and
    above go to stderr through the standard library fallback handler and
    lower levels are dropped. The app calls ``setup_logging()`` once at
    start-up to add the rotating log file and the console handler.
    """

    _instance: logging.Logger | None = None
    _configured: bool = False

    @classmethod
    def get_logger(cls, name: str = APP_NAME) -> logging.Logger:
        """
        Get the application logger. Never creates files.

        Args:
            name: Logger name (default: APP_NAME)

        Returns:
            Logger instance
        """
        if cls._instance is None:
            logger = logging.getLogger(name)
            logger.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
            cls._instance = logger
        return cls._instance

    @classmethod
    def setup(cls, name: str = APP_NAME) -> logging.Logger:
        """
        Add the file and console handlers. Safe to call more than once.

        Creates the app data folder and the rotating log file.
        """
        logger = cls.get_logger(name)
        if cls._configured or logger.handlers:
            cls._configured = True
            return logger

        # Both handlers use the scrubbing formatter so the rolling log file
        # AND any console output are stripped of credentials.
        formatter = SecretScrubbingFormatter(LOG_FORMAT)

        # File handler with rotation
        try:
            ensure_app_data_dir()
            file_handler = RotatingFileHandler(
                LOG_PATH,
                maxBytes=LOG_MAX_SIZE,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setLevel(logging.DEBUG)  # Log everything to file
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except Exception as e:
            print(f"Warning: Could not create log file: {e}", file=sys.stderr)

        # Console handler (only INFO and above)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

        cls._configured = True
        logger.info(f"Logger initialized. Log file: {LOG_PATH}")
        return logger


def setup_logging(name: str = APP_NAME) -> logging.Logger:
    """Start file and console logging. Call once when the app starts."""
    return Logger.setup(name)


# Convenience function
def get_logger(name: str = APP_NAME) -> logging.Logger:
    """
    Get the application logger.

    Args:
        name: Logger name (default: APP_NAME)

    Returns:
        Logger instance

    Example:
        >>> from utils.logger import get_logger
        >>> logger = get_logger()
        >>> logger.info("Application started")
    """
    return Logger.get_logger(name)
