"""Structured logging configuration for BizCare backend."""

import logging
import sys


def setup_logging(debug: bool = False) -> None:
    """Configure system-wide standard logging format and level."""
    log_level = logging.DEBUG if debug else logging.INFO
    log_format = (
        "%(asctime)s [%(levelname)s] %(name)s "
        "[%(filename)s:%(lineno)d] - %(message)s"
    )

    logging.basicConfig(
        level=log_level,
        format=log_format,
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )
