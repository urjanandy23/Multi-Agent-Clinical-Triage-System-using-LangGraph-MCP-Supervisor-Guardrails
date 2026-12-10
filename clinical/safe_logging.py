"""Logging that keeps patient data and secrets out of log lines.

Exception messages can carry patient names, contacts or health text (SQL
values, request URLs with a search term) and secrets (openFDA puts its
api_key in the query string, which requests echoes in HTTPError). So
tracebacks are logged as frames plus exception type, never the message.
Log calls themselves must only pass ids, names of services/tools and
exception types as arguments.
"""

import logging
import os
import sys
import traceback

import requests

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class SafeFormatter(logging.Formatter):
    def formatException(self, ei):
        _, exc, tb = ei
        chunks = []
        seen = set()

        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            frames = traceback.format_list(
                traceback.extract_tb(tb or exc.__traceback__)
            )
            chunks.append(
                "Traceback (most recent call last):\n"
                + "".join(frames)
                + f"{type(exc).__name__} (message withheld)"
            )
            exc, tb = exc.__cause__ or exc.__context__, None

        return "\nCaused by / during handling of:\n".join(reversed(chunks))


def configure_logging() -> None:
    """Root logger to stderr (stdout is the MCP stdio channel). Idempotent."""

    root = logging.getLogger()

    if any(getattr(h, "_clinical_safe", False) for h in root.handlers):
        return

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(SafeFormatter(LOG_FORMAT))
    handler._clinical_safe = True
    root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    # urllib3 logs each request URL at DEBUG, including openFDA's api_key.
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def request_failure(service: str, exc: Exception,
                    logger: logging.Logger) -> str:
    """Fixed reply text for a failed outbound HTTP request; logs the type."""

    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)

    logger.warning(
        "%s request failed: %s%s",
        service,
        type(exc).__name__,
        f" (HTTP {status})" if status else "",
    )

    if isinstance(exc, requests.Timeout):
        return f"{service} request timed out."

    if status:
        return f"{service} request failed (HTTP {status})."

    return f"{service} could not be reached."
