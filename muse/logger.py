"""Structured logging — console + rotating file, per-account context."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

try:  # rich optional — missing ho to plain console pe gir jao
    from rich.console import Console
    from rich.logging import RichHandler

    _console = Console(stderr=False)
    _HAS_RICH = True
except Exception:  # noqa: BLE001
    Console = None  # type: ignore[assignment]
    RichHandler = None  # type: ignore[assignment]
    _console = None
    _HAS_RICH = False

_configured = False


class ShortTagFilter(logging.Filter):
    """Account tag ko log record me daal deta hai."""

    def __init__(self, tag: str = "") -> None:
        super().__init__()
        self.tag = tag

    def filter(self, record: logging.LogRecord) -> bool:
        record.tag = self.tag
        return True


def setup(level: str = "INFO", log_dir: str | Path = "logs") -> None:
    global _configured
    if _configured:
        return
    _configured = True

    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(tag)-28s | %(message)s",
        datefmt="%H:%M:%S",
    )

    if _HAS_RICH:
        con = RichHandler(
            console=_console,
            show_path=False,
            show_time=False,
            markup=False,
            rich_tracebacks=True,
        )
        con.setFormatter(logging.Formatter("%(message)s"))
    else:
        con = logging.StreamHandler(sys.stdout)
        con.setFormatter(fmt)
    con.addFilter(ShortTagFilter("main"))
    root.addHandler(con)

    fh = logging.FileHandler(log_dir / "run.log", encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(ShortTagFilter("main"))
    root.addHandler(fh)

    # noisy libs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get(tag: str = "main") -> logging.Logger:
    lg = logging.getLogger(tag)
    if not any(isinstance(f, ShortTagFilter) and f.tag == tag for f in lg.filters):
        lg.addFilter(ShortTagFilter(tag))
        lg.propagate = True
    return lg


def console() -> Console:
    return _console
