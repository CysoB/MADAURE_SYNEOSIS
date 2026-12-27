"""Minimal structured logging setup."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler


def setup_logging(level: str = "INFO") -> None:
    # Under `synoesis.ops up` the log goes to a file that turns over: 5 x 10 MB a program.
    path = os.environ.get("SYNOESIS_LOG_FILE")
    handler: logging.Handler = (
        RotatingFileHandler(path, maxBytes=10_000_000, backupCount=4, encoding="utf-8")
        if path
        else logging.StreamHandler(sys.stderr)
    )
    logging.basicConfig(
        level=level.upper(),
        handlers=[handler],
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Its warnings only say that a short job is still running when its next turn comes.
    logging.getLogger("apscheduler.scheduler").setLevel(logging.ERROR)
    for noisy in ("httpx", "httpcore", "urllib3", "trafilatura", "apscheduler.executors"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
